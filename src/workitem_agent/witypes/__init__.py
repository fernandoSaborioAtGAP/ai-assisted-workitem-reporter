"""Work item type registry.

One directory per type, each holding a ``spec.toml`` and an optional
``prompts/`` folder, plus a shared ``common/`` providing field definitions and
prompt partials. Adding a type means adding a directory — no pipeline code.

**One override rule, applied to both fields and prompts: type-local wins,
``common/`` is the fallback.** A ``spec.toml`` lists ``include = [...]`` to pull
field definitions from ``common/fields.toml``; re-declaring a field inline under
``[[fields]]`` replaces the included one *in place*, preserving patch order.
``resolve_prompt`` looks in ``<slug>/prompts/`` first, then ``common/prompts/``.

This package holds data and loaders only — no behaviour, and no imports of
``anthropic`` or ``httpx``. See DESIGN §6 and the invariants in CLAUDE.md.
"""

from __future__ import annotations

import tomllib
from functools import cache
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from workitem_agent.errors import ConfigError
from workitem_agent.witypes.spec import LINT_NAMES, FieldSpec, WorkItemTypeSpec

_DIR = Path(__file__).parent
_COMMON = _DIR / "common"
_SPEC_FILE = "spec.toml"
_PROMPT_DIR = "prompts"

__all__ = [
    "available_types",
    "canonical_type",
    "load_spec",
    "resolve_prompt",
    "type_aliases",
]


# ── discovery ─────────────────────────────────────────────────────────────────


def available_types() -> list[str]:
    """Slugs of every shipped type, sorted. ``common`` is shared data, not a type."""
    return sorted(
        p.name
        for p in _DIR.iterdir()
        if p.is_dir() and p.name != "common" and (p / _SPEC_FILE).is_file()
    )


@cache
def type_aliases() -> dict[str, str]:
    """Lowercased short names accepted in place of a slug, mapped to their slug.

    Each type's ``label`` doubles as its alias, so ``--type PBI`` works without
    the registry knowing any type by name. A canonical slug always wins: an alias
    is skipped when it collides with a slug or with an already-claimed alias.
    """
    slugs = available_types()
    reserved = {slug.lower() for slug in slugs}
    out: dict[str, str] = {}
    for slug in slugs:
        try:
            label = _load_spec(slug).label
        except ConfigError:
            continue  # a broken spec reports itself when that type is used
        alias = label.strip().lower()
        if not alias or alias in reserved or alias in out:
            continue
        out[alias] = slug
    return out


def canonical_type(value: str) -> str:
    """Resolve a user-supplied type name to its slug, case-insensitively.

    Accepts a slug in any casing or a type's ``label`` (``PBI``). An unrecognised
    value comes back unchanged so the caller reports it — argparse and
    ``load_spec`` already say the right thing about an unknown type.
    """
    cleaned = value.strip()
    if not cleaned:
        return value
    slugs = available_types()
    if cleaned in slugs:
        return cleaned
    lowered = cleaned.lower()
    by_slug = {slug.lower(): slug for slug in slugs}
    if lowered in by_slug:
        return by_slug[lowered]
    return type_aliases().get(lowered, cleaned)


# ── loading ───────────────────────────────────────────────────────────────────


def _read_toml(path: Path) -> dict[str, Any]:
    try:
        with path.open("rb") as fh:
            return tomllib.load(fh)
    except OSError as exc:
        raise ConfigError(f"Cannot read {path}: {exc}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path} is not valid TOML: {exc}") from exc


@cache
def _common_fields() -> dict[str, FieldSpec]:
    """Shared field definitions from ``common/fields.toml``, keyed by name."""
    raw = _read_toml(_COMMON / "fields.toml").get("fields", {})
    out: dict[str, FieldSpec] = {}
    for name, body in raw.items():
        try:
            out[name] = FieldSpec(name=name, **body)
        except ValidationError as exc:
            raise ConfigError(f"common/fields.toml: field '{name}' is invalid:\n{exc}") from exc
    return out


def load_spec(slug: str) -> WorkItemTypeSpec:
    """Load and fully resolve one type spec, by slug or by its short label.

    Raises ConfigError for an unknown slug, malformed TOML, an unknown rule or
    lint name, or an ``include`` naming a field that ``common/fields.toml`` does
    not define.
    """
    return _load_spec(canonical_type(slug))


@cache
def _load_spec(slug: str) -> WorkItemTypeSpec:
    """Cached loader keyed on the canonical slug, so aliases share one object."""
    path = _DIR / slug / _SPEC_FILE
    if not path.is_file():
        known = ", ".join(available_types()) or "(none)"
        raise ConfigError(f"Unknown work item type '{slug}'. Available types: {known}")

    raw = _read_toml(path)
    inline_raw = raw.pop("fields", [])
    raw.pop("slug", None)  # the directory name is authoritative

    inline = _build_inline_fields(slug, inline_raw)
    fields = _resolve_fields(slug, raw.get("include", []), inline)

    try:
        spec = WorkItemTypeSpec(slug=slug, fields=fields, **raw)
    except ValidationError as exc:
        raise ConfigError(f"{slug}/{_SPEC_FILE} is invalid:\n{exc}") from exc

    _validate_spec(spec)
    return spec


