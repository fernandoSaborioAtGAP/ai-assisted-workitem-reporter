"""Work-item relation types: friendly aliases → ADO link reference names.

A new PBI can be linked to other work items by any relation kind. Users specify
a short alias (e.g. ``parent``, ``related``) which is resolved to the ADO link
type reference name used in the ``/relations/-`` patch op. Unknown values pass
through unchanged, so raw ``System.LinkTypes.*`` reference names also work.
"""

from __future__ import annotations

from workitem_agent.models import Relation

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


def parse_relations_spec(spec: str) -> list[Relation]:
    """Parse a CLI ``--relations`` value into a list of :class:`Relation`.

    The spec is a comma-separated list of ``<relation>:<id>`` tokens, e.g.
    ``"parent:760879,affects:772322"``. A bare ``<id>`` token defaults the
    relation to ``"related"`` (matching the ``Relation`` model default). The
    relation label is not validated here — unknown values pass through so a raw
    ADO reference name (``"System.LinkTypes.Hierarchy-Reverse:760879"``) works
    too, consistent with :func:`resolve_relation_type`.

    An empty or whitespace-only spec yields an empty list (i.e. "no links").

    Raises:
        ValueError: if a token has a non-integer id.
    """
    relations: list[Relation] = []
    for raw_token in spec.split(","):
        token = raw_token.strip()
        if not token:
            continue
        if ":" in token:
            relation, id_str = token.rsplit(":", 1)
            relation = relation.strip() or "related"
        else:
            relation, id_str = "related", token
        id_str = id_str.strip()
        try:
            work_item_id = int(id_str)
        except ValueError as exc:
            raise ValueError(
                f"invalid relation '{token}': id must be an integer, got {id_str!r}"
            ) from exc
        relations.append(Relation(id=work_item_id, relation=relation))
    return relations


def coerce_relations(value: object) -> list[Relation]:
    """Normalize an ``overrides['relations']`` value into a list of Relations.

    Accepts a list of :class:`Relation` instances (as produced by the CLI parser)
    or a list of mappings such as ``[{"id": 760879, "relation": "parent"}]`` (as
    delivered over MCP as JSON). Non-list values yield an empty list.
    """
    if not isinstance(value, list):
        return []
    return [v if isinstance(v, Relation) else Relation.model_validate(v) for v in value]
