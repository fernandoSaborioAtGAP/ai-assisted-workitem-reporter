"""ADO work item operations: create, patch, fetch.

See DESIGN §10.3, §10.5, §10.6.
"""

from __future__ import annotations

import urllib.parse
from typing import TYPE_CHECKING

from workitem_agent.engine.shapers import SHAPERS
from workitem_agent.relations import resolve_relation_type

if TYPE_CHECKING:
    from workitem_agent.ado.client import AdoClient
    from workitem_agent.models import Attachment, Draft, Relation
    from workitem_agent.witypes.spec import WorkItemTypeSpec


def _attached_file_op(url: str) -> dict[str, object]:
    """Patch op linking an already-uploaded attachment to a work item."""
    return {
        "op": "add",
        "path": "/relations/-",
        "value": {
            "rel": "AttachedFile",
            "url": url,
            "attributes": {"comment": ""},
        },
    }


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


async def fetch_type_fields(client: AdoClient, ado_type: str) -> dict[str, bool]:
    """Return {referenceName: alwaysRequired} for one work item type in this project.

    The process template is customisable, so a type's field set is a property of
    the project rather than something that can be read off Microsoft's docs.
    Used by --check to confirm a spec's ado_fields actually exist before a run
    discovers it as an HTTP 400 halfway through creating an item.
    """
    encoded = urllib.parse.quote(ado_type, safe="")
    result = await client.get(f"_apis/wit/workitemtypes/{encoded}/fields")
    from typing import cast

    fields = cast(list[dict[str, object]], result.get("value", []))
    return {
        str(f["referenceName"]): bool(f.get("alwaysRequired", False))
        for f in fields
        if "referenceName" in f
    }


async def create_work_item(
    client: AdoClient,
    draft: Draft,
    spec: WorkItemTypeSpec,
) -> dict[str, object]:
    """Create a work item of the spec's ADO type from a Draft.

    The spec supplies the endpoint, the field order, the ADO reference names and
    the shaper per field, so this stays free of the type registry — the resolved
    spec arrives as an argument (see the architecture invariants in CLAUDE.md).
    Returns the ADO work item dict.
    """
    patch_doc: list[dict[str, object]] = []

    for spec_field in spec.persisted_fields():
        value = spec.value_for(spec_field, draft.get)
        if spec_field.omit_if_empty and not value:
            continue
        patch_doc.append(
            {
                "op": "add",
                "path": f"/fields/{spec_field.ado_field}",
                "value": SHAPERS[spec_field.shaper](value),
            }
        )

    # Fields the type always sets to a fixed value rather than extracting, e.g.
    # a Bug's Value Area and Severity. Config may override them per type.
    for reference_name, constant in spec.constants.items():
        patch_doc.append({"op": "add", "path": f"/fields/{reference_name}", "value": constant})

    for rel in draft.relations:
        patch_doc.append(
            {
                "op": "add",
                "path": "/relations/-",
                "value": {
                    "rel": resolve_relation_type(rel.relation),
                    "url": f"{client.org_url}/_apis/wit/workItems/{rel.id}",
                },
            }
        )

    for att in draft.attachments:
        patch_doc.append(_attached_file_op(att.url))

    from typing import cast

    endpoint = f"_apis/wit/workitems/${urllib.parse.quote(spec.ado_name, safe='')}"
    return cast(dict[str, object], await client.post_json_patch(endpoint, patch_doc))


async def add_relations(
    client: AdoClient,
    work_item_id: int,
    relations: list[Relation],
) -> None:
    """Add links to an existing work item, after it has been created.

    Same operation shape as the /relations/- entries in create_work_item; used
    when the target ids are only known once the new item exists.
    """
    if not relations:
        return
    patch_doc: list[dict[str, object]] = [
        {
            "op": "add",
            "path": "/relations/-",
            "value": {
                "rel": resolve_relation_type(rel.relation),
                "url": f"{client.org_url}/_apis/wit/workItems/{rel.id}",
            },
        }
        for rel in relations
    ]
    await client.patch(f"_apis/wit/workitems/{work_item_id}", patch_doc)


async def append_to_discussion(
    client: AdoClient,
    work_item_id: int,
    comment: str,
    attachments: list[Attachment] | None = None,
) -> None:
    """Append a comment to the Discussion (System.History) of a work item.

    Any `attachments` are linked to the same work item in the same PATCH, so the
    comment and the evidence it refers to land in one revision. Without this the
    blobs stay unreferenced and ADO garbage-collects them, leaving the comment
    pointing at files that do not exist (DESIGN §10.6).
    """
    patch_doc: list[dict[str, object]] = [
        {"op": "add", "path": "/fields/System.History", "value": comment}
    ]
    for att in attachments or []:
        patch_doc.append(_attached_file_op(att.url))
    await client.patch(f"_apis/wit/workitems/{work_item_id}", patch_doc)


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
