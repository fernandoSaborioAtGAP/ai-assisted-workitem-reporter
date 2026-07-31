"""Unit tests for full Phase 3 validator field rules."""

from __future__ import annotations

import uuid
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from pbi_agent.errors import LLMError
from pbi_agent.models import (
    AgentConfig,
    AzureDevOpsConfig,
    DefaultsConfig,
    DescriptionQualityResult,
    Draft,
    LlmConfig,
    RetryConfig,
    TelemetryConfig,
    TitleConfig,
)
from pbi_agent.telemetry import TelemetryRecorder
from pbi_agent.validator import _has_plain_terms_opening, validate

_DESC_NO_OPENER = (
    "<p>The login page crashes when the user submits an empty password field. "
    "Expected: a validation error message is shown. "
    "Actual: an HTTP 500 error page is displayed to the user.</p>"
)

# Conforming description: opens with the plain-terms section required by DESIGN §7.2.
_LONG_DESC = "<h3>In plain terms</h3>" + _DESC_NO_OPENER


def _make_config(
    *,
    require_subtype_tag: bool = True,
    prepend: str = "[Elekta-Mosaiq] [Test PBI] [Ignore]",
) -> AgentConfig:
    return AgentConfig(
        azure_devops=AzureDevOpsConfig(
            org_url="https://dev.azure.com/test",
            project="TestProject",
            pat_env_var="ADO_PAT",
        ),
        defaults=DefaultsConfig(
            area_path=r"TestProject\MyArea",
            iteration_path="TestProject",
        ),
        title=TitleConfig(prepend=prepend, require_subtype_tag=require_subtype_tag),
        llm=LlmConfig(description_quality_model="claude-sonnet-4-6"),
        retry=RetryConfig(extraction_max_attempts=2),
        telemetry=TelemetryConfig(enabled=False),
    )


def _make_draft(**overrides: object) -> Draft:
    base: dict[str, object] = {
        "title": (
            "[Elekta-Mosaiq] [Test PBI] [Ignore] [Zero Stubs] Login page crashes on empty password"
        ),
        "description": _LONG_DESC,
        "acceptance_criteria": [
            "The user sees a validation error when submitting an empty password field",
            "The server returns HTTP 400 for a missing password in the request body",
        ],
        "area_path": r"TestProject\MyArea",
        "iteration_path": "TestProject",
        "tags": [],
    }
    base.update(overrides)
    return Draft(**base)  # type: ignore[arg-type]


def _make_recorder(tmp_path: Path) -> TelemetryRecorder:
    return TelemetryRecorder(str(uuid.uuid4()), tmp_path / "tel.jsonl")


def _ok_quality() -> DescriptionQualityResult:
    return DescriptionQualityResult(
        covers_what=True,
        covers_where=True,
        covers_expected_vs_actual=True,
        missing_aspects=[],
        suggested_prompt="",
    )


def _missing_quality(
    missing: list[str], prompt: str = "What happened?"
) -> DescriptionQualityResult:
    return DescriptionQualityResult(
        covers_what=True,
        covers_where=True,
        covers_expected_vs_actual=False,
        missing_aspects=missing,
        suggested_prompt=prompt,
    )


# ── Clean draft passes ────────────────────────────────────────────────────────


@patch("pbi_agent.validator._check_description_quality")
def test_validate_clean_draft_passes(mock_dq: MagicMock, tmp_path: Path) -> None:
    mock_dq.return_value = _ok_quality()
    result = validate(
        _make_draft(),
        config=_make_config(),
        api_key="test-key",
        recorder=_make_recorder(tmp_path),
    )
    assert result.ok
    assert result.errors == []


# ── title rules ───────────────────────────────────────────────────────────────


@patch("pbi_agent.validator._check_description_quality")
def test_validate_title_too_short(mock_dq: MagicMock, tmp_path: Path) -> None:
    mock_dq.return_value = _ok_quality()
    result = validate(
        _make_draft(title="Too short"),
        config=_make_config(),
        api_key="test-key",
        recorder=_make_recorder(tmp_path),
    )
    assert not result.ok
    assert any(e.field == "title" for e in result.errors)


@patch("pbi_agent.validator._check_description_quality")
def test_validate_title_too_long(mock_dq: MagicMock, tmp_path: Path) -> None:
    mock_dq.return_value = _ok_quality()
    result = validate(
        _make_draft(title="A" * 256),
        config=_make_config(),
        api_key="test-key",
        recorder=_make_recorder(tmp_path),
    )
    assert not result.ok
    assert any(e.field == "title" for e in result.errors)


