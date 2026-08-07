"""Unit tests for the rule primitives.

One table per primitive. These messages are contractual: they are what the
hand-written validator emits today, and the parity gate compares them directly.
"""

from __future__ import annotations

import pytest

from workitem_agent.engine.rules import (
    RULE_FNS,
    RuleContext,
    bracket_subtype_after_prepend,
    has_plain_terms_opening,
    length_between,
    llm_description_quality,
    min_chars,
    min_words_each,
    non_empty_list,
    non_empty_string,
    plain_terms_opener,
    tag_charset,
)
from workitem_agent.models import DescriptionQualityResult
from workitem_agent.witypes import load_spec
from workitem_agent.witypes.spec import FieldSpec, WorkItemTypeSpec

PBI = load_spec("product_backlog_item")


def ctx(**kw: object) -> RuleContext:
    return RuleContext(spec=kw.pop("spec", PBI), **kw)  # type: ignore[arg-type]


def field(name: str) -> FieldSpec:
    spec_field = PBI.field(name)
    assert spec_field is not None
    return spec_field


def rule_for(field_name: str, rule_name: str) -> object:
    return next(r for r in field(field_name).rules if r.rule == rule_name)


# ── length_between ────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("title", "expect_error"),
    [
        ("a" * 9, True),
        ("a" * 10, False),
        ("a" * 255, False),
        ("a" * 256, True),
        ("", True),
        ("   " + "a" * 10 + "   ", False),  # length is measured after stripping
    ],
)
def test_length_between(title: str, expect_error: bool) -> None:
    out = length_between(title, field("title"), rule_for("title", "length_between"), ctx())
    assert bool(out) is expect_error


def test_length_between_message_and_suggestion_are_todays_text() -> None:
    out = length_between("short", field("title"), rule_for("title", "length_between"), ctx())
    assert out == [
        (
            "Title must be 10-255 characters (got 5)",
            "Short title needed. If you want a sub-type tag like [Zero Stubs], include it.",
        )
    ]


# ── bracket_subtype_after_prepend ─────────────────────────────────────────────


@pytest.mark.parametrize(
    ("title", "prepend", "expect_error"),
    [
        ("[Zero Stubs] Something is broken", "", False),
        ("[Elekta-Mosaiq] [Zero Stubs] Broken", "[Elekta-Mosaiq]", False),
        ("[Elekta-Mosaiq] Broken with no subtype", "[Elekta-Mosaiq]", True),
        ("No brackets at all here", "", True),
        ("[Zero Stubs]", "", True),  # tag present but nothing after it
        ("[Zero Stubs]   ", "", True),
    ],
)
def test_bracket_subtype(title: str, prepend: str, expect_error: bool) -> None:
    out = bracket_subtype_after_prepend(
        title,
        field("title"),
        rule_for("title", "bracket_subtype_after_prepend"),
        ctx(title_prepend=prepend),
    )
    assert bool(out) is expect_error


def test_bracket_subtype_is_a_noop_when_not_required() -> None:
    out = bracket_subtype_after_prepend(
        "No brackets here at all",
        field("title"),
        rule_for("title", "bracket_subtype_after_prepend"),
        ctx(require_subtype_tag=False),
    )
    assert out == []


def test_bracket_subtype_message_is_todays_text() -> None:
    out = bracket_subtype_after_prepend(
        "No brackets here at all",
        field("title"),
        rule_for("title", "bracket_subtype_after_prepend"),
        ctx(),
    )
    assert out[0][0] == (
        "Title must contain a subtype tag after the prepend, e.g. [Zero Stubs] description of issue"
    )


# ── min_chars ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("length", "expect_error"), [(49, True), (50, False), (200, False)])
def test_min_chars(length: int, expect_error: bool) -> None:
    out = min_chars("x" * length, field("description"), rule_for("description", "min_chars"), ctx())
    assert bool(out) is expect_error


def test_min_chars_message_is_todays_text() -> None:
    out = min_chars("short", field("description"), rule_for("description", "min_chars"), ctx())
    assert out == [
        (
            "Description must be at least 50 characters (got 5)",
            "Provide a more complete description of the issue.",
        )
    ]


# ── plain_terms_opener ────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "description",
    [
        "<h3>In plain terms</h3><p>The date box shows the wrong day.</p>",
        "<H3>IN PLAIN TERMS</H3><p>x</p>",
        "<p><strong>In plain terms:</strong></p><p>x</p>",
        "<h2>0. In plain English</h2><p>x</p>",
        "<p><em>In plain language</em></p><p>x</p>",
    ],
)
def test_plain_terms_accepts_heading_variants(description: str) -> None:
    assert has_plain_terms_opening(description)
    assert (
        plain_terms_opener(
            description, field("description"), rule_for("description", "plain_terms_opener"), ctx()
        )
        == []
    )


def test_plain_terms_missing_produces_todays_warning_text() -> None:
    out = plain_terms_opener(
        "<p>No opener at all.</p>",
        field("description"),
        rule_for("description", "plain_terms_opener"),
        ctx(),
    )
    assert out[0][0] == (
        "Description does not open with a plain-language 'In plain terms' section "
        "(not blocking; submitted as-is)."
    )
    assert out[0][1] is not None
    assert "<h3>In plain terms</h3>" in out[0][1]


def test_plain_terms_is_a_warning_not_an_error() -> None:
    assert rule_for("description", "plain_terms_opener").severity == "warning"  # type: ignore[attr-defined]


def test_plain_terms_ignores_a_mention_far_down_the_description() -> None:
    buried = "<p>" + ("filler " * 100) + "in plain terms</p>"
    assert not has_plain_terms_opening(buried)


# ── llm_description_quality ───────────────────────────────────────────────────


