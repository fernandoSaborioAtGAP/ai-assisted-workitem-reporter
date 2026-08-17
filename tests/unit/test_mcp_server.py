"""Unit tests for mcp_server tool handlers and main() entry point."""

from __future__ import annotations

import sys
from contextlib import contextmanager
from unittest.mock import MagicMock, patch

import pytest

from tests.conftest import make_draft
from workitem_agent.models import (
    Draft,
    DraftResponse,
    MissingField,
    SearchCandidate,
    SearchResponse,
    SubmitResponseAppended,
    SubmitResponseCreated,
    SubmitResponseNoAction,
)


@contextmanager
def _mock_ctx():
    """Patch load_config and TelemetryRecorder so tools don't need a real config."""
    config = MagicMock()
    recorder = MagicMock()
    with (
        patch("workitem_agent.mcp_server.load_config", return_value=config),
        patch("workitem_agent.mcp_server.TelemetryRecorder", return_value=recorder),
    ):
        yield


def _sample_draft() -> Draft:
    return make_draft(
        title="[Elekta-Mosaiq][Zero Stubs] Login crash",
        description="App crashes after 30s idle on login screen.",
        acceptance_criteria=[],
        area_path="Elekta-Mosaiq",
        iteration_path="Elekta-Mosaiq\\Sprint 1",
    )


# ── pbi_draft ─────────────────────────────────────────────────────────────────


async def test_pbi_draft_returns_ready_shape():
    from workitem_agent.mcp_server import pbi_draft

    response = DraftResponse(status="ready", draft=_sample_draft())
    with _mock_ctx(), patch("workitem_agent.mcp_server.core_draft", return_value=response):
        result = await pbi_draft("Login crashes after 30s idle")

    assert result["status"] == "ready"
    assert result["draft"]["title"] == "[Elekta-Mosaiq][Zero Stubs] Login crash"
    assert "missing" in result
    assert "warnings" in result


async def test_pbi_draft_forwards_the_type_parameter_as_an_override():
    from workitem_agent.mcp_server import pbi_draft

    response = DraftResponse(status="ready", draft=_sample_draft())
    with (
        _mock_ctx(),
        patch("workitem_agent.mcp_server.core_draft", return_value=response) as mock_draft,
    ):
        await pbi_draft("some input", type="product_backlog_item")

    assert mock_draft.call_args.kwargs["overrides"] == {"work_item_type": "product_backlog_item"}


async def test_pbi_draft_without_a_type_sends_no_override():
    """Omitting `type` must fall through to the configured default, not force one."""
    from workitem_agent.mcp_server import pbi_draft

    response = DraftResponse(status="ready", draft=_sample_draft())
    with (
        _mock_ctx(),
        patch("workitem_agent.mcp_server.core_draft", return_value=response) as mock_draft,
    ):
        await pbi_draft("some input")

    assert mock_draft.call_args.kwargs["overrides"] is None


async def test_pbi_draft_type_parameter_beats_the_overrides_key():
    """The documented parameter is what shows up in the tool schema, so it wins."""
    from workitem_agent.mcp_server import pbi_draft

    response = DraftResponse(status="ready", draft=_sample_draft())
    with (
        _mock_ctx(),
        patch("workitem_agent.mcp_server.core_draft", return_value=response) as mock_draft,
    ):
        await pbi_draft(
            "some input",
            type="product_backlog_item",
            overrides={"work_item_type": "something_else", "relations": []},
        )

    overrides = mock_draft.call_args.kwargs["overrides"]
    assert overrides["work_item_type"] == "product_backlog_item"
    assert overrides["relations"] == []


async def test_pbi_draft_returns_needs_info_shape():
    from workitem_agent.mcp_server import pbi_draft

    response = DraftResponse(
        status="needs_info",
        missing=[
            MissingField(
                field="acceptance_criteria",
                reason="no criteria found",
                prompt="What needs to be true for this PBI to be done?",
            )
        ],
    )
    with _mock_ctx(), patch("workitem_agent.mcp_server.core_draft", return_value=response):
        result = await pbi_draft("Something crashed")

    assert result["status"] == "needs_info"
    assert len(result["missing"]) == 1
    assert result["missing"][0]["field"] == "acceptance_criteria"
    assert result["missing"][0]["prompt"] == "What needs to be true for this PBI to be done?"


