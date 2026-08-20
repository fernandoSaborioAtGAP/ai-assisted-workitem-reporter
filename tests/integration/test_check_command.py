"""End-to-end tests for `workitem-report --check` with mocked ADO."""

from __future__ import annotations

from pathlib import Path

import pytest
import respx
from httpx import Response

from workitem_agent.cli import _cmd_check

# Minimal config used by all tests in this module
_CONFIG_TOML = """\
[azure_devops]
org_url     = "https://dev.azure.com/testorg"
project     = "TestProject"
pat_env_var = "ADO_PAT"

[defaults]
area_path      = "TestProject\\\\MyArea"
iteration_path = "TestProject"
relations      = [{ id = 123, relation = "parent" }]
"""

_BASE = "https://dev.azure.com/testorg/TestProject"

#: Every ADO field the shipped PBI spec writes, so --check's field-existence
#: probe finds them all. Mirrors witypes/common/fields.toml.
_PBI_FIELDS = [
    {"referenceName": "System.Title", "alwaysRequired": True},
    {"referenceName": "System.Description", "alwaysRequired": False},
    {"referenceName": "Microsoft.VSTS.Common.AcceptanceCriteria", "alwaysRequired": False},
    {"referenceName": "System.AreaPath", "alwaysRequired": False},
    {"referenceName": "System.IterationPath", "alwaysRequired": False},
    {"referenceName": "System.Tags", "alwaysRequired": False},
]


def _mock_type_fields(fields: list[dict[str, object]] | None = None) -> None:
    """Mock the work-item-type field listing --check probes."""
    respx.get(url__regex=r"workitemtypes/.+/fields").mock(
        return_value=Response(200, json={"value": fields if fields is not None else _PBI_FIELDS})
    )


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
    _mock_type_fields()

    exit_code = _cmd_check(config_file)
    assert exit_code == 0

    captured = capsys.readouterr()
    assert "Config OK" in captured.err
    assert "product_backlog_item" in captured.err
    assert "area_path" in captured.err
    assert "iteration_path" in captured.err
    assert "spec field(s) exist" in captured.err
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
def test_check_fails_when_the_type_lacks_a_field_the_spec_writes(
    config_file: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The whole point of the probe: catch a process-template mismatch at startup.

    Without it this surfaces as an HTTP 400 partway through creating a work item.
    """
    monkeypatch.setenv("ADO_PAT", "valid-pat")
    respx.get(url__regex=r"classificationnodes/Areas/MyArea").mock(
        return_value=Response(200, json={"id": 1})
    )
    respx.get(url__regex=r"classificationnodes/Iterations").mock(
        return_value=Response(200, json={"id": 2})
    )
    # This project's process has no Acceptance Criteria on the type.
    _mock_type_fields(
        [f for f in _PBI_FIELDS if f["referenceName"] != "Microsoft.VSTS.Common.AcceptanceCriteria"]
    )

    assert _cmd_check(config_file) == 1

    captured = capsys.readouterr()
    assert "Microsoft.VSTS.Common.AcceptanceCriteria" in captured.err
    assert "spec.toml" in captured.err


@respx.mock
def test_check_reports_required_fields_the_spec_does_not_set(
    config_file: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A note, not an error: ADO supplies a default for these, but be explicit."""
    monkeypatch.setenv("ADO_PAT", "valid-pat")
    respx.get(url__regex=r"classificationnodes/Areas/MyArea").mock(
        return_value=Response(200, json={"id": 1})
    )
    respx.get(url__regex=r"classificationnodes/Iterations").mock(
        return_value=Response(200, json={"id": 2})
    )
    _mock_type_fields(
        [*_PBI_FIELDS, {"referenceName": "Microsoft.VSTS.Common.ValueArea", "alwaysRequired": True}]
    )

    assert _cmd_check(config_file) == 0

    captured = capsys.readouterr()
    assert "Microsoft.VSTS.Common.ValueArea" in captured.err
    assert "constants" in captured.err


@respx.mock
def test_check_fails_for_a_type_missing_from_the_project(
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
    respx.get(url__regex=r"workitemtypes/.+/fields").mock(
        return_value=Response(404, text="Not Found")
    )

    assert _cmd_check(config_file) == 1
    assert "does not exist in this project" in capsys.readouterr().err


@respx.mock
def test_check_accepts_the_short_form_and_reports_the_canonical_slug(
    config_file: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """`--check --type PBI` must behave exactly like the long slug."""
    monkeypatch.setenv("ADO_PAT", "valid-pat")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-fake")
    respx.get(url__regex=r"classificationnodes/Areas/MyArea").mock(
        return_value=Response(200, json={"id": 1, "name": "MyArea"})
    )
    respx.get(url__regex=r"classificationnodes/Iterations").mock(
        return_value=Response(200, json={"id": 2, "name": "TestProject"})
    )
    _mock_type_fields()

    assert _cmd_check(config_file, "PBI") == 0

    captured = capsys.readouterr()
    assert "product_backlog_item" in captured.err
    assert "PBI  ->" not in captured.err  # the slug is what gets echoed, not the alias
    assert "All checks passed" in captured.err


def test_check_rejects_an_unknown_type(
    config_file: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _cmd_check(config_file, "no_such_type") == 1
    captured = capsys.readouterr()
    assert "no_such_type" in captured.err
    assert "product_backlog_item" in captured.err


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
    _mock_type_fields()

    exit_code = _cmd_check(config_file)
    assert exit_code == 1

    captured = capsys.readouterr()
    assert "MyArea" in captured.err or "area_path" in captured.err
