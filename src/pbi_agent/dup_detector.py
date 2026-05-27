"""Duplicate detector: lexical pre-filter + semantic ranking.

Stub for Phase 0. Implemented in Phase 5. See DESIGN §9.1.
"""

from __future__ import annotations

from pbi_agent.models import Draft, SearchCandidate


def find_duplicates(draft: Draft) -> list[SearchCandidate]:
    """Search for semantically similar existing PBIs."""
    raise NotImplementedError
