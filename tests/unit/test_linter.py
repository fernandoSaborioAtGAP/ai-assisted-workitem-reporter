"""Unit tests for the deterministic output linter (Phase 3)."""

from __future__ import annotations

from tests.conftest import make_draft
from workitem_agent.engine.linter import lint as _lint_impl
from workitem_agent.models import Draft, LinterResult
from workitem_agent.witypes import load_spec

PBI_SPEC = load_spec("product_backlog_item")


def lint(draft: Draft) -> LinterResult:
    """Every test here lints a PBI, so bind the spec once rather than at 30 call sites."""
    return _lint_impl(draft, PBI_SPEC)


def _make_draft(**overrides: object) -> Draft:
    defaults: dict[str, object] = {
        "title": "[Elekta-Mosaiq] [Zero Stubs] Login page crashes on empty password",
        "description": (
            "<p>The login page crashes when submitting an empty password field. "
            "Expected: validation error. Actual: 500 error.</p>"
        ),
        "acceptance_criteria": [
            "The user sees a validation error when submitting an empty password",
            "The server returns a 400 response for missing password field",
        ],
        "area_path": r"TestProject\MyArea",
        "iteration_path": "TestProject",
        "tags": ["login", "auth"],
    }
    return make_draft(**{**defaults, **overrides})


# ── Clean draft passes ────────────────────────────────────────────────────────


def test_lint_clean_draft_passes() -> None:
    result = lint(_make_draft())
    assert result.ok
    assert result.findings == []


# ── empty_required_field ──────────────────────────────────────────────────────


def test_lint_empty_title() -> None:
    result = lint(_make_draft(title=""))
    assert not result.ok
    assert any(f.rule == "empty_required_field" and f.field == "title" for f in result.findings)


def test_lint_whitespace_only_description() -> None:
    result = lint(_make_draft(description="   \n  "))
    assert not result.ok
    assert any(
        f.rule == "empty_required_field" and f.field == "description" for f in result.findings
    )


def test_lint_empty_criteria_list() -> None:
    result = lint(_make_draft(acceptance_criteria=[]))
    assert not result.ok
    assert any(
        f.rule == "empty_required_field" and f.field == "acceptance_criteria"
        for f in result.findings
    )


def test_lint_whitespace_criterion_item() -> None:
    result = lint(_make_draft(acceptance_criteria=["   "]))
    assert not result.ok
    assert any(
        f.rule == "empty_required_field" and f.field == "acceptance_criteria"
        for f in result.findings
    )


# ── literal_placeholder ───────────────────────────────────────────────────────


def test_lint_literal_prepend_placeholder_in_title() -> None:
    result = lint(_make_draft(title="[Prepend] Some title text here for testing purposes"))
    assert not result.ok
    assert any(f.rule == "literal_placeholder" and f.field == "title" for f in result.findings)


def test_lint_subtype_placeholder_in_description() -> None:
    result = lint(_make_draft(description="[SubType] value should be replaced here in description"))
    assert not result.ok
    assert any(
        f.rule == "literal_placeholder" and f.field == "description" for f in result.findings
    )


def test_lint_real_bracket_tags_do_not_trigger() -> None:
    """[Elekta-Mosaiq] and [Zero Stubs] must NOT trigger literal_placeholder."""
    result = lint(
        _make_draft(title="[Elekta-Mosaiq] [Zero Stubs] Some real title for testing purposes")
    )
    assert result.ok, f"Unexpected findings: {result.findings}"


# ── model_apology ─────────────────────────────────────────────────────────────


def test_lint_model_apology_cannot_complete() -> None:
    result = lint(_make_draft(description="I cannot complete this request as stated above here."))
    assert not result.ok
    assert any(f.rule == "model_apology" for f in result.findings)


def test_lint_model_apology_as_an_ai() -> None:
    result = lint(
        _make_draft(description="As an AI I am unable to determine the expected behavior here.")
    )
    assert not result.ok
    assert any(f.rule == "model_apology" for f in result.findings)


def test_lint_model_apology_in_criterion() -> None:
    result = lint(
        _make_draft(
            acceptance_criteria=[
                "I'm sorry but I cannot provide acceptance criteria for this issue"
            ]
        )
    )
    assert not result.ok
    assert any(
        f.rule == "model_apology" and f.field == "acceptance_criteria" for f in result.findings
    )