def _build_inline_fields(slug: str, inline_raw: object) -> dict[str, FieldSpec]:
    if not isinstance(inline_raw, list):
        raise ConfigError(f"{slug}/{_SPEC_FILE}: [[fields]] must be a list of tables")
    out: dict[str, FieldSpec] = {}
    for body in inline_raw:
        if not isinstance(body, dict) or "name" not in body:
            raise ConfigError(f"{slug}/{_SPEC_FILE}: every [[fields]] entry needs a 'name'")
        try:
            spec_field = FieldSpec(**body)
        except ValidationError as exc:
            raise ConfigError(
                f"{slug}/{_SPEC_FILE}: field '{body['name']}' is invalid:\n{exc}"
            ) from exc
        out[spec_field.name] = spec_field
    return out


def _resolve_fields(slug: str, include: object, inline: dict[str, FieldSpec]) -> list[FieldSpec]:
    """Included fields in order, each overridable inline, then inline-only additions."""
    if not isinstance(include, list):
        raise ConfigError(f"{slug}/{_SPEC_FILE}: 'include' must be a list of field names")

    common = _common_fields()
    fields: list[FieldSpec] = []
    for name in include:
        if name in inline:
            fields.append(inline[name])  # type-local override, same position
        elif name in common:
            fields.append(common[name])
        else:
            known = ", ".join(sorted(common)) or "(none)"
            raise ConfigError(
                f"{slug}/{_SPEC_FILE}: include names '{name}', which common/fields.toml "
                f"does not define. Available shared fields: {known}"
            )

    included = set(include)
    fields.extend(f for n, f in inline.items() if n not in included)
    return fields


def _validate_spec(spec: WorkItemTypeSpec) -> None:
    """Cross-check the parts pydantic cannot see on its own."""
    names = [f.name for f in spec.fields]
    duplicates = {n for n in names if names.count(n) > 1}
    if duplicates:
        raise ConfigError(f"{spec.slug}: duplicate field(s) {sorted(duplicates)}")

    for spec_field in spec.fields:
        unknown_lint = set(spec_field.lint) - LINT_NAMES
        if unknown_lint:
            raise ConfigError(
                f"{spec.slug}: field '{spec_field.name}' names unknown lint rule(s) "
                f"{sorted(unknown_lint)}. Available: {sorted(LINT_NAMES)}"
            )

    known = {f.name for f in spec.fields}
    for spec_field in spec.fields:
        for section in spec_field.compose:
            if section.field not in known:
                raise ConfigError(
                    f"{spec.slug}: field '{spec_field.name}' composes from "
                    f"'{section.field}', which the type does not define. "
                    f"Known fields: {', '.join(names)}"
                )
            if section.field == spec_field.name:
                raise ConfigError(f"{spec.slug}: field '{spec_field.name}' composes from itself")

    for attr in ("narrative_field", "title_field"):
        target = getattr(spec, attr)
        if target and spec.field(target) is None:
            raise ConfigError(f"{spec.slug}: {attr} = '{target}' is not one of its fields")


# ── prompts ───────────────────────────────────────────────────────────────────


def resolve_prompt(spec: WorkItemTypeSpec, name: str) -> str:
    """Return a prompt partial's text: type-local first, then ``common/``.

    ``name`` comes from spec data, so reject anything that could escape the
    package directory.
    """
    if name.endswith(".md"):
        name = name[: -len(".md")]
    # Prompt names are flat basenames. Reject separators outright rather than
    # relying on Path.is_absolute(), which is false for "/etc/passwd" on Windows.
    if not name or ".." in name or "/" in name or "\\" in name:
        raise ConfigError(f"Invalid prompt name {name!r}")

    candidates = [
        _DIR / spec.slug / _PROMPT_DIR / f"{name}.md",
        _COMMON / _PROMPT_DIR / f"{name}.md",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return _strip_header(candidate.read_text(encoding="utf-8"))

    searched = ", ".join(str(c.relative_to(_DIR)) for c in candidates)
    raise ConfigError(f"Prompt '{name}' not found for type '{spec.slug}'. Looked in: {searched}")


def _strip_header(text: str) -> str:
    """Drop the leading ``<!-- ... -->`` bookkeeping block.

    The header carries the call site and prompt version for reviewers; sending it
    to the model would ship a dozen blocks of instruction-shaped prose per call.
    """
    stripped = text.lstrip()
    if not stripped.startswith("<!--"):
        return text.strip() + "\n"
    end = stripped.find("-->")
    if end == -1:
        return stripped.strip() + "\n"
    return stripped[end + len("-->") :].strip() + "\n"