@patch("pbi_agent.validator._check_description_quality")
def test_validate_title_missing_subtype_tag(mock_dq: MagicMock, tmp_path: Path) -> None:
    """Title with prepend but no [SubType] tag after it fails when require_subtype_tag=True."""
    mock_dq.return_value = _ok_quality()
    result = validate(
        _make_draft(
            title="[Elekta-Mosaiq] [Test PBI] [Ignore] Login page crashes without any subtype tag"
        ),
        config=_make_config(require_subtype_tag=True),
        api_key="test-key",
        recorder=_make_recorder(tmp_path),
    )
    assert not result.ok
    assert any(e.field == "title" for e in result.errors)


@patch("pbi_agent.validator._check_description_quality")
def test_validate_title_subtype_tag_satisfied(mock_dq: MagicMock, tmp_path: Path) -> None:
    mock_dq.return_value = _ok_quality()
    result = validate(
        _make_draft(
            title=(
                "[Elekta-Mosaiq] [Test PBI] [Ignore] [Zero Stubs] "
                "Login page crashes on empty password"
            )
        ),
        config=_make_config(require_subtype_tag=True),
        api_key="test-key",
        recorder=_make_recorder(tmp_path),
    )
    assert result.ok, f"Unexpected errors: {result.errors}"


@patch("pbi_agent.validator._check_description_quality")
def test_validate_title_no_subtype_required_passes(mock_dq: MagicMock, tmp_path: Path) -> None:
    mock_dq.return_value = _ok_quality()
    result = validate(
        _make_draft(title="[Elekta-Mosaiq] Login page crashes on empty password submission"),
        config=_make_config(require_subtype_tag=False),
        api_key="test-key",
        recorder=_make_recorder(tmp_path),
    )
    assert result.ok, f"Unexpected errors: {result.errors}"


# ── description rules ─────────────────────────────────────────────────────────


@patch("pbi_agent.validator._check_description_quality")
def test_validate_description_too_short(mock_dq: MagicMock, tmp_path: Path) -> None:
    mock_dq.return_value = _ok_quality()
    result = validate(
        _make_draft(description="<p>Short.</p>"),
        config=_make_config(),
        api_key="test-key",
        recorder=_make_recorder(tmp_path),
    )
    assert not result.ok
    assert any(e.field == "description" for e in result.errors)
    # description quality should NOT be called when length check already fails
    mock_dq.assert_not_called()


@patch("pbi_agent.validator._check_description_quality")
def test_validate_description_quality_missing_aspects_is_error(
    mock_dq: MagicMock, tmp_path: Path
) -> None:
    mock_dq.return_value = _missing_quality(
        ["expected vs actual behavior"], "What should happen instead?"
    )
    result = validate(
        _make_draft(),
        config=_make_config(),
        api_key="test-key",
        recorder=_make_recorder(tmp_path),
    )
    assert not result.ok
    desc_errors = [e for e in result.errors if e.field == "description"]
    assert desc_errors
    assert desc_errors[0].suggestion == "What should happen instead?"


@patch("pbi_agent.validator._check_description_quality")
def test_validate_description_quality_llm_error_degrades_gracefully(
    mock_dq: MagicMock, tmp_path: Path
) -> None:
    """LLM failure during quality check should produce a warning, not an error."""
    mock_dq.side_effect = LLMError("connection timeout")
    result = validate(
        _make_draft(),
        config=_make_config(),
        api_key="test-key",
        recorder=_make_recorder(tmp_path),
    )
    # ok=True because description quality LLM error is non-blocking
    assert result.ok
    assert any(w.field == "description" for w in result.warnings)
    assert not result.errors


# ── plain-terms opener (DESIGN §7.2) ──────────────────────────────────────────


@patch("pbi_agent.validator._check_description_quality")
def test_plain_terms_missing_is_warning_not_error(mock_dq: MagicMock, tmp_path: Path) -> None:
    """A missing plain-terms opener must never block submission or spend a retry."""
    mock_dq.return_value = _ok_quality()
    result = validate(
        _make_draft(description=_DESC_NO_OPENER),
        config=_make_config(),
        api_key="test-key",
        recorder=_make_recorder(tmp_path),
    )
    assert result.ok
    assert not result.errors
    assert any(w.field == "description" and "plain" in w.message.lower() for w in result.warnings)


@patch("pbi_agent.validator._check_description_quality")
def test_plain_terms_present_produces_no_warning(mock_dq: MagicMock, tmp_path: Path) -> None:
    mock_dq.return_value = _ok_quality()
    result = validate(
        _make_draft(),
        config=_make_config(),
        api_key="test-key",
        recorder=_make_recorder(tmp_path),
    )
    assert result.ok
    assert not [w for w in result.warnings if w.field == "description"]


