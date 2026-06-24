"""Work-item relation types: friendly aliases → ADO link reference names.

A new PBI can be linked to other work items by any relation kind. Users specify
a short alias (e.g. ``parent``, ``related``) which is resolved to the ADO link
type reference name used in the ``/relations/-`` patch op. Unknown values pass
through unchanged, so raw ``System.LinkTypes.*`` reference names also work.
"""

from __future__ import annotations

# Friendly alias → ADO link type reference name.
# "-Forward"/"-Reverse" encode link direction from the perspective of the new PBI.
RELATION_TYPE_ALIASES: dict[str, str] = {
    "parent": "System.LinkTypes.Hierarchy-Reverse",
    "child": "System.LinkTypes.Hierarchy-Forward",
    "related": "System.LinkTypes.Related",
    "predecessor": "System.LinkTypes.Dependency-Reverse",
    "successor": "System.LinkTypes.Dependency-Forward",
    "duplicate": "System.LinkTypes.Duplicate-Forward",
    "duplicate-of": "System.LinkTypes.Duplicate-Reverse",
    "tests": "Microsoft.VSTS.Common.TestedBy-Reverse",
    "tested-by": "Microsoft.VSTS.Common.TestedBy-Forward",
    "affects": "Microsoft.VSTS.Common.Affects-Forward",
    "affected-by": "Microsoft.VSTS.Common.Affects-Reverse",
}


def resolve_relation_type(relation: str) -> str:
    """Map a friendly alias to its ADO link reference name.

    Aliases are matched case-insensitively. Unknown values (e.g. a raw
    ``System.LinkTypes.*`` reference name) are returned unchanged.
    """
    cleaned = relation.strip()
    return RELATION_TYPE_ALIASES.get(cleaned.lower(), cleaned)
