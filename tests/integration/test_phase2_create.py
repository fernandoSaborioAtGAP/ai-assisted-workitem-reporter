"""Integration tests: extractor mock + create_work_item + CLI flow."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import respx
from httpx import Response

from tests.conftest import make_config, make_draft, make_tcfg
from workitem_agent.ado.client import AdoClient
from workitem_agent.ado.workitems import create_work_item
from workitem_agent.cli import _cmd_report
from workitem_agent.engine.validator import validate
from workitem_agent.models import (
    AgentConfig,
    Attachment,
    DescriptionQualityResult,
    Draft,
    Relation,
    ResolvedTypeConfig,
)
from workitem_agent.telemetry import TelemetryRecorder
from workitem_agent.witypes import load_spec

PBI_SPEC = load_spec("product_backlog_item")

ORG = "https://dev.azure.com/testorg"
PROJECT = "TestProject"
PAT = "fake-pat"
BASE = f"{ORG}/{PROJECT}"


def _make_client() -> AdoClient:
    return AdoClient(ORG, PROJECT, PAT)


def _make_draft(**overrides: object) -> Draft:
    defaults: dict[str, object] = {
        "title": "[Prepend] Test PBI title",
        "description": "<p>Something is broken here.</p>",
        "acceptance_criteria": ["The feature works correctly in all cases"],
        "area_path": f"{PROJECT}\\MyArea",
        "iteration_path": PROJECT,
        "tags": ["regression"],
        "relations": [Relation(id=123, relation="parent")],
    }
    return make_draft(**{**defaults, **overrides})


_CONFIG_KWARGS: dict[str, object] = {
    "org_url": ORG,
    "project": PROJECT,
    "relations": [Relation(id=123, relation="parent")],
    "prepend": "[Prepend]",
    "require_subtype_tag": False,
    "extractor_model": "claude-sonnet-4-6",
    "api_key_env_var": "ANTHROPIC_API_KEY",
}


def _make_config() -> AgentConfig:
    return make_config(**_CONFIG_KWARGS)  # type: ignore[arg-type]


def _make_tcfg() -> ResolvedTypeConfig:
    return make_tcfg(**_CONFIG_KWARGS)


def _make_recorder() -> TelemetryRecorder:
    return TelemetryRecorder("test", None)


#: The exact endpoint a Product Backlog Item must be posted to. Asserting the
#: full, escaped path rather than a "workitems/$Product" prefix is what makes
#: these tests able to catch a type routed to the wrong endpoint.
_PBI_ENDPOINT_RE = r"workitems/\$Product%20Backlog%20Item(\?|$)"

# ── create_work_item ────────────────────────────────────────────────────────────────


@respx.mock
@pytest.mark.asyncio
async def test_create_work_item_posts_correct_fields() -> None:
    captured: dict[str, object] = {}

    async def capture(request: respx.models.Request) -> Response:  # type: ignore[name-defined]
        captured["body"] = json.loads(request.content)
        captured["content_type"] = request.headers.get("content-type", "")
        return Response(200, json={"id": 99001, "fields": {}})

    respx.post(url__regex=_PBI_ENDPOINT_RE).mock(side_effect=capture)

    draft = _make_draft()
    client = _make_client()
    result = await create_work_item(client, draft, PBI_SPEC)

    assert result["id"] == 99001
    assert "json-patch+json" in str(captured["content_type"])

    ops = {op["path"]: op["value"] for op in captured["body"]}  # type: ignore[index]
    assert ops["/fields/System.Title"] == draft.title
    assert ops["/fields/System.AreaPath"] == draft.area_path
    assert ops["/fields/System.IterationPath"] == draft.iteration_path
    assert "<li>" in ops["/fields/Microsoft.VSTS.Common.AcceptanceCriteria"]
    assert "regression" in str(ops.get("/fields/System.Tags", ""))


@respx.mock
@pytest.mark.asyncio
async def test_create_work_item_includes_parent_link() -> None:
    captured: dict[str, object] = {}

    async def capture(request: respx.models.Request) -> Response:  # type: ignore[name-defined]
        captured["body"] = json.loads(request.content)
        return Response(200, json={"id": 99002, "fields": {}})

    respx.post(url__regex=_PBI_ENDPOINT_RE).mock(side_effect=capture)

    draft = _make_draft(relations=[Relation(id=123, relation="parent")])
    client = _make_client()
    await create_work_item(client, draft, PBI_SPEC)

    relations = [op for op in captured["body"] if op["path"] == "/relations/-"]  # type: ignore[index]
    assert len(relations) == 1
    assert relations[0]["value"]["rel"] == "System.LinkTypes.Hierarchy-Reverse"
    assert "workItems/123" in relations[0]["value"]["url"]


@respx.mock
@pytest.mark.asyncio
async def test_create_work_item_no_links_when_empty() -> None:
    captured: dict[str, object] = {}

    async def capture(request: respx.models.Request) -> Response:  # type: ignore[name-defined]
        captured["body"] = json.loads(request.content)
        return Response(200, json={"id": 99003, "fields": {}})

    respx.post(url__regex=_PBI_ENDPOINT_RE).mock(side_effect=capture)

    draft = _make_draft(relations=[])
    client = _make_client()
    await create_work_item(client, draft, PBI_SPEC)

    relations = [op for op in captured["body"] if op["path"] == "/relations/-"]  # type: ignore[index]
    assert len(relations) == 0


@respx.mock
@pytest.mark.asyncio
async def test_create_work_item_includes_multiple_relation_kinds() -> None:
    captured: dict[str, object] = {}

    async def capture(request: respx.models.Request) -> Response:  # type: ignore[name-defined]
        captured["body"] = json.loads(request.content)
        return Response(200, json={"id": 99004, "fields": {}})

    respx.post(url__regex=_PBI_ENDPOINT_RE).mock(side_effect=capture)

    draft = _make_draft(
        relations=[
            Relation(id=123, relation="parent"),
            Relation(id=456, relation="related"),
            Relation(id=789, relation="System.LinkTypes.Dependency-Forward"),
        ]
    )
    client = _make_client()
    await create_work_item(client, draft, PBI_SPEC)

    relations = [op for op in captured["body"] if op["path"] == "/relations/-"]  # type: ignore[index]
    by_url = {op["value"]["url"].rsplit("/", 1)[-1]: op["value"]["rel"] for op in relations}
    assert by_url["123"] == "System.LinkTypes.Hierarchy-Reverse"
    assert by_url["456"] == "System.LinkTypes.Related"
    assert by_url["789"] == "System.LinkTypes.Dependency-Forward"  # raw passthrough


@respx.mock
@pytest.mark.asyncio
async def test_create_work_item_links_attachments() -> None:
    """Uploaded evidence is linked as AttachedFile relations alongside the fields."""
    captured: dict[str, object] = {}

    async def capture(request: respx.models.Request) -> Response:  # type: ignore[name-defined]
        captured["body"] = json.loads(request.content)
        return Response(200, json={"id": 99005, "fields": {}})

    respx.post(url__regex=_PBI_ENDPOINT_RE).mock(side_effect=capture)

    png_url = f"{ORG}/_apis/wit/attachments/abc?fileName=shot.png"
    pdf_url = f"{ORG}/_apis/wit/attachments/def?fileName=trace.pdf"
    draft = _make_draft(
        attachments=[
            Attachment(name="shot.png", url=png_url, is_image=True),
            Attachment(name="trace.pdf", url=pdf_url, is_image=False),
        ]
    )
    client = _make_client()
    await create_work_item(client, draft, PBI_SPEC)

    relations = [op for op in captured["body"] if op["path"] == "/relations/-"]  # type: ignore[index]
    attached = [op for op in relations if op["value"]["rel"] == "AttachedFile"]
    assert [op["value"]["url"] for op in attached] == [png_url, pdf_url]
    assert all(op["value"]["attributes"] == {"comment": ""} for op in attached)


# ── validator (existence-only) ────────────────────────────────────────────────


def test_validate_empty_title_fails() -> None:
    draft = _make_draft(title="")
    result = validate(draft, tcfg=_make_tcfg(), api_key="fake-key", recorder=_make_recorder())
    assert not result.ok
    assert any(e.field == "title" for e in result.errors)


def test_validate_empty_description_fails() -> None:
    draft = _make_draft(description="   ")
    result = validate(draft, tcfg=_make_tcfg(), api_key="fake-key", recorder=_make_recorder())
    assert not result.ok
    assert any(e.field == "description" for e in result.errors)


def test_validate_no_criteria_fails() -> None:
    draft = _make_draft(acceptance_criteria=[])
    result = validate(draft, tcfg=_make_tcfg(), api_key="fake-key", recorder=_make_recorder())
    assert not result.ok
    assert any(e.field == "acceptance_criteria" for e in result.errors)


@patch("workitem_agent.engine.validator._check_description_quality")
def test_validate_full_draft_passes(mock_dq: MagicMock) -> None:
    mock_dq.return_value = DescriptionQualityResult(
        covers_what=True,
        covers_where=True,
        covers_expected_vs_actual=True,
        missing_aspects=[],
        suggested_prompt="",
    )
    draft = _make_draft(
        description="<p>The login button does nothing when clicked on the settings page.</p>"
    )
    result = validate(draft, tcfg=_make_tcfg(), api_key="fake-key", recorder=_make_recorder())
    assert result.ok
    assert result.errors == []


# ── CLI integration ───────────────────────────────────────────────────────────


_CONFIG_TOML = f"""\
[azure_devops]
org_url     = "{ORG}"
project     = "{PROJECT}"
pat_env_var = "ADO_PAT"

