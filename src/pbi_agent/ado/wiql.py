"""WIQL query builder for the lexical duplicate pre-filter.

Stub for Phase 0. Implemented in Phase 1. See DESIGN §10.4.
"""

from __future__ import annotations


def build_keyword_query(
    project: str,
    area_path: str,
    keywords: list[str],
    max_results: int = 50,
) -> str:
    """Build a WIQL query that matches PBIs containing the given keywords."""
    raise NotImplementedError
