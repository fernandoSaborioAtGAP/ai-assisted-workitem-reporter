"""Unit tests for config loader — Phase 0."""

from __future__ import annotations

from pathlib import Path

import pytest

from workitem_agent.config import load_config
from workitem_agent.errors import ConfigError

_MINIMAL_TOML = """\
[azure_devops]
org_url     = "https://dev.azure.com/example"
project     = "My Project"
pat_env_var = "ADO_PAT"

[defaults]
area_path      = "My Project\\\\Area"
iteration_path = "My Project"
"""


def test_load_config_missing_explicit_path_raises_config_error() -> None:
    """load_config() with a nonexistent explicit path raises ConfigError."""
    with pytest.raises(ConfigError):
        load_config(Path("/nonexistent/path/to/pbi-agent.toml"))


@pytest.fixture
def isolated_lookup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point cwd, home and the tool checkout at empty dirs under tmp_path.

    Returns the fake tool checkout root, so a test can drop a config there.
    """
    cwd, home, tool = tmp_path / "cwd", tmp_path / "home", tmp_path / "tool"
    for d in (cwd, home, tool):
        d.mkdir()
    monkeypatch.chdir(cwd)
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setattr(
        "workitem_agent.config._tool_config_path", lambda: tool / "workitem-agent.toml"
    )
    return tool


def test_load_config_no_file_in_temp_dir(isolated_lookup: Path) -> None:
    """load_config() with no config file in lookup chain raises ConfigError."""
    with pytest.raises(ConfigError, match="No config file found"):
        load_config()


def test_load_config_falls_back_to_tool_checkout(isolated_lookup: Path) -> None:
    """With nothing in cwd or home, the tool's own workitem-agent.toml is used."""
    (isolated_lookup / "workitem-agent.toml").write_text(_MINIMAL_TOML, encoding="utf-8")
    cfg = load_config()
    assert cfg.azure_devops.project == "My Project"


def test_load_config_cwd_beats_tool_checkout(isolated_lookup: Path) -> None:
    """A workitem-agent.toml in cwd wins over the tool checkout's."""
    (isolated_lookup / "workitem-agent.toml").write_text(_MINIMAL_TOML, encoding="utf-8")
    Path("workitem-agent.toml").write_text(
        _MINIMAL_TOML.replace("My Project", "Local Project"), encoding="utf-8"
    )
    cfg = load_config()
    assert cfg.azure_devops.project == "Local Project"


def test_tool_config_path_is_repo_root() -> None:
    """_tool_config_path() resolves to the checkout's root workitem-agent.toml."""
    from workitem_agent.config import _tool_config_path

    repo_root = Path(__file__).resolve().parents[2]
    assert _tool_config_path() == repo_root / "workitem-agent.toml"


def test_extraction_infer_tags_defaults_false(tmp_path: Path) -> None:
    """ExtractionConfig.infer_tags defaults to False when [extraction] is absent."""
    cfg_file = tmp_path / "pbi-agent.toml"
    cfg_file.write_text(_MINIMAL_TOML, encoding="utf-8")
    cfg = load_config(cfg_file)
    assert cfg.extraction.infer_tags is False


def test_extraction_infer_tags_can_be_set_true(tmp_path: Path) -> None:
    """ExtractionConfig.infer_tags is True when set in [extraction]."""
    cfg_file = tmp_path / "pbi-agent.toml"
    cfg_file.write_text(_MINIMAL_TOML + "\n[extraction]\ninfer_tags = true\n", encoding="utf-8")
    cfg = load_config(cfg_file)
    assert cfg.extraction.infer_tags is True


def test_report_defaults(tmp_path: Path) -> None:
    """ReportConfig defaults to enabled with dir='results' when [report] is absent."""
    cfg_file = tmp_path / "pbi-agent.toml"
    cfg_file.write_text(_MINIMAL_TOML, encoding="utf-8")
    cfg = load_config(cfg_file)
    assert cfg.report.enabled is True
    assert cfg.report.dir == "results"


def test_report_overrides(tmp_path: Path) -> None:
    """[report] overrides enabled and dir."""
    cfg_file = tmp_path / "pbi-agent.toml"
    cfg_file.write_text(
        _MINIMAL_TOML + '\n[report]\nenabled = false\ndir = "out/reports"\n', encoding="utf-8"
    )
    cfg = load_config(cfg_file)
    assert cfg.report.enabled is False
    assert cfg.report.dir == "out/reports"


def test_evidence_rename_defaults_on(tmp_path: Path) -> None:
    """EvidenceConfig.rename_on_success defaults to True when [evidence] is absent."""
    cfg_file = tmp_path / "pbi-agent.toml"
    cfg_file.write_text(_MINIMAL_TOML, encoding="utf-8")
    cfg = load_config(cfg_file)
    assert cfg.evidence.rename_on_success is True


def test_evidence_rename_can_be_disabled(tmp_path: Path) -> None:
    """[evidence] rename_on_success = false turns the directory rename off globally."""
    cfg_file = tmp_path / "pbi-agent.toml"
    cfg_file.write_text(
        _MINIMAL_TOML + "\n[evidence]\nrename_on_success = false\n", encoding="utf-8"
    )
    cfg = load_config(cfg_file)
    assert cfg.evidence.rename_on_success is False


def test_extractor_max_tokens_defaults(tmp_path: Path) -> None:
    """LlmConfig.extractor_max_tokens defaults to 16384 when [llm] is absent."""
    cfg_file = tmp_path / "pbi-agent.toml"
    cfg_file.write_text(_MINIMAL_TOML, encoding="utf-8")
    cfg = load_config(cfg_file)
    assert cfg.llm.extractor_max_tokens == 16384


def test_extractor_max_tokens_override(tmp_path: Path) -> None:
    """[llm] extractor_max_tokens is honoured when set."""
    cfg_file = tmp_path / "pbi-agent.toml"
    cfg_file.write_text(_MINIMAL_TOML + "\n[llm]\nextractor_max_tokens = 32000\n", encoding="utf-8")
    cfg = load_config(cfg_file)
    assert cfg.llm.extractor_max_tokens == 32000
