"""Unit tests for the value shapers.

``html_ul_li`` and ``semicolon_join`` reproduce exactly what ado/workitems.py
writes today, so the parity gate can compare patch documents byte for byte.
"""

from __future__ import annotations

import pytest

from workitem_agent.engine.shapers import (
    SHAPERS,
    html,
    html_sections,
    html_ul_li,
    integer,
    semicolon_join,
    text,
)


def test_text_passes_strings_through() -> None:
    assert text("Some title") == "Some title"


@pytest.mark.parametrize("shaper", [text, html])
def test_none_becomes_empty_string(shaper: object) -> None:
    assert shaper(None) == ""  # type: ignore[operator]


def test_html_does_not_escape_markup() -> None:
    assert html("<p>kept <em>as-is</em></p>") == "<p>kept <em>as-is</em></p>"


def test_html_ul_li_matches_todays_acceptance_criteria_rendering() -> None:
    assert html_ul_li(["first item", "second item"]) == (
        "<ul><li>first item</li><li>second item</li></ul>"
    )


def test_html_ul_li_on_empty_list_emits_empty_ul_like_today() -> None:
    """Today's create always writes the AcceptanceCriteria op, even with no criteria."""
    assert html_ul_li([]) == "<ul></ul>"


def test_semicolon_join_matches_todays_tags_rendering() -> None:
    assert semicolon_join(["login", "auth"]) == "login; auth"


def test_semicolon_join_on_empty_list() -> None:
    assert semicolon_join([]) == ""


def test_scalar_passed_to_a_list_shaper_is_treated_as_one_item() -> None:
    assert html_ul_li("lonely") == "<ul><li>lonely</li></ul>"


@pytest.mark.parametrize(("value", "expected"), [(2, 2), ("3", 3), (" 4 ", 4)])
def test_integer_coerces(value: object, expected: int) -> None:
    assert integer(value) == expected


def test_integer_rejects_nonsense() -> None:
    with pytest.raises(ValueError):
        integer("high")


def test_registry_covers_every_public_shaper() -> None:
    assert set(SHAPERS) == {
        "text",
        "html",
        "html_ul_li",
        "html_sections",
        "semicolon_join",
        "integer",
    }


# ── html_sections ─────────────────────────────────────────────────────────────


def test_html_sections_renders_headings_lists_and_html() -> None:
    assert html_sections(
        [
            ("", "<h3>In plain terms</h3><p>The grid is wrong.</p>"),
            ("Steps to reproduce", ["Run steps 1 to 11 of the TC"]),
            ("Actual", ["An extra empty column is shown"]),
        ]
    ) == (
        "<h3>In plain terms</h3><p>The grid is wrong.</p>"
        "<h3>Steps to reproduce</h3><ul><li>Run steps 1 to 11 of the TC</li></ul>"
        "<h3>Actual</h3><ul><li>An extra empty column is shown</li></ul>"
    )


def test_html_sections_emits_no_heading_for_a_blank_one() -> None:
    assert html_sections([("", "<p>body</p>")]) == "<p>body</p>"


def test_html_sections_on_no_sections_is_empty() -> None:
    """Empty sections are dropped by ``value_for``, so nothing arrives to render."""
    assert html_sections([]) == ""


def test_html_sections_falls_back_to_html_for_a_non_composed_value() -> None:
    assert html_sections("<p>plain</p>") == "<p>plain</p>"
    assert html_sections(None) == ""
