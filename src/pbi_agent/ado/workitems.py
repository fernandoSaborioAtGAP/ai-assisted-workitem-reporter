"""ADO work item operations: create, patch, fetch.

Phase 1 implements: fetch_work_items, validate_area_path,
    validate_iteration_path, validate_parent_type.
Phase 2 implements: create_pbi, append_to_discussion.
See DESIGN §10.3, §10.5, §10.6.
"""

from __future__ import annotations

import urllib.parse
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pbi_agent.ado.client import AdoClient


async def fetch_work_items(
    client: AdoClient,
    ids: list[int],
) -> list[dict[str, object]]:
    """Fetch work items by ID, expanding all fields."""
    if not ids:
        return []
    ids_param = ",".join(str(i) for i in ids)
    result = await client.get("_apis/wit/workitems", ids=ids_param, **{"$expand": "all"})
    from typing import cast

    return cast(list[dict[str, object]], result.get("value", []))


async def validate_area_path(client: AdoClient, area_path: str) -> bool:
    """Confirm the area path exists in ADO. Raises AdoNotFoundError if not."""
    child_path = _strip_project_prefix(client.project, area_path)
    api_path = "_apis/wit/classificationnodes/Areas"
    if child_path:
        encoded = urllib.parse.quote(child_path.replace("\\", "/"), safe="/")
        api_path = f"{api_path}/{encoded}"
    await client.get(api_path)
    return True


async def validate_iteration_path(client: AdoClient, iteration_path: str) -> bool:
    """Confirm the iteration path exists in ADO. Raises AdoNotFoundError if not."""
    child_path = _strip_project_prefix(client.project, iteration_path)
    api_path = "_apis/wit/classificationnodes/Iterations"
    if child_path:
        encoded = urllib.parse.quote(child_path.replace("\\", "/"), safe="/")
        api_path = f"{api_path}/{encoded}"
    await client.get(api_path)
    return True


async def validate_parent_type(client: AdoClient, parent_id: int) -> str:
    """Return the work item type of the given ID (e.g. 'Feature', 'Task')."""
    result = await client.get(
        f"_apis/wit/workitems/{parent_id}",
        **{"fields": "System.WorkItemType"},
    )
    fields = result.get("fields", {})
    return str(fields.get("System.WorkItemType", ""))


async def create_pbi(
    client: AdoClient,
    fields: dict[str, object],
) -> dict[str, object]:
    """Create a Product Backlog Item. Returns the created work item."""
    raise NotImplementedError


async def append_to_discussion(
    client: AdoClient,
    work_item_id: int,
    comment: str,
) -> None:
    """Append a comment to the Discussion (System.History) of a work item."""
    raise NotImplementedError


def _strip_project_prefix(project: str, path: str) -> str:
    """Strip the leading project-name segment from an area/iteration path.

    'MyProject\\Level1\\Level2' with project='MyProject' → 'Level1\\Level2'
    'MyProject' with project='MyProject' → ''
    """
    prefix = project + "\\"
    if path.startswith(prefix):
        return path[len(prefix) :]
    if path == project:
        return ""
    return path
