"""Unit tests for core.draft() handling of incomplete extraction.

Covers the retry-on-incomplete path, the needs_info fallback when the budget is
exhausted, and the fatal path for non-incomplete LLM errors.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest

from tests.conftest import make_config, make_draft
from workitem_agent import core
from workitem_agent.errors import IncompleteExtractionError, LLMError
from workitem_agent.models import (
    AgentConfig,
    Draft,
    FieldError,
    LinterResult,
    ValidationResult,
)
from workitem_agent.telemetry import TelemetryRecorder

PROJECT = "TestProject"


def _make_config(max_attempts: int = 2) -> AgentConfig:
    return make_config(
        org_url="https://dev.azure.com/testorg",
        project=PROJECT,
        prepend="[Prepend]",
        require_subtype_tag=False,
        extractor_model="claude-sonnet-4-6",
        api_key_env_var="ANTHROPIC_API_KEY",
        extraction_max_attempts=max_attempts,
    )


def _make_draft() -> Draft:
    return make_draft(
        title="Recovered title",
        description="<p>A perfectly adequate description of the problem.</p>",
        acceptance_criteria=["The feature works correctly in all the expected cases"],
        area_path=f"{PROJECT}\\MyArea",
        iteration_path=PROJECT,
        tags=[],
    )


def _recorder() -> TelemetryRecorder:
    return TelemetryRecorder("test", None)


@pytest.fixture(autouse=True)
def _api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")


def test_draft_incomplete_then_recovers(tmp_path: object) -> None:
    """Attempt 1 truncates; the retry (with feedback) succeeds → status ready."""
    with (
        patch.object(
            core._ext,
            "extract",
            side_effect=[
                IncompleteExtractionError(
                    missing={"description", "acceptance_criteria", "tags"},
                    present=["title"],
                    truncated=True,
                ),
                (_make_draft(), 10, 20),
            ],
        ) as mock_extract,
        patch.object(core._lint, "lint", return_value=LinterResult(ok=True)),
        patch.object(core._val, "validate", return_value=ValidationResult(ok=True)),
    ):
        resp = core.draft([], config=_make_config(), recorder=_recorder())

    assert resp.status == "ready"
    assert resp.draft is not None
    # Attempt 1 asks for a fresh extraction, attempt 2 carries the feedback.
    assert mock_extract.call_args_list[0].kwargs["feedback"] is None
    # Retry was driven by extraction-completeness feedback, not lint/validator findings.
    feedback_arg = mock_extract.call_args_list[1].kwargs["feedback"]
    assert "acceptance_criteria" in feedback_arg
    assert "cut off" in feedback_arg.lower()


def test_draft_incomplete_all_attempts_returns_needs_info() -> None:
    """Extraction stays incomplete across the whole budget → needs_info, no raise."""
    err = IncompleteExtractionError(
        missing={"description", "acceptance_criteria"}, present=["title"], truncated=True
    )
    with patch.object(core._ext, "extract", side_effect=err):
        resp = core.draft([], config=_make_config(max_attempts=2), recorder=_recorder())

    assert resp.status == "needs_info"
    assert resp.draft is None
    assert len(resp.missing) == 1
    mf = resp.missing[0]
    assert mf.field == "input"
    assert "acceptance_criteria" in mf.prompt
    assert "cut off" in mf.prompt.lower()


def test_validator_warning_does_not_spend_retry_budget() -> None:
    """A validator warning (e.g. missing plain-terms opener) must not trigger re-extraction."""
    warning = FieldError(field="description", message="…no plain-language opener…")
    with (
        patch.object(core._ext, "extract", return_value=(_make_draft(), 10, 20)) as mock_extract,
        patch.object(core._lint, "lint", return_value=LinterResult(ok=True)),
        patch.object(
            core._val, "validate", return_value=ValidationResult(ok=True, warnings=[warning])
        ),
    ):
        resp = core.draft([], config=_make_config(), recorder=_recorder())

    assert resp.status == "ready"
    assert resp.warnings == [warning]
    assert mock_extract.call_count == 1
    assert mock_extract.call_args.kwargs["feedback"] is None


def test_draft_non_incomplete_llm_error_still_raises() -> None:
    """A transport/auth/rate LLMError remains fatal — not routed to needs_info."""
    with (
        patch.object(core._ext, "extract", side_effect=LLMError("rate limit exceeded")),
        pytest.raises(LLMError, match="rate limit"),
    ):
        core.draft([], config=_make_config(), recorder=_recorder())
