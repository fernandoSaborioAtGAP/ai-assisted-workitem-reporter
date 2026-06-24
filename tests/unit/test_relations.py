"""Unit tests for relation-type alias resolution."""

from __future__ import annotations

import pytest

from pbi_agent.relations import RELATION_TYPE_ALIASES, resolve_relation_type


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
