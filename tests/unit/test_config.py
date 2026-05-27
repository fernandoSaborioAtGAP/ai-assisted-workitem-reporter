"""Unit tests for config loader — Phase 0."""

from __future__ import annotations

from pathlib import Path

import pytest

from pbi_agent.config import load_config
from pbi_agent.errors import ConfigError


def test_load_config_missing_explicit_path_raises_config_error() -> None:
    """load_config() with a nonexistent explicit path raises ConfigError."""
    with pytest.raises(ConfigError):
        load_config(Path("/nonexistent/path/to/pbi-agent.toml"))


def test_load_config_no_file_in_temp_dir(tmp_path: Path) -> None:
    """load_config() with no config file in lookup chain raises ConfigError."""
    import os

    original = os.getcwd()
    try:
        os.chdir(tmp_path)
        with pytest.raises(ConfigError, match="No config file found"):
            load_config()
    finally:
        os.chdir(original)
