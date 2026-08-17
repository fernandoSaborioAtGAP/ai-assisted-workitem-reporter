"""Integration tests for Phase 6: novelty judge + append flow wired into submit()."""

from __future__ import annotations

import json
from typing import cast
from unittest.mock import patch

import pytest
import respx
from httpx import Response

from tests.conftest import make_config, make_draft
from workitem_agent.core import submit
from workitem_agent.engine.dup_detector import DupResult
from workitem_agent.errors import LLMError
from workitem_agent.models import (
    AgentConfig,
    Attachment,
    Draft,
    EmbeddingConfig,
    SearchCandidate,
)
from workitem_agent.telemetry import TelemetryRecorder

ORG = "https://dev.azure.com/testorg"
PROJECT = "TestProject"
PAT = "fake-pat"
STRONG_ID = 300
STRONG_URL = f"{ORG}/{PROJECT}/_workitems/edit/{STRONG_ID}"


def _make_draft(**overrides: object) -> Draft:
    defaults: dict[str, object] = {
        "title": "[Tag] Login crashes after timeout",
        "description": "<p>App crashes on login timeout.</p>",
        "acceptance_criteria": ["Login works after 30s timeout"],
        "area_path": f"{PROJECT}\\MyArea",
        "iteration_path": PROJECT,
        "tags": [],
        "relations": [],
    }
    return make_draft(**{**defaults, **overrides})


def _make_config() -> AgentConfig:
    return make_config(
        org_url=ORG,
        project=PROJECT,
        prepend="[Tag]",
        require_subtype_tag=False,
        embedding=EmbeddingConfig(provider="local"),
        api_key_env_var="ANTHROPIC_API_KEY",
        novelty_judge_model="claude-sonnet-4-6",
    )


def _make_recorder() -> TelemetryRecorder:
    return TelemetryRecorder(invocation_id="test-inv-id", path=None)


def _strong_candidate() -> SearchCandidate:
    return SearchCandidate(
        id=STRONG_ID,
        title="Login crashes after timeout",
        similarity=0.95,
        url=STRONG_URL,
    )


_EXISTING_PBI_RESPONSE = {
    "value": [
        {
            "id": STRONG_ID,
            "fields": {
                "System.Title": "Login crashes after timeout",
                "System.Description": "<p>Existing description.</p>",
                "System.History": "",
            },
        }
    ]
}


@respx.mock
def test_submit_strong_match_appended(monkeypatch: pytest.MonkeyPatch) -> None:
    """Strong match + judge says adds_new_info → PATCH discussion → SubmitResponseAppended."""
    monkeypatch.setenv("ADO_PAT", PAT)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-key")

    # Mock ADO fetch_work_items GET
    respx.get(url__regex=r"workitems.*ids=300").mock(
        return_value=Response(200, json=_EXISTING_PBI_RESPONSE)
    )
    respx.patch(url__regex=rf"workitems/{STRONG_ID}").mock(
        return_value=Response(200, json={"id": STRONG_ID})
    )

    dup_with_strong = DupResult(strong_matches=[_strong_candidate()])

    with (
        patch("workitem_agent.core.find_duplicates", return_value=dup_with_strong),
        patch("workitem_agent.core.make_embedding_provider", return_value=None),
        patch(
            "workitem_agent.core.judge_novelty",
            return_value=(True, "Crash also happens on the dashboard screen."),
        ),
    ):
        result = submit(_make_draft(), config=_make_config(), recorder=_make_recorder())

    assert result.status == "duplicate_appended"
    assert result.pbi_id == STRONG_ID
    assert result.similarity == pytest.approx(0.95)
    assert result.comment_added == "Crash also happens on the dashboard screen."


# ── the appended patch body (DESIGN §10.6) ────────────────────────────────────

PNG_URL = f"{ORG}/_apis/wit/attachments/abc-123?fileName=shot.png"
PDF_URL = f"{ORG}/_apis/wit/attachments/def-456?fileName=trace.pdf"


def _append_patch_body(draft: Draft, expect_attachments: int = 0) -> list[dict[str, object]]:
    """Run submit() through the append branch and return the PATCH body sent."""
    respx.get(url__regex=r"workitems.*ids=300").mock(
        return_value=Response(200, json=_EXISTING_PBI_RESPONSE)
    )
    route = respx.patch(url__regex=rf"workitems/{STRONG_ID}").mock(
        return_value=Response(200, json={"id": STRONG_ID})
    )

    with (
        patch(
            "workitem_agent.core.find_duplicates",
            return_value=DupResult(strong_matches=[_strong_candidate()]),
        ),
        patch("workitem_agent.core.make_embedding_provider", return_value=None),
        patch(
            "workitem_agent.core.judge_novelty",
            return_value=(True, "Crash also happens on the dashboard screen."),
        ),
    ):
        result = submit(draft, config=_make_config(), recorder=_make_recorder())

    assert result.status == "duplicate_appended"
    # comment_added stays plain prose so terminal output and the run report
    # remain readable; the HTML lives in the patch body only.
    assert "<" not in result.comment_added
    assert result.attachments_added == expect_attachments
    assert route.call_count == 1
    return cast(list[dict[str, object]], json.loads(route.calls[0].request.content))