async def test_pbi_draft_passes_attachments_and_overrides():
    from workitem_agent.mcp_server import pbi_draft

    response = DraftResponse(status="ready", draft=_sample_draft())
    with (
        _mock_ctx(),
        patch("workitem_agent.mcp_server.core_draft", return_value=response) as mock_draft,
    ):
        await pbi_draft("text", attachments=["a.png"], overrides={"tags": ["Sprint 3"]})

    call_kwargs = mock_draft.call_args
    assert call_kwargs.kwargs["overrides"] == {"tags": ["Sprint 3"]}
    paths = call_kwargs.kwargs["attachment_paths"]
    assert paths is not None and len(paths) == 1
    assert str(paths[0]) == "a.png"


async def test_workitem_draft_hands_preuploaded_attachments_back():
    """A client re-calling after needs_info returns draft.attachments, not paths.

    Re-passing `attachments` would upload the same files again and orphan the
    first blobs, which ADO garbage-collects.
    """
    from workitem_agent.mcp_server import workitem_draft

    url = "https://dev.azure.com/org/_apis/wit/attachments/abc?fileName=shot.png"
    response = DraftResponse(status="ready", draft=_sample_draft())
    with (
        _mock_ctx(),
        patch("workitem_agent.mcp_server.core_draft", return_value=response) as mock_draft,
    ):
        await workitem_draft(
            "text",
            preuploaded=[{"name": "shot.png", "url": url, "is_image": True}],
        )

    carried = mock_draft.call_args.kwargs["preuploaded"]
    assert mock_draft.call_args.kwargs["attachment_paths"] is None
    assert [(a.name, a.url, a.is_image) for a in carried] == [("shot.png", url, True)]


async def test_workitem_draft_accepts_bare_preuploaded_urls():
    """The legacy URL-list shape is coerced, so an older client keeps working."""
    from workitem_agent.mcp_server import workitem_draft

    url = "https://dev.azure.com/org/_apis/wit/attachments/abc?fileName=trace.txt"
    response = DraftResponse(status="ready", draft=_sample_draft())
    with (
        _mock_ctx(),
        patch("workitem_agent.mcp_server.core_draft", return_value=response) as mock_draft,
    ):
        await workitem_draft("text", preuploaded=[url])

    carried = mock_draft.call_args.kwargs["preuploaded"]
    assert [(a.name, a.is_image) for a in carried] == [("trace.txt", False)]


# ── pbi_submit ────────────────────────────────────────────────────────────────


async def test_pbi_submit_created_shape():
    from workitem_agent.mcp_server import pbi_submit

    response = SubmitResponseCreated(
        status="created",
        work_item_type="product_backlog_item",
        work_item_id=791987,
        url="https://dev.azure.com/org/proj/_workitems/edit/791987",
        title="[Elekta-Mosaiq][Zero Stubs] Login crash",
    )
    with _mock_ctx(), patch("workitem_agent.mcp_server.core_submit", return_value=response):
        result = await pbi_submit(_sample_draft().model_dump())

    assert result["status"] == "created"
    assert result["pbi_id"] == 791987
    assert "url" in result
    assert "weak_matches" in result


async def test_pbi_submit_appended_shape():
    from workitem_agent.mcp_server import pbi_submit

    response = SubmitResponseAppended(
        status="duplicate_appended",
        work_item_type="product_backlog_item",
        work_item_id=787869,
        url="https://dev.azure.com/org/proj/_workitems/edit/787869",
        similarity=0.91,
        comment_added="New occurrence: also crashes on network timeout",
    )
    with _mock_ctx(), patch("workitem_agent.mcp_server.core_submit", return_value=response):
        result = await pbi_submit(_sample_draft().model_dump())

    assert result["status"] == "duplicate_appended"
    assert result["pbi_id"] == 787869
    assert result["similarity"] == pytest.approx(0.91)
    assert result["comment_added"] == "New occurrence: also crashes on network timeout"


async def test_pbi_submit_no_action_shape():
    from workitem_agent.mcp_server import pbi_submit

    response = SubmitResponseNoAction(
        status="duplicate_no_new_info",
        work_item_type="product_backlog_item",
        work_item_id=787869,
        url="https://dev.azure.com/org/proj/_workitems/edit/787869",
        similarity=0.93,
        reason="All information already documented in the existing PBI.",
    )
    with _mock_ctx(), patch("workitem_agent.mcp_server.core_submit", return_value=response):
        result = await pbi_submit(_sample_draft().model_dump())

    assert result["status"] == "duplicate_no_new_info"
    assert result["reason"] == "All information already documented in the existing PBI."
    assert result["similarity"] == pytest.approx(0.93)