def test_quality_rule_is_skipped_when_no_judge_is_injected() -> None:
    """Keeps the rule layer network-free: no judge, no call, no finding."""
    out = llm_description_quality(
        "anything",
        field("description"),
        rule_for("description", "llm_description_quality"),
        ctx(),
    )
    assert out == []


def test_quality_rule_reports_missing_aspects_with_the_judges_suggestion() -> None:
    def judge(_: str) -> DescriptionQualityResult:
        return DescriptionQualityResult(
            covers_what=False,
            covers_where=False,
            covers_expected_vs_actual=False,
            missing_aspects=["where it occurs", "expected vs actual"],
            suggested_prompt="Which screen shows this?",
        )

    out = llm_description_quality(
        "some description",
        field("description"),
        rule_for("description", "llm_description_quality"),
        ctx(quality_judge=judge),
    )
    assert out == [
        ("Description is missing: where it occurs, expected vs actual", "Which screen shows this?")
    ]


def test_quality_rule_passes_when_nothing_is_missing() -> None:
    def judge(_: str) -> DescriptionQualityResult:
        return DescriptionQualityResult(
            covers_what=True, covers_where=True, covers_expected_vs_actual=True
        )

    out = llm_description_quality(
        "d",
        field("description"),
        rule_for("description", "llm_description_quality"),
        ctx(quality_judge=judge),
    )
    assert out == []


# ── non_empty_list ────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("value", "expect_error"),
    [([], True), ([""], True), (["   "], True), (["one real item"], False)],
)
def test_non_empty_list(value: list[str], expect_error: bool) -> None:
    out = non_empty_list(
        value,
        field("acceptance_criteria"),
        rule_for("acceptance_criteria", "non_empty_list"),
        ctx(),
    )
    assert bool(out) is expect_error


def test_non_empty_list_message_and_suggestion_are_todays_text() -> None:
    out = non_empty_list(
        [],
        field("acceptance_criteria"),
        rule_for("acceptance_criteria", "non_empty_list"),
        ctx(),
    )
    assert out == [
        (
            "At least one acceptance criterion is required.",
            "What needs to be true for this PBI to be considered done? List one or more criteria.",
        )
    ]


# ── min_words_each ────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("items", "n_errors"),
    [
        (["one two three four five"], 0),
        (["one two three four"], 1),
        (["ok this one is fine", "too short"], 1),
        (["a b", "c d"], 2),
    ],
)
def test_min_words_each(items: list[str], n_errors: int) -> None:
    out = min_words_each(
        items,
        field("acceptance_criteria"),
        rule_for("acceptance_criteria", "min_words_each"),
        ctx(),
    )
    assert len(out) == n_errors


def test_min_words_each_reports_the_one_based_index_like_today() -> None:
    out = min_words_each(
        ["a fully adequate criterion here", "nope"],
        field("acceptance_criteria"),
        rule_for("acceptance_criteria", "min_words_each"),
        ctx(),
    )
    assert out == [
        (
            "Criterion 2 has fewer than 5 words: 'nope'",
            "Each criterion must describe a testable condition in at least 5 words.",
        )
    ]


# ── non_empty_string ──────────────────────────────────────────────────────────


@pytest.mark.parametrize(("value", "expect_error"), [("", True), ("   ", True), ("Proj", False)])
def test_non_empty_string(value: str, expect_error: bool) -> None:
    out = non_empty_string(
        value, field("area_path"), rule_for("area_path", "non_empty_string"), ctx()
    )
    assert bool(out) is expect_error


def test_non_empty_string_message_uses_the_field_name_like_today() -> None:
    out = non_empty_string("", field("area_path"), rule_for("area_path", "non_empty_string"), ctx())
    assert out == [("area_path is required", None)]


# ── tag_charset ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("tags", "n_warnings"),
    [
        (["login", "auth"], 0),
        (["with spaces ok"], 0),
        (["Mixed Case 123"], 0),
        (["has-a-hyphen"], 1),
        (["under_score"], 1),
        (["a" * 41], 1),
        (["a" * 40], 0),
        (["bad!", "also#bad"], 2),
    ],
)
def test_tag_charset(tags: list[str], n_warnings: int) -> None:
    out = tag_charset(tags, field("tags"), rule_for("tags", "tag_charset"), ctx())
    assert len(out) == n_warnings


def test_tag_charset_message_is_todays_text() -> None:
    out = tag_charset(["bad!"], field("tags"), rule_for("tags", "tag_charset"), ctx())
    assert out == [
        (
            "Tag 'bad!' is too long or contains invalid characters "
            "(max 40, alphanumeric + spaces only)",
            None,
        )
    ]


def test_tag_charset_is_a_warning_not_an_error() -> None:
    assert rule_for("tags", "tag_charset").severity == "warning"  # type: ignore[attr-defined]


# ── message overrides and {label} rendering ───────────────────────────────────


def test_label_placeholder_renders_per_type() -> None:
    """A shared field definition words itself correctly for whatever type includes it."""
    bug_like = WorkItemTypeSpec(
        slug="demo",
        ado_name="Bug",
        label="Bug",
        fields=[field("acceptance_criteria")],
        narrative_field="acceptance_criteria",
        title_field="acceptance_criteria",
    )
    out = non_empty_list(
        [],
        field("acceptance_criteria"),
        rule_for("acceptance_criteria", "non_empty_list"),
        ctx(spec=bug_like),
    )
    assert out[0][1] is not None
    assert "this Bug" in out[0][1]


# ── the registry is complete ──────────────────────────────────────────────────


def test_every_primitive_is_registered_and_callable() -> None:
    assert len(RULE_FNS) == 9
    for name, fn in RULE_FNS.items():
        assert callable(fn), name
