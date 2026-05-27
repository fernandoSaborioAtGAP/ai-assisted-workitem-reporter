"""WIQL query builder for the lexical duplicate pre-filter.

See DESIGN §10.4.
"""

from __future__ import annotations


def build_keyword_query(
    project: str,
    area_path: str,
    keywords: list[str],
    max_results: int = 50,
) -> str:
    """Build a WIQL query that matches PBIs containing the given keywords.

    When keywords is empty, returns all PBIs under the area path (no text filter).
    Single-quotes in values are escaped by doubling per WIQL convention.
    """
    escaped_area = area_path.replace("'", "''")

    base = (
        f"SELECT TOP {max_results} [System.Id], [System.Title]\n"
        "FROM WorkItems\n"
        "WHERE [System.TeamProject] = @project\n"
        "  AND [System.WorkItemType] = 'Product Backlog Item'\n"
        f"  AND [System.AreaPath] UNDER '{escaped_area}'"
    )

    if not keywords:
        return base + "\nORDER BY [System.ChangedDate] DESC"

    clauses: list[str] = []
    for kw in keywords[:10]:
        esc = kw.replace("'", "''")
        clauses.append(f"[System.Title] CONTAINS '{esc}'")
        clauses.append(f"[System.Description] CONTAINS '{esc}'")

    condition = " OR ".join(clauses)
    return base + f"\n  AND ({condition})\nORDER BY [System.ChangedDate] DESC"