[defaults]
area_path      = "{PROJECT}\\\\MyArea"
iteration_path = "{PROJECT}"
relations      = [{{ id = 123, relation = "parent" }}]

[title]
prepend             = "[Test]"
require_subtype_tag = false

[llm]
extractor_model           = "claude-sonnet-4-6"
description_quality_model = "claude-sonnet-4-6"
novelty_judge_model       = "claude-sonnet-4-6"
api_key_env_var           = "ANTHROPIC_API_KEY"

[telemetry]
enabled = false
"""


@pytest.fixture()
def config_file(tmp_path: Path) -> Path:
    p = tmp_path / "pbi-agent.toml"
    p.write_text(_CONFIG_TOML, encoding="utf-8")
    return p


@pytest.fixture()
def input_file(tmp_path: Path) -> Path:
    p = tmp_path / "issue.md"
    p.write_text(
        "## Bug: login fails on retry\n\nAfter a failed login the retry button is greyed out.\n"
        "Expected: retry is available immediately. Actual: retry is disabled for 30 seconds.",
        encoding="utf-8",
    )
    return p


_FAKE_DRAFT = make_draft(
    title="Login retry button disabled after failed attempt",
    description="<p>After a failed login the retry button is greyed out.</p>",
    acceptance_criteria=["The retry button is enabled immediately after a failed login attempt"],
    area_path=f"{PROJECT}\\MyArea",
    iteration_path=PROJECT,
    tags=[],
    relations=[Relation(id=123, relation="parent")],
)

_FAKE_EXTRACT_RETURN = (_FAKE_DRAFT, 500, 100)


@respx.mock
def test_cli_report_creates_pbi(
    config_file: Path,
    input_file: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("ADO_PAT", "valid-pat")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-fake")

    respx.post(url__regex=r"workitems/\$Product").mock(
        return_value=Response(200, json={"id": 88001, "fields": {}})
    )

    import argparse

    from workitem_agent.engine.dup_detector import DupResult

    args = argparse.Namespace(
        config=config_file,
        input=input_file,
        non_interactive=False,
        dry_run=False,
        json_output=False,
        batch=False,
        no_report=True,
    )

    with (
        patch("workitem_agent.engine.extractor.extract", return_value=_FAKE_EXTRACT_RETURN),
        patch("workitem_agent.core.find_duplicates", return_value=DupResult()),
        patch("workitem_agent.core.make_embedding_provider", return_value=None),
    ):
        exit_code = _cmd_report(args)

    assert exit_code == 0
    captured = capsys.readouterr()
    assert "Created PBI #88001" in captured.out
    assert "88001" in captured.out


@respx.mock
def test_cli_report_missing_input_file(
    config_file: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("ADO_PAT", "valid-pat")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-fake")

    import argparse

    args = argparse.Namespace(
        config=config_file,
        input=Path("/nonexistent/path/issue.md"),
        non_interactive=False,
        dry_run=False,
        json_output=False,
        batch=False,
        no_report=True,
    )
    exit_code = _cmd_report(args)

    assert exit_code == 1
    captured = capsys.readouterr()
    assert captured.err  # some error message printed
