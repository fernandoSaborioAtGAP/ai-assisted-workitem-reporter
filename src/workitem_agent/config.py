"""Configuration loader for workitem-agent.

Lookup order (DESIGN §4.1):
1. Explicit path passed by the caller
2. ./workitem-agent.toml in the current working directory
3. ~/.config/workitem-agent/config.toml
4. workitem-agent.toml at the root of the tool's own checkout, so the tool runs
   from any directory without --config (source / editable installs only)
5-6. The legacy pbi-agent names, so a checkout predating the rename keeps working.
"""

from __future__ import annotations

import logging
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from pydantic import BaseModel
from pydantic import ValidationError as PydanticValidationError

from workitem_agent.errors import ConfigError
from workitem_agent.models import (
    AgentConfig,
    DuplicateDetectionConfig,
    ExtractionConfig,
    LlmConfig,
    ResolvedTypeConfig,
    TitleConfig,
    TitleOverride,
    TypeOverrideConfig,
)
from workitem_agent.witypes import available_types, canonical_type, load_spec
from workitem_agent.witypes.spec import WorkItemTypeSpec

logger = logging.getLogger(__name__)


def tool_root() -> Path:
    """The tool's own checkout root: config.py -> workitem_agent/ -> src/ -> root.

    Only meaningful for a source or editable install; under a wheel install this
    points into site-packages, where the files looked up here don't exist, so
    lookups against it are simply skipped.
    """
    return Path(__file__).resolve().parents[2]


def _tool_config_path() -> Path:
    return tool_root() / "workitem-agent.toml"


def _default_candidates() -> list[Path]:
    return [
        Path.cwd() / "workitem-agent.toml",
        Path.home() / ".config" / "workitem-agent" / "config.toml",
        _tool_config_path(),
        # Legacy names, tried last so a pre-rename checkout still resolves.
        Path.cwd() / "pbi-agent.toml",
        Path.home() / ".config" / "pbi-agent" / "config.toml",
    ]


def load_config(config_path: Path | None = None) -> AgentConfig:
    """Load and validate agent configuration.

    Args:
        config_path: Explicit path to a TOML config file. When None, the
            standard lookup chain is used.

    Returns:
        Validated AgentConfig.

    Raises:
        ConfigError: If no config file is found or the file fails to parse.
    """
    path = _resolve_path(config_path)
    raw = _read_toml(path)
    return _parse(raw, path)


def _resolve_path(config_path: Path | None) -> Path:
    if config_path is not None:
        if not config_path.exists():
            raise ConfigError(f"Config file not found: {config_path}")
        return config_path

    candidates = _default_candidates()
    for candidate in candidates:
        if candidate.exists():
            logger.info("Loading config from %s", candidate)
            return candidate

    searched = ", ".join(str(c) for c in candidates)
    raise ConfigError(
        f"No config file found. Searched: {searched}\n"
        "Create workitem-agent.toml in the current directory, or pass --config <path>."
    )


def _read_toml(path: Path) -> dict[str, object]:
    try:
        with path.open("rb") as fh:
            return tomllib.load(fh)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"Failed to parse config file {path}: {exc}") from exc
    except OSError as exc:
        raise ConfigError(f"Cannot read config file {path}: {exc}") from exc


def _parse(raw: dict[str, object], path: Path) -> AgentConfig:
    try:
        return AgentConfig.model_validate(raw)
    except PydanticValidationError as exc:
        raise ConfigError(f"Invalid configuration in {path}:\n{exc}") from exc


# ── Per-type resolution (DESIGN §4.3) ────────────────────────────────────────


def resolve_slug(config: AgentConfig, overrides: Mapping[str, object] | None = None) -> str:
    """Pick the work item type for this run: caller's choice, else the configured default.

    Either may be a short form (``PBI``) or differently cased; the slug comes back
    canonical so ``[types.<slug>]`` lookups and messages use one spelling.
    """
    if overrides is not None:
        requested = overrides.get("work_item_type")
        if requested is not None:
            return canonical_type(str(requested))
    return canonical_type(config.defaults.work_item_type)


