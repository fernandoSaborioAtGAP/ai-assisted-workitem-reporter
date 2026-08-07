"""Unit tests for novelty_judge.judge_novelty()."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import anthropic
import pytest

from workitem_agent.engine.novelty_judge import _parse_judgment, judge_novelty
from workitem_agent.errors import LLMError
from workitem_agent.telemetry import TelemetryRecorder


def _make_recorder() -> TelemetryRecorder:
    return TelemetryRecorder(invocation_id="test", path=None)


def _make_existing_pbi(
    title: str = "Login crashes on timeout",
    description: str = "<p>App crashes after 30s idle on login screen.</p>",
    history: str = "",
) -> dict[str, object]:
    return {
        "id": 42,
        "fields": {
            "System.Title": title,
            "System.Description": description,
            "System.History": history,
        },
    }


def _make_new_report(
    title: str = "Login crashes on timeout",
    description: str = "<p>App crashes after 30s idle on login screen.</p>",
) -> dict[str, object]:
    return {"title": title, "description": description}


def _mock_response(json_text: str) -> MagicMock:
    """Build a mock anthropic Messages response returning the given text."""
    block = SimpleNamespace(text=json_text)
    usage = SimpleNamespace(input_tokens=100, output_tokens=20)
    return SimpleNamespace(content=[block], usage=usage)


# ── _parse_judgment ───────────────────────────────────────────────────────────


def test_parse_judgment_adds_new_info_true() -> None:
    result = _parse_judgment('{"adds_new_info": true, "new_info_summary": "New crash site found."}')
    assert result == (True, "New crash site found.")


def test_parse_judgment_adds_new_info_false() -> None:
    result = _parse_judgment('{"adds_new_info": false, "new_info_summary": null}')
    assert result == (False, None)


def test_parse_judgment_strips_fence() -> None:
    raw = '```json\n{"adds_new_info": true, "new_info_summary": "extra"}\n```'
    adds, summary = _parse_judgment(raw)
    assert adds is True
    assert summary == "extra"


def test_parse_judgment_with_preamble() -> None:
    raw = 'Sure! Here is my judgment:\n{"adds_new_info": false, "new_info_summary": null}'
    adds, summary = _parse_judgment(raw)
    assert adds is False
    assert summary is None


def test_parse_judgment_bad_json_raises() -> None:
    with pytest.raises(LLMError, match="non-JSON"):
        _parse_judgment("not json at all")


def test_parse_judgment_missing_key_raises() -> None:
    with pytest.raises(LLMError, match="adds_new_info"):
        _parse_judgment('{"new_info_summary": null}')


# ── judge_novelty ─────────────────────────────────────────────────────────────


@patch("workitem_agent.engine.novelty_judge.anthropic.Anthropic")
def test_judge_novelty_adds_new_info(mock_anthropic: MagicMock) -> None:
    mock_anthropic.return_value.messages.create.return_value = _mock_response(
        '{"adds_new_info": true, "new_info_summary": "Crash also occurs on the dashboard."}'
    )
    adds, summary = judge_novelty(
        _make_existing_pbi(),
        _make_new_report(description="Also crashes on dashboard."),
        llm_model="claude-sonnet-4-6",
        api_key="test-key",
        recorder=_make_recorder(),
    )
    assert adds is True
    assert summary == "Crash also occurs on the dashboard."


@patch("workitem_agent.engine.novelty_judge.anthropic.Anthropic")
def test_judge_novelty_no_new_info(mock_anthropic: MagicMock) -> None:
    mock_anthropic.return_value.messages.create.return_value = _mock_response(
        '{"adds_new_info": false, "new_info_summary": null}'
    )
    adds, summary = judge_novelty(
        _make_existing_pbi(),
        _make_new_report(),
        llm_model="claude-sonnet-4-6",
        api_key="test-key",
        recorder=_make_recorder(),
    )
    assert adds is False
    assert summary is None


@patch("workitem_agent.engine.novelty_judge.anthropic.Anthropic")
def test_judge_novelty_api_error_raises_llm_error(mock_anthropic: MagicMock) -> None:
    mock_anthropic.return_value.messages.create.side_effect = anthropic.APIStatusError(
        message="rate limited",
        response=MagicMock(status_code=429, headers={}),
        body={},
    )
    with pytest.raises(LLMError, match="rate limit"):
        judge_novelty(
            _make_existing_pbi(),
            _make_new_report(),
            llm_model="claude-sonnet-4-6",
            api_key="test-key",
            recorder=_make_recorder(),
        )


@patch("workitem_agent.engine.novelty_judge.anthropic.Anthropic")
def test_judge_novelty_malformed_json_raises_llm_error(mock_anthropic: MagicMock) -> None:
    mock_anthropic.return_value.messages.create.return_value = _mock_response("not json")
    with pytest.raises(LLMError, match="non-JSON"):
        judge_novelty(
            _make_existing_pbi(),
            _make_new_report(),
            llm_model="claude-sonnet-4-6",
            api_key="test-key",
            recorder=_make_recorder(),
        )


@patch("workitem_agent.engine.novelty_judge.anthropic.Anthropic")
def test_judge_novelty_empty_existing_pbi(mock_anthropic: MagicMock) -> None:
    """judge_novelty handles empty/missing fields dict gracefully."""
    mock_anthropic.return_value.messages.create.return_value = _mock_response(
        '{"adds_new_info": false, "new_info_summary": null}'
    )
    adds, summary = judge_novelty(
        {},
        _make_new_report(),
        llm_model="claude-sonnet-4-6",
        api_key="test-key",
        recorder=_make_recorder(),
    )
    assert adds is False
    assert summary is None