@pytest.mark.parametrize(
    "description",
    [
        "<h3>In plain terms</h3><p>The date box shows the wrong day.</p>",
        "<h2>In plain terms</h2><p>The date box shows the wrong day.</p>",
        "<h3>0. In plain terms</h3><p>The date box shows the wrong day.</p>",
        "<p><strong>In Plain Terms:</strong></p><p>The date box shows the wrong day.</p>",
        "\n\n  <H3>IN PLAIN TERMS</H3><p>The date box shows the wrong day.</p>",
        '<h3 id="plain">In plain terms</h3><p>The date box shows the wrong day.</p>',
        "<p><em>In plain language</em></p><p>The date box shows the wrong day.</p>",
    ],
)
def test_plain_terms_heading_variants_accepted(description: str) -> None:
    assert _has_plain_terms_opening(description)


def test_plain_terms_late_mention_still_warns() -> None:
    """The 400-char window is intentional: a mention far down is not an opener."""
    description = "<p>" + ("Filler sentence about the crash. " * 30) + "in plain terms</p>"
    assert len(description) > 400
    assert not _has_plain_terms_opening(description)


# ── acceptance_criteria rules ─────────────────────────────────────────────────


@patch("pbi_agent.validator._check_description_quality")
def test_validate_empty_acceptance_criteria(mock_dq: MagicMock, tmp_path: Path) -> None:
    mock_dq.return_value = _ok_quality()
    result = validate(
        _make_draft(acceptance_criteria=[]),
        config=_make_config(),
        api_key="test-key",
        recorder=_make_recorder(tmp_path),
    )
    assert not result.ok
    assert any(e.field == "acceptance_criteria" for e in result.errors)


@patch("pbi_agent.validator._check_description_quality")
def test_validate_criterion_too_few_words(mock_dq: MagicMock, tmp_path: Path) -> None:
    mock_dq.return_value = _ok_quality()
    result = validate(
        _make_draft(acceptance_criteria=["Works correctly"]),
        config=_make_config(),
        api_key="test-key",
        recorder=_make_recorder(tmp_path),
    )
    assert not result.ok
    assert any(e.field == "acceptance_criteria" for e in result.errors)


@patch("pbi_agent.validator._check_description_quality")
def test_validate_criterion_exactly_five_words_passes(mock_dq: MagicMock, tmp_path: Path) -> None:
    mock_dq.return_value = _ok_quality()
    result = validate(
        _make_draft(acceptance_criteria=["Login works with valid password"]),
        config=_make_config(),
        api_key="test-key",
        recorder=_make_recorder(tmp_path),
    )
    assert result.ok, f"Unexpected errors: {result.errors}"


# ── tags rules ────────────────────────────────────────────────────────────────


@patch("pbi_agent.validator._check_description_quality")
def test_validate_tag_too_long_is_warning(mock_dq: MagicMock, tmp_path: Path) -> None:
    mock_dq.return_value = _ok_quality()
    result = validate(
        _make_draft(tags=["a" * 41]),
        config=_make_config(),
        api_key="test-key",
        recorder=_make_recorder(tmp_path),
    )
    # Tags are warnings, not errors
    assert result.ok
    assert any(w.field == "tags" for w in result.warnings)


@patch("pbi_agent.validator._check_description_quality")
def test_validate_tag_invalid_chars_is_warning(mock_dq: MagicMock, tmp_path: Path) -> None:
    mock_dq.return_value = _ok_quality()
    result = validate(
        _make_draft(tags=["login@system"]),
        config=_make_config(),
        api_key="test-key",
        recorder=_make_recorder(tmp_path),
    )
    assert result.ok
    assert any(w.field == "tags" for w in result.warnings)


@patch("pbi_agent.validator._check_description_quality")
def test_validate_valid_tags_pass(mock_dq: MagicMock, tmp_path: Path) -> None:
    mock_dq.return_value = _ok_quality()
    result = validate(
        _make_draft(tags=["login", "Zero Stubs", "performance"]),
        config=_make_config(),
        api_key="test-key",
        recorder=_make_recorder(tmp_path),
    )
    assert result.ok
    assert not result.warnings


# ── telemetry written ─────────────────────────────────────────────────────────


@patch("pbi_agent.validator._check_description_quality")
def test_validate_writes_validate_telemetry(mock_dq: MagicMock, tmp_path: Path) -> None:
    import json

    mock_dq.return_value = _ok_quality()
    tel_path = tmp_path / "tel.jsonl"
    recorder = TelemetryRecorder(str(uuid.uuid4()), tel_path)

    validate(
        _make_draft(),
        config=_make_config(),
        api_key="test-key",
        attempt=2,
        recorder=recorder,
    )

    lines = tel_path.read_text().strip().splitlines()
    stages = [json.loads(line)["stage"] for line in lines]
    assert "validate" in stages

    validate_rec = next(
        json.loads(line) for line in lines if json.loads(line)["stage"] == "validate"
    )
    assert validate_rec["attempt"] == 2
    assert validate_rec["outcome"] == "ok"
