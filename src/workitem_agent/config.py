"""Configuration loader for workitem-agent.

Lookup order (DESIGN §4.1):
1. Explicit path passed by the caller
2. ./workitem-agent.toml in the current working directory
3. ~/.config/workitem-agent/config.toml
4-5. The legacy pbi-agent names, so a checkout predating the rename keeps working.
"""

from __future__ import annotations

import logging
import tomllib
from pathlib import Path

from pydantic import ValidationError as PydanticValidationError

from workitem_agent.errors import ConfigError
from workitem_agent.models import AgentConfig

logger = logging.getLogger(__name__)


def _default_candidates() -> list[Path]:
    return [
        Path.cwd() / "workitem-agent.toml",
        Path.home() / ".config" / "workitem-agent" / "config.toml",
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
        "Create pbi-agent.toml in the current directory, or pass --config <path>."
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