def resolve_type(
    config: AgentConfig,
    slug: str | None = None,
    overrides: Mapping[str, object] | None = None,
) -> ResolvedTypeConfig:
    """Collapse config, per-type overrides and the spec into one resolved object.

    Precedence, highest first:

    1. CLI flag / MCP argument  (``overrides``)
    2. ``[types.<slug>]``       (per-type table)
    3. ``[defaults]`` / ``[title]`` / ...  (global blocks)
    4. the spec's own ``[defaults]`` block in ``witypes/<slug>/spec.toml``
    5. the pydantic model default

    Raises ConfigError for an unknown or disabled type.
    """
    slug = canonical_type(slug) if slug else resolve_slug(config, overrides)
    spec = load_spec(slug)  # raises ConfigError listing the known types

    per_type = config.types.get(slug, TypeOverrideConfig())
    if not per_type.enabled:
        raise ConfigError(
            f"Work item type '{slug}' is disabled in this config "
            f"([types.{slug}] enabled = false). Remove that line to use it."
        )

    dup_detection = _merge(
        config.duplicate_detection, per_type.duplicate_detection, DuplicateDetectionConfig
    )
    own_types = _first(per_type.dup_search_types, spec.dup_search_types, [spec.ado_name])

    return ResolvedTypeConfig(
        spec=spec,
        area_path=_first(
            _override(overrides, "area_path"), per_type.area_path, config.defaults.area_path
        ),
        iteration_path=_first(
            _override(overrides, "iteration_path"),
            per_type.iteration_path,
            config.defaults.iteration_path,
        ),
        relations=_first(
            _override(overrides, "relations"), per_type.relations, config.defaults.relations
        ),
        title=_resolve_title(config, spec, per_type),
        duplicate_detection=dup_detection,
        extraction=_merge(config.extraction, per_type.extraction, ExtractionConfig),
        llm=_merge(config.llm, per_type.llm, LlmConfig),
        dup_search_types=own_types,
        search_types=_search_types(config, slug, dup_detection.type_scope, own_types),
        constants=_first(per_type.constants, spec.constants, {}),
    )


def _search_types(config: AgentConfig, slug: str, scope: str, own: list[str]) -> list[str]:
    """The ADO type names a duplicate search covers, per ``[duplicate_detection].type_scope``.

    ``any`` returns an empty list, which the WIQL builder reads as "no type
    filter" rather than emitting ``IN ()``. Searching beyond one's own type is
    safe because a match in another type is only ever reported, never appended
    to — see core.submit().
    """
    if scope == "any":
        return []
    if scope == "same_type":
        return list(own)

    # all_configured: this type first, then every other enabled type's own names,
    # de-duplicated and order-stable so the generated WIQL is reproducible.
    names = list(own)
    for other in available_types():
        if other == slug:
            continue
        per_type = config.types.get(other, TypeOverrideConfig())
        if not per_type.enabled:
            continue
        other_names = _first(
            per_type.dup_search_types,
            load_spec(other).dup_search_types,
            [load_spec(other).ado_name],
        )
        names.extend(n for n in other_names if n not in names)
    return names


def _override(overrides: Mapping[str, object] | None, key: str) -> object | None:
    return None if overrides is None else overrides.get(key)


def _first(*candidates: Any) -> Any:
    """First candidate that is not None.

    An empty list or dict is a real value, not an absence — ``--relations ""``
    deliberately means "create this item with no links".
    """
    for candidate in candidates:
        if candidate is not None:
            return candidate
    return None


def _resolve_title(
    config: AgentConfig, spec: WorkItemTypeSpec, per_type: TypeOverrideConfig
) -> TitleConfig:
    """Title knobs, with the spec's own defaults sitting below the global block.

    ``require_subtype_tag`` and ``subtype_examples`` are the knobs a spec is
    likely to have an opinion about, so a type can ship "titles of this kind
    don't need a bracket tag" — or its own set of sensible tags — without every
    config having to say so.
    """
    override = per_type.title or TitleOverride()
    return TitleConfig(
        prepend=_first(override.prepend, config.title.prepend, spec.defaults.title_prepend, ""),
        require_subtype_tag=_first(
            override.require_subtype_tag,
            _explicit(config, "title", "require_subtype_tag"),
            spec.defaults.require_subtype_tag,
            True,
        ),
        subtype_examples=_first(
            override.subtype_examples,
            _explicit(config, "title", "subtype_examples"),
            spec.defaults.title_subtype_examples,
            [],
        ),
    )


def _explicit(config: AgentConfig, block: str, key: str) -> object | None:
    """The value of ``config.<block>.<key>`` only if the file actually set it.

    Without this, a model default (``require_subtype_tag = True``) would always
    outrank the spec's own default, making level 4 of the chain unreachable.
    """
    sub = getattr(config, block)
    return getattr(sub, key) if key in sub.model_fields_set else None


def _merge[T: BaseModel](base: T, override: BaseModel | None, model: type[T]) -> T:
    """Overlay a partial override onto a fully-populated config block."""
    if override is None:
        return base
    patch = {k: v for k, v in override.model_dump().items() if v is not None}
    if not patch:
        return base
    return model(**{**base.model_dump(), **patch})
