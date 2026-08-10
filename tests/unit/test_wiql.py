"""Unit tests for WIQL query builder."""

from __future__ import annotations

from workitem_agent.ado.wiql import build_keyword_query


def test_build_with_keywords() -> None:
    q = build_keyword_query("MyProj", "MyProj\\Area", ["crash", "login"])
    assert "CONTAINS 'crash'" in q
    assert "CONTAINS 'login'" in q
    assert "[System.Title]" in q
    assert "[System.Description]" not in q


def test_build_no_keywords() -> None:
    q = build_keyword_query("MyProj", "MyProj\\Area", [], ["Product Backlog Item"])
    assert "CONTAINS" not in q
    assert "AND (" not in q
    assert "[System.WorkItemType] IN ('Product Backlog Item')" in q
    assert "MyProj\\Area" in q


def test_build_multiple_types_become_an_in_clause() -> None:
    q = build_keyword_query("MyProj", "MyProj\\Area", [], ["Bug", "Product Backlog Item"])
    assert "[System.WorkItemType] IN ('Bug', 'Product Backlog Item')" in q


def test_build_omits_the_type_clause_when_no_types_are_given() -> None:
    """``IN ()`` is a WIQL syntax error, so an empty list must drop the clause."""
    for types in ([], None):
        q = build_keyword_query("MyProj", "MyProj\\Area", ["crash"], types)
        assert "System.WorkItemType" not in q
        assert "IN ()" not in q


def test_build_escapes_quotes_in_type_names() -> None:
    q = build_keyword_query("MyProj", "MyProj\\Area", [], ["O'Brien Type"])
    assert "IN ('O''Brien Type')" in q


def test_single_quote_escaping() -> None:
    q = build_keyword_query("P", "P\\A", ["user's input"])
    assert "user''s input" in q
    assert "user's input" not in q.replace("user''s input", "")


def test_area_path_quote_escaping() -> None:
    q = build_keyword_query("P", "P\\O'Brien's Area", [])
    assert "O''Brien''s Area" in q


def test_no_top_in_select() -> None:
    q = build_keyword_query("P", "P\\A", ["x"])
    assert "SELECT TOP" not in q
    assert "SELECT [System.Id]" in q


def test_keyword_limit_at_ten() -> None:
    keywords = [f"kw{i}" for i in range(15)]
    q = build_keyword_query("P", "P\\A", keywords)
    # Only first 10 keywords should be present
    assert "kw9" in q
    assert "kw10" not in q


def test_order_by_present() -> None:
    q = build_keyword_query("P", "P\\A", ["x"])
    assert "ORDER BY [System.ChangedDate] DESC" in q