# ── bare_todo ─────────────────────────────────────────────────────────────────


def test_lint_bare_todo_in_criterion() -> None:
    result = lint(_make_draft(acceptance_criteria=["TODO: define acceptance criteria here"]))
    assert not result.ok
    assert any(f.rule == "bare_todo" for f in result.findings)


def test_lint_fixme_in_description() -> None:
    result = lint(_make_draft(description="FIXME: this description needs to be completed later."))
    assert not result.ok
    assert any(f.rule == "bare_todo" and f.field == "description" for f in result.findings)


def test_lint_xxx_in_title() -> None:
    result = lint(_make_draft(title="XXX placeholder title needs to be replaced with real content"))
    assert not result.ok
    assert any(f.rule == "bare_todo" and f.field == "title" for f in result.findings)


# ── prompt_leakage ────────────────────────────────────────────────────────────


def test_lint_prompt_leakage_json_schema() -> None:
    result = lint(_make_draft(description="JSON schema: here is what you should output for me."))
    assert not result.ok
    assert any(f.rule == "prompt_leakage" for f in result.findings)


def test_lint_prompt_leakage_xml_close_tag() -> None:
    result = lint(_make_draft(description="</prompt> end of the prompt marker appears here."))
    assert not result.ok
    assert any(f.rule == "prompt_leakage" for f in result.findings)


def test_lint_prompt_leakage_here_is_the_json() -> None:
    result = lint(_make_draft(description="Here is the JSON: some output follows below now."))
    assert not result.ok
    assert any(f.rule == "prompt_leakage" for f in result.findings)


def test_lint_prompt_leakage_code_fence_entire_field() -> None:
    result = lint(_make_draft(description="```json\n{}\n```"))
    assert not result.ok
    assert any(f.rule == "prompt_leakage" for f in result.findings)


# ── duplicated_item ──────────────────────────────────────────────────────


def test_lint_duplicate_criteria() -> None:
    criterion = "The user can log in with valid credentials successfully"
    result = lint(_make_draft(acceptance_criteria=[criterion, criterion]))
    assert not result.ok
    assert any(f.rule == "duplicated_item" for f in result.findings)


def test_lint_duplicate_criteria_after_strip() -> None:
    criterion = "The user can log in with valid credentials successfully"
    result = lint(_make_draft(acceptance_criteria=[criterion, criterion + "  "]))
    assert not result.ok
    assert any(f.rule == "duplicated_item" for f in result.findings)


def test_lint_distinct_criteria_do_not_trigger() -> None:
    result = lint(
        _make_draft(
            acceptance_criteria=[
                "The user sees a validation error on empty password submission",
                "The server returns HTTP 400 for missing password in request body",
            ]
        )
    )
    assert result.ok


# ── replacement_glyph / control_character ────────────────────────────────────


def test_lint_replacement_glyph_in_description() -> None:
    result = lint(_make_draft(description="Some text with a replacement glyph � here now."))
    assert not result.ok
    assert any(f.rule == "replacement_glyph" for f in result.findings)


def test_lint_null_byte_in_title() -> None:
    result = lint(_make_draft(title="Title with null\x00byte in it for testing purposes here"))
    assert not result.ok
    assert any(f.rule == "control_character" and f.field == "title" for f in result.findings)


# ── multiple findings ─────────────────────────────────────────────────────────


def test_lint_multiple_findings_returned() -> None:
    """A draft with both an apology and a placeholder returns multiple findings."""
    result = lint(
        _make_draft(
            title="[Prepend] This title has a placeholder token in it for testing",
            description="I cannot complete this request as written in the input above.",
        )
    )
    assert not result.ok
    assert len(result.findings) >= 2


# ── snippet truncation ────────────────────────────────────────────────────────


def test_lint_snippet_max_length() -> None:
    """All snippets must be at most 120 characters."""
    long_text = "A" * 200 + " TODO " + "B" * 200
    result = lint(_make_draft(description=long_text))
    assert not result.ok
    for finding in result.findings:
        assert len(finding.snippet) <= 120
