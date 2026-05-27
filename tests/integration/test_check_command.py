"""End-to-end tests for `pbi-report --check` with mocked ADO."""

from __future__ import annotations

from pathlib import Path

import pytest
import respx
from httpx import Response

from pbi_agent.cli import _cmd_check

# Minimal config used by all tests in this module
_CONFIG_TOML = """\
[azure_devops]
org_url     = "https://dev.azure.com/testorg"
project     = "TestProject"
pat_env_var = "ADO_PAT"

[defaults]
area_path      = "TestProject\\\\MyArea"
iteration_path = "TestProject"
parent_id      = 123
"""

_BASE = "https://dev.azure.com/testorg/TestProject"


@pytest.fixture()
def config_file(tmp_path: Path) -> Path:
    p = tmp_path / "pbi-agent.toml"
    p.write_text(_CONFIG_TOML, encoding="utf-8")
    return p


@respx.mock
def test_check_success(
    config_file: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("ADO_PAT", "valid-pat")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-fake")

    # area_path "TestProject\MyArea" → child "MyArea"
    respx.get(url__regex=r"classificationnodes/Areas/MyArea").mock(
        return_value=Response(200, json={"id": 1, "name": "MyArea"})
    )
    # iteration_path "TestProject" → child "" → root Iterations
    respx.get(url__regex=r"classificationnodes/Iterations").mock(
        return_value=Response(200, json={"id": 2, "name": "TestProject"})
    )
    # parent_id 123 is a Feature
    respx.get(url__regex=r"workitems/123").mock(
        return_value=Response(200, json={"fields": {"System.WorkItemType": "Feature"}})
    )

    exit_code = _cmd_check(config_file)
    assert exit_code == 0

    captured = capsys.readouterr()
    assert "Config OK" in captured.err
    assert "area_path" in captured.err
    assert "iteration_path" in captured.err
    assert "Feature" in captured.err
    assert "All checks passed" in captured.err


@respx.mock
def test_check_missing_pat(
    config_file: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delenv("ADO_PAT", raising=False)

    exit_code = _cmd_check(config_file)
    assert exit_code == 1

    captured = capsys.readouterr()
    assert "ADO_PAT" in captured.err


@respx.mock
def test_check_bad_pat_401(
    config_file: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("ADO_PAT", "bad-pat")

    respx.get(url__regex=r"classificationnodes/Areas").mock(
        return_value=Response(401, text="Unauthorized")
    )

    exit_code = _cmd_check(config_file)
    assert exit_code == 1

    captured = capsys.readouterr()
    assert "authentication" in captured.err.lower() or "ADO_PAT" in captured.err


@respx.mock
def test_check_area_path_not_found(
    config_file: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("ADO_PAT", "valid-pat")

    respx.get(url__regex=r"classificationnodes/Areas").mock(
        return_value=Response(404, text="Not Found")
    )
    respx.get(url__regex=r"classificationnodes/Iterations").mock(
        return_value=Response(200, json={"id": 2})
    )
    respx.get(url__regex=r"workitems/123").mock(
        return_value=Response(200, json={"fields": {"System.WorkItemType": "Feature"}})
    )

    exit_code = _cmd_check(config_file)
    assert exit_code == 1

    captured = capsys.readouterr()
    assert "MyArea" in captured.err or "area_path" in captured.err


@respx.mock
def test_check_parent_not_feature(
    config_file: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("ADO_PAT", "valid-pat")

    respx.get(url__regex=r"classificationnodes/Areas/MyArea").mock(
        return_value=Response(200, json={"id": 1})
    )
    respx.get(url__regex=r"classificationnodes/Iterations").mock(
        return_value=Response(200, json={"id": 2})
    )
    # parent is a Task, not a Feature
    respx.get(url__regex=r"workitems/123").mock(
        return_value=Response(200, json={"fields": {"System.WorkItemType": "Task"}})
    )

    exit_code = _cmd_check(config_file)
    assert exit_code == 1

    captured = capsys.readouterr()
    assert "Task" in captured.err or "Feature" in captured.err
