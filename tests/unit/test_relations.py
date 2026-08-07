"""Unit tests for relation-type alias resolution and CLI/override parsing."""

from __future__ import annotations

import pytest

from workitem_agent.models import Relation
from workitem_agent.relations import (
    RELATION_TYPE_ALIASES,
    coerce_relations,
    parse_relations_spec,
    resolve_relation_type,
)


@pytest.mark.parametrize(
    ("alias", "expected"),
    [
        ("parent", "System.LinkTypes.Hierarchy-Reverse"),
        ("related", "System.LinkTypes.Related"),
        ("predecessor", "System.LinkTypes.Dependency-Reverse"),
        ("successor", "System.LinkTypes.Dependency-Forward"),
    ],
)
def test_alias_resolves_to_reference_name(alias: str, expected: str) -> None:
    assert resolve_relation_type(alias) == expected


def test_alias_is_case_insensitive_and_trimmed() -> None:
    assert resolve_relation_type("  Parent ") == "System.LinkTypes.Hierarchy-Reverse"
    assert resolve_relation_type("RELATED") == "System.LinkTypes.Related"


def test_unknown_value_passes_through_unchanged() -> None:
    # A raw ADO reference name is not in the alias table and must pass through.
    raw = "System.LinkTypes.Dependency-Forward"
    assert resolve_relation_type(raw) == raw
    # Arbitrary unknown values are trimmed but otherwise returned as-is.
    assert resolve_relation_type("  Custom.LinkType  ") == "Custom.LinkType"


def test_every_alias_maps_to_a_reference_name() -> None:
    for alias, ref in RELATION_TYPE_ALIASES.items():
        assert resolve_relation_type(alias) == ref


# ── parse_relations_spec ──────────────────────────────────────────────────────


def test_parse_relations_spec_multiple_pairs() -> None:
    result = parse_relations_spec("parent:760879,affects:772322")
    assert result == [
        Relation(id=760879, relation="parent"),
        Relation(id=772322, relation="affects"),
    ]


def test_parse_relations_spec_bare_id_defaults_to_related() -> None:
    assert parse_relations_spec("101") == [Relation(id=101, relation="related")]


def test_parse_relations_spec_tolerates_whitespace() -> None:
    result = parse_relations_spec("  parent : 760879 , affects:772322  ")
    assert result == [
        Relation(id=760879, relation="parent"),
        Relation(id=772322, relation="affects"),
    ]


def test_parse_relations_spec_accepts_raw_reference_name() -> None:
    # Raw ADO reference names contain no colon, so rsplit(":", 1) keeps them intact.
    result = parse_relations_spec("System.LinkTypes.Hierarchy-Reverse:760879")
    assert result == [Relation(id=760879, relation="System.LinkTypes.Hierarchy-Reverse")]


@pytest.mark.parametrize("spec", ["", "   ", ",", " , "])
def test_parse_relations_spec_empty_yields_no_links(spec: str) -> None:
    assert parse_relations_spec(spec) == []


@pytest.mark.parametrize("spec", ["parent:abc", "123x", "affects:"])
def test_parse_relations_spec_rejects_non_integer_id(spec: str) -> None:
    with pytest.raises(ValueError, match="id must be an integer"):
        parse_relations_spec(spec)


# ── coerce_relations ──────────────────────────────────────────────────────────


def test_coerce_relations_from_dicts() -> None:
    result = coerce_relations([{"id": 760879, "relation": "parent"}, {"id": 101}])
    assert result == [
        Relation(id=760879, relation="parent"),
        Relation(id=101, relation="related"),  # relation defaults per the model
    ]


def test_coerce_relations_passes_through_relation_instances() -> None:
    rel = Relation(id=5, relation="affects")
    assert coerce_relations([rel]) == [rel]


def test_coerce_relations_empty_and_non_list() -> None:
    assert coerce_relations([]) == []
    assert coerce_relations(None) == []
