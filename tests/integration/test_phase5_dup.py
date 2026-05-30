"""Integration tests for Phase 5: duplicate detection wired into submit()."""

from __future__ import annotations

import logging
from unittest.mock import patch

import pytest
import respx
from httpx import Response

from pbi_agent.core import submit
from pbi_agent.dup_detector import DupResult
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
        llm=LlmConfig(api_key_env_var="ANTHROPIC_API_KEY"),
        retry=RetryConfig(),
        telemetry=TelemetryConfig(enabled=False),
    )


def _make_recorder() -> TelemetryRecorder:
    return TelemetryRecorder(invocation_id="test-inv-id", path=None)


# ── submit() with dup detection ───────────────────────────────────────────────


@respx.mock
def test_submit_no_duplicates_creates_pbi(monkeypatch: pytest.MonkeyPatch) -> None:
    """submit() creates PBI when no duplicates are found."""
    monkeypatch.setenv("ADO_PAT", PAT)

    respx.post(url__regex=r"workitems/\$Product").mock(
        return_value=Response(200, json={"id": 55001, "fields": {}})
    )

    empty_dup = DupResult()
    with (
        patch("pbi_agent.core.find_duplicates", return_value=empty_dup),
        patch("pbi_agent.core.make_embedding_provider", return_value=None),
    ):
        result = submit(_make_draft(), config=_make_config(), recorder=_make_recorder())

    assert result.status == "created"
    assert result.pbi_id == 55001
    assert result.weak_matches == []


@respx.mock
def test_submit_with_weak_matches_creates_and_reports(monkeypatch: pytest.MonkeyPatch) -> None:
    """submit() creates PBI and includes weak_matches in response."""
    monkeypatch.setenv("ADO_PAT", PAT)

    respx.post(url__regex=r"workitems/\$Product").mock(
        return_value=Response(200, json={"id": 55002, "fields": {}})
    )

    weak = SearchCandidate(
        id=100,
        title="Login screen freezes on timeout",
        similarity=0.72,
        url=f"{ORG}/{PROJECT}/_workitems/edit/100",
    )
    dup_with_weak = DupResult(weak_matches=[weak])

    with (
        patch("pbi_agent.core.find_duplicates", return_value=dup_with_weak),
        patch("pbi_agent.core.make_embedding_provider", return_value=None),
    ):
        result = submit(_make_draft(), config=_make_config(), recorder=_make_recorder())

    assert result.status == "created"
    assert result.pbi_id == 55002
    assert len(result.weak_matches) == 1
    assert result.weak_matches[0].id == 100
    assert result.weak_matches[0].similarity == pytest.approx(0.72)


@respx.mock
def test_submit_with_strong_match_judge_fails_creates(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Strong match where novelty judge fails: warning logged, new PBI created (DESIGN §12)."""
    monkeypatch.setenv("ADO_PAT", PAT)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-key")

    respx.get(url__regex=r"workitems.*ids=200").mock(
        return_value=Response(
            200,
            json={
                "value": [
                    {
                        "id": 200,
                        "fields": {
                            "System.Title": "Login crashes after timeout",
                            "System.Description": "<p>Existing.</p>",
                            "System.History": "",
                        },
                    }
                ]
            },
        )
    )
    respx.post(url__regex=r"workitems/\$Product").mock(
        return_value=Response(200, json={"id": 55003, "fields": {}})
    )

    strong = SearchCandidate(
        id=200,
        title="Login crashes after timeout",
        similarity=0.95,
        url=f"{ORG}/{PROJECT}/_workitems/edit/200",
    )
    dup_with_strong = DupResult(strong_matches=[strong])

    from pbi_agent.errors import LLMError

    with (
        caplog.at_level(logging.WARNING, logger="pbi_agent.core"),
        patch("pbi_agent.core.find_duplicates", return_value=dup_with_strong),
        patch("pbi_agent.core.make_embedding_provider", return_value=None),
        patch(
            "pbi_agent.core.judge_novelty",
            side_effect=LLMError("Anthropic API error: simulated failure"),
        ),
    ):
        result = submit(_make_draft(), config=_make_config(), recorder=_make_recorder())

    assert result.status == "created"
    assert result.pbi_id == 55003
    assert any("novelty judge failed" in msg.lower() for msg in caplog.messages)


@respx.mock
def test_submit_weak_and_strong_creates_with_weak_in_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Both weak and strong present, judge fails: creates PBI with weak matches reported."""
    monkeypatch.setenv("ADO_PAT", PAT)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake-key")

    respx.get(url__regex=r"workitems.*ids=201").mock(
        return_value=Response(
            200,
            json={
                "value": [
                    {
                        "id": 201,
                        "fields": {
                            "System.Title": "Login crashes after timeout",
                            "System.Description": "<p>Existing.</p>",
                            "System.History": "",
                        },
                    }
                ]
            },
        )
    )
    respx.post(url__regex=r"workitems/\$Product").mock(
        return_value=Response(200, json={"id": 55004, "fields": {}})
    )

    weak = SearchCandidate(
        id=101,
        title="Related login issue",
        similarity=0.70,
        url=f"{ORG}/{PROJECT}/_workitems/edit/101",
    )
    strong = SearchCandidate(
        id=201,
        title="Login crashes after timeout",
        similarity=0.92,
        url=f"{ORG}/{PROJECT}/_workitems/edit/201",
    )
    dup = DupResult(weak_matches=[weak], strong_matches=[strong])

    from pbi_agent.errors import LLMError

    with (
        patch("pbi_agent.core.find_duplicates", return_value=dup),
        patch("pbi_agent.core.make_embedding_provider", return_value=None),
        patch(
            "pbi_agent.core.judge_novelty",
            side_effect=LLMError("simulated failure"),
        ),
    ):
        result = submit(_make_draft(), config=_make_config(), recorder=_make_recorder())

    assert result.status == "created"
    assert len(result.weak_matches) == 1
    assert result.weak_matches[0].id == 101
