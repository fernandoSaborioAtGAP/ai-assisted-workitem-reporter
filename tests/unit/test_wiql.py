"""Unit tests for WIQL query builder."""

from __future__ import annotations

from pbi_agent.ado.wiql import build_keyword_query


def test_build_with_keywords() -> None:
    q = build_keyword_query("MyProj", "MyProj\\Area", ["crash", "login"])
    assert "CONTAINS 'crash'" in q
    assert "CONTAINS 'login'" in q
    assert "[System.Title]" in q
    assert "[System.Description]" in q


def test_build_no_keywords() -> None:
    q = build_keyword_query("MyProj", "MyProj\\Area", [])
    assert "CONTAINS" not in q
    assert "AND (" not in q
    assert "Product Backlog Item" in q
    assert "MyProj\\Area" in q


def test_single_quote_escaping() -> None:
    q = build_keyword_query("P", "P\\A", ["user's input"])
    assert "user''s input" in q
    assert "user's input" not in q.replace("user''s input", "")


def test_area_path_quote_escaping() -> None:
    q = build_keyword_query("P", "P\\O'Brien's Area", [])
    assert "O''Brien''s Area" in q


def test_top_clause() -> None:
    q = build_keyword_query("P", "P\\A", ["x"], max_results=25)
    assert "SELECT TOP 25" in q


def test_default_top_clause() -> None:
    q = build_keyword_query("P", "P\\A", ["x"])
    assert "SELECT TOP 50" in q


def test_keyword_limit_at_ten() -> None:
    keywords = [f"kw{i}" for i in range(15)]
    q = build_keyword_query("P", "P\\A", keywords)
    # Only first 10 keywords should be present
    assert "kw9" in q
    assert "kw10" not in q


def test_order_by_present() -> None:
    q = build_keyword_query("P", "P\\A", ["x"])
    assert "ORDER BY [System.ChangedDate] DESC" in q