async def test_pbi_submit_accepts_draft_response_dict():
    """pbi_submit must accept the full DraftResponse dict that pbi_draft returns."""
    from workitem_agent.mcp_server import pbi_submit

    draft_response_dict = DraftResponse(
        status="ready",
        draft=_sample_draft(),
    ).model_dump()

    response = SubmitResponseCreated(
        status="created",
        work_item_type="product_backlog_item",
        work_item_id=791987,
        url="https://dev.azure.com/org/proj/_workitems/edit/791987",
        title="[Elekta-Mosaiq][Zero Stubs] Login crash",
    )
    with _mock_ctx(), patch("workitem_agent.mcp_server.core_submit", return_value=response):
        result = await pbi_submit(draft_response_dict)

    assert result["status"] == "created"
    assert result["pbi_id"] == 791987


async def test_pbi_submit_reports_an_unusable_draft_instead_of_crashing():
    """``work_item_type`` is required with no default, so a draft dict saved by an
    older build no longer validates. MCP must answer with data, not a traceback."""
    from workitem_agent.mcp_server import pbi_submit

    legacy = {
        "title": "[Elekta-Mosaiq][Zero Stubs] Login crash",
        "description": "<p>Crash.</p>",
        "acceptance_criteria": ["Login succeeds with a valid password"],
        "area_path": "Proj\\Area",
        "iteration_path": "Proj",
    }
    with _mock_ctx(), patch("workitem_agent.mcp_server.core_submit") as mock_submit:
        result = await pbi_submit(legacy)

    assert result["status"] == "error"
    assert result["error"] == "invalid draft"
    assert any(d["loc"] == ("work_item_type",) for d in result["detail"])  # type: ignore[index]
    mock_submit.assert_not_called()


# ── pbi_search ────────────────────────────────────────────────────────────────


async def test_pbi_search_returns_search_response_shape():
    from workitem_agent.mcp_server import pbi_search

    response = SearchResponse(
        query="login crash timeout",
        candidates=[
            SearchCandidate(
                id=787869,
                title="Login crash on timeout",
                similarity=0.91,
                url="https://dev.azure.com/org/proj/_workitems/edit/787869",
            ),
            SearchCandidate(
                id=776543,
                title="Idle timeout handling",
                similarity=0.74,
                url="https://dev.azure.com/org/proj/_workitems/edit/776543",
            ),
        ],
    )
    with _mock_ctx(), patch("workitem_agent.mcp_server.core_search", return_value=response):
        result = await pbi_search("login crash timeout")

    assert result["query"] == "login crash timeout"
    assert len(result["candidates"]) == 2
    assert result["candidates"][0]["id"] == 787869
    assert result["candidates"][0]["similarity"] == pytest.approx(0.91)


async def test_pbi_search_passes_scope():
    from workitem_agent.mcp_server import pbi_search

    response = SearchResponse(query="q", candidates=[])
    with (
        _mock_ctx(),
        patch("workitem_agent.mcp_server.core_search", return_value=response) as mock_search,
    ):
        await pbi_search("q", scope="project")

    assert mock_search.call_args.kwargs["scope"] == "project"


# ── main() ────────────────────────────────────────────────────────────────────


def test_main_http_exits_if_token_env_var_unset(monkeypatch):
    from workitem_agent.mcp_server import main

    monkeypatch.setattr(sys, "argv", ["pbi-agent-mcp", "--transport", "http", "--port", "3001"])
    monkeypatch.delenv("MCP_AUTH_TOKEN", raising=False)

    with pytest.raises(SystemExit):
        main()


def test_main_http_exits_if_custom_token_env_var_unset(monkeypatch):
    from workitem_agent.mcp_server import main

    monkeypatch.setattr(
        sys,
        "argv",
        ["pbi-agent-mcp", "--transport", "http", "--auth-token-env-var", "MY_TOKEN"],
    )
    monkeypatch.delenv("MY_TOKEN", raising=False)

    with pytest.raises(SystemExit):
        main()
