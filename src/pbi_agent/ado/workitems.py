"""ADO work item operations: create, patch, fetch.

Stub for Phase 0. Implemented in Phase 1 (fetch/validate) and Phase 2 (create).
See DESIGN §10.3, §10.5, §10.6.
"""

from __future__ import annotations


async def fetch_work_items(
    client: object,
    ids: list[int],
) -> list[dict[str, object]]:
    """Fetch work items by ID, expanding all fields."""
    raise NotImplementedError


async def create_pbi(
    client: object,
    fields: dict[str, object],
) -> dict[str, object]:
    """Create a Product Backlog Item. Returns the created work item."""
    raise NotImplementedError


async def append_to_discussion(
    client: object,
    work_item_id: int,
    comment: str,
) -> None:
    """Append a comment to the Discussion (System.History) of a work item."""
    raise NotImplementedError