@respx.mock
def test_append_links_attachments_and_embeds_images(monkeypatch: pytest.MonkeyPatch) -> None:
    """Evidence is linked to the existing item in the same patch as the comment.

    Without the AttachedFile ops the uploaded blobs stay unreferenced and ADO
    garbage-collects them, leaving a comment that points at nothing.
    """
    monkeypatch.setenv("ADO_PAT", PAT)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-key")

    draft = _make_draft(
        attachments=[
            Attachment(name="shot.png", url=PNG_URL, is_image=True),
            Attachment(name="trace.pdf", url=PDF_URL, is_image=False),
        ]
    )
    body = _append_patch_body(draft, expect_attachments=2)

    history = [op for op in body if op["path"] == "/fields/System.History"]
    assert len(history) == 1
    assert "Crash also happens on the dashboard screen." in str(history[0]["value"])
    assert f'<img src="{PNG_URL}"' in str(history[0]["value"])
    assert f'<a href="{PDF_URL}">trace.pdf</a>' in str(history[0]["value"])

    attached = [op for op in body if op["path"] == "/relations/-"]
    assert [op["value"]["rel"] for op in attached] == ["AttachedFile", "AttachedFile"]  # type: ignore[index]
    assert [op["value"]["url"] for op in attached] == [PNG_URL, PDF_URL]  # type: ignore[index]


@respx.mock
def test_append_without_attachments_is_history_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """No regression for the common case: one op, no relations."""
    monkeypatch.setenv("ADO_PAT", PAT)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-key")

    body = _append_patch_body(_make_draft())

    assert len(body) == 1
    assert body[0]["path"] == "/fields/System.History"


@respx.mock
def test_append_judge_never_sees_img_tags(monkeypatch: pytest.MonkeyPatch) -> None:
    """The <img> alt text is the file name — stripped before the judge reads it.

    This is what stopped the judge writing screenshot names into the comment.
    """
    monkeypatch.setenv("ADO_PAT", PAT)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-key")

    respx.get(url__regex=r"workitems.*ids=300").mock(
        return_value=Response(200, json=_EXISTING_PBI_RESPONSE)
    )
    respx.patch(url__regex=rf"workitems/{STRONG_ID}").mock(
        return_value=Response(200, json={"id": STRONG_ID})
    )

    draft = _make_draft(
        description=f'<p>App crashes.</p>\n<img src="{PNG_URL}" alt="shot.png" />',
        attachments=[Attachment(name="shot.png", url=PNG_URL, is_image=True)],
    )

    with (
        patch(
            "workitem_agent.core.find_duplicates",
            return_value=DupResult(strong_matches=[_strong_candidate()]),
        ),
        patch("workitem_agent.core.make_embedding_provider", return_value=None),
        patch(
            "workitem_agent.core.judge_novelty", return_value=(True, "New symptom.")
        ) as mock_judge,
    ):
        submit(draft, config=_make_config(), recorder=_make_recorder())

    judged_description = mock_judge.call_args.args[1]["description"]
    assert "<img" not in judged_description
    assert "shot.png" not in judged_description
    # Stripping the tags must not take the narrative with it.
    assert "<p>App crashes.</p>" in judged_description
    # The draft itself keeps its tags: that is how the image reaches a reader.
    assert "<img" in draft.description


@respx.mock
def test_submit_strong_match_no_action(monkeypatch: pytest.MonkeyPatch) -> None:
    """Strong match + judge says no new info → SubmitResponseNoAction (no ADO write)."""
    monkeypatch.setenv("ADO_PAT", PAT)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-key")

    respx.get(url__regex=r"workitems.*ids=300").mock(
        return_value=Response(200, json=_EXISTING_PBI_RESPONSE)
    )

    dup_with_strong = DupResult(strong_matches=[_strong_candidate()])

    with (
        patch("workitem_agent.core.find_duplicates", return_value=dup_with_strong),
        patch("workitem_agent.core.make_embedding_provider", return_value=None),
        patch("workitem_agent.core.judge_novelty", return_value=(False, None)),
    ):
        result = submit(_make_draft(), config=_make_config(), recorder=_make_recorder())

    assert result.status == "duplicate_no_new_info"
    assert result.pbi_id == STRONG_ID
    assert result.similarity == pytest.approx(0.95)


@respx.mock
def test_submit_strong_match_judge_fails_creates(monkeypatch: pytest.MonkeyPatch) -> None:
    """Strong match + judge raises LLMError → falls back to creating new PBI."""
    monkeypatch.setenv("ADO_PAT", PAT)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-key")

    respx.get(url__regex=r"workitems.*ids=300").mock(
        return_value=Response(200, json=_EXISTING_PBI_RESPONSE)
    )
    respx.post(url__regex=r"workitems/\$Product").mock(
        return_value=Response(200, json={"id": 55099, "fields": {}})
    )

    dup_with_strong = DupResult(strong_matches=[_strong_candidate()])

    with (
        patch("workitem_agent.core.find_duplicates", return_value=dup_with_strong),
        patch("workitem_agent.core.make_embedding_provider", return_value=None),
        patch(
            "workitem_agent.core.judge_novelty",
            side_effect=LLMError("Anthropic API error: timeout"),
        ),
    ):
        result = submit(_make_draft(), config=_make_config(), recorder=_make_recorder())

    assert result.status == "created"
    assert result.pbi_id == 55099
