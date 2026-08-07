"""WIQL query builder and lexical helpers for the duplicate pre-filter.

See DESIGN §10.4.
"""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from workitem_agent.ado.client import AdoClient

_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "and",
        "or",
        "but",
        "in",
        "on",
        "at",
        "to",
        "for",
        "of",
        "with",
        "by",
        "from",
        "is",
        "it",
        "this",
        "that",
        "be",
        "are",
        "was",
        "were",
        "has",
        "have",
        "had",
        "not",
        "no",
        "can",
        "will",
        "should",
        "would",
        "could",
        "if",
        "then",
        "when",
        "where",
        "which",
        "who",
        "what",
        "how",
        "why",
        "as",
        "up",
        "do",
        "did",
        "its",
        "into",
        "than",
        "so",
        "about",
        "also",
        "all",
        "after",
        "before",
        "more",
        "just",
        "any",
        "may",
    }
)


def extract_keywords(title: str, description: str, max_kw: int = 10) -> list[str]:
    """Extract top keywords from title+description for the WIQL pre-filter.

    Strips HTML, tokenizes, removes stopwords, returns up to max_kw
    terms sorted by descending frequency.
    """
    plain_desc = re.sub(r"<[^>]+>", " ", description)
    text = f"{title} {plain_desc}"
    tokens = re.findall(r"[a-zA-Z]{3,}", text.lower())
    counts: dict[str, int] = {}
    for t in tokens:
        if t not in _STOPWORDS:
            counts[t] = counts.get(t, 0) + 1
    return sorted(counts, key=lambda k: -counts[k])[:max_kw]


async def run_wiql_query(client: AdoClient, query: str, max_results: int = 50) -> list[int]:
    """POST a WIQL query and return matching work item IDs.

    max_results is passed as the $top URL parameter per WIQL REST API convention;
    it does NOT belong in the query string itself.
    """
    logger.debug("WIQL query:\n%s", query)
    result = await client.post(
        "_apis/wit/wiql",
        {"query": query},
        extra_params={"$top": str(max_results)},
    )
    items = result.get("workItems", [])
    return [int(item["id"]) for item in items]


def build_keyword_query(
    project: str,
    area_path: str,
    keywords: list[str],
) -> str:
    """Build a WIQL query that matches PBIs whose title contains the given keywords.

    When keywords is empty, returns all PBIs under the area path (no text filter).
    Single-quotes in values are escaped by doubling per WIQL convention.
    System.Description is an HTML field and does not support CONTAINS in WIQL;
    description similarity is handled by the semantic ranking stage instead.
    Result-count limiting is done via the $top REST parameter in run_wiql_query.
    """
    escaped_area = area_path.replace("'", "''")

    base = (
        "SELECT [System.Id], [System.Title]\n"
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

    condition = " OR ".join(clauses)
    return base + f"\n  AND ({condition})\nORDER BY [System.ChangedDate] DESC"
