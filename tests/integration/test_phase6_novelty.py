"""Integration tests for Phase 6: novelty judge + append flow wired into submit()."""

from __future__ import annotations

from unittest.mock import patch

import pytest
import respx
from httpx import Response

from pbi_agent.core import submit
from pbi_agent.dup_detector import DupResult
from pbi_agent.errors import LLMError
from pbi_agent.models import (
    AgentConfig,
    AzureDevOpsConfig,
    DefaultsConfig,
    Draft,
    DuplicateDetectionConfig,
    EmbeddingConfig,
    LlmConfig,
    RetryConfig,
    SearchCandidate,
    TelemetryConfig,
    TitleConfig,
)
from pbi_agent.telemetry import TelemetryRecorder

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
        "parent_id": None,
        "related_ids": [],
    }
    defaults.update(overrides)
    return Draft(**defaults)  # type: ignore[arg-type]


def _make_config() -> AgentConfig:
    return AgentConfig(
        azure_devops=AzureDevOpsConfig(org_url=ORG, project=PROJECT, pat_env_var="ADO_PAT"),
        defaults=DefaultsConfig(area_path=f"{PROJECT}\\MyArea", iteration_path=PROJECT),
        title=TitleConfig(prepend="[Tag]", require_subtype_tag=False),
        duplicate_detection=DuplicateDetectionConfig(),
        embedding=EmbeddingConfig(provider="local"),
        llm=LlmConfig(api_key_env_var="ANTHROPIC_API_KEY", novelty_judge_model="claude-sonnet-4-6"),
        retry=RetryConfig(),
        telemetry=TelemetryConfig(enabled=False),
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
        patch("pbi_agent.core.find_duplicates", return_value=dup_with_strong),
        patch("pbi_agent.core.make_embedding_provider", return_value=None),
        patch(
            "pbi_agent.core.judge_novelty",
            return_value=(True, "Crash also happens on the dashboard screen."),
        ),
    ):
        result = submit(_make_draft(), config=_make_config(), recorder=_make_recorder())

    assert result.status == "appended_to_existing"
    assert result.pbi_id == STRONG_ID
    assert result.similarity == pytest.approx(0.95)
    assert result.comment_added == "Crash also happens on the dashboard screen."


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
        patch("pbi_agent.core.find_duplicates", return_value=dup_with_strong),
        patch("pbi_agent.core.make_embedding_provider", return_value=None),
        patch("pbi_agent.core.judge_novelty", return_value=(False, None)),
    ):
        result = submit(_make_draft(), config=_make_config(), recorder=_make_recorder())

    assert result.status == "no_action_existing_covers_it"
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
        patch("pbi_agent.core.find_duplicates", return_value=dup_with_strong),
        patch("pbi_agent.core.make_embedding_provider", return_value=None),
        patch(
            "pbi_agent.core.judge_novelty",
            side_effect=LLMError("Anthropic API error: timeout"),
        ),
    ):
        result = submit(_make_draft(), config=_make_config(), recorder=_make_recorder())

    assert result.status == "created"
    assert result.pbi_id == 55099
