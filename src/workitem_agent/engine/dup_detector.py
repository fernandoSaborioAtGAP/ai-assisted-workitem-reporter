"""Duplicate detector: lexical pre-filter + semantic ranking.

Two-stage approach (DESIGN §9.1):
  1. Lexical: WIQL keyword query returns top-N candidate IDs.
  2. Semantic: embed draft + candidates, compute cosine similarity,
     bucket results by the configured strong/weak thresholds.
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import numpy as np

from workitem_agent.ado.wiql import build_keyword_query, extract_keywords, run_wiql_query
from workitem_agent.ado.workitems import fetch_work_items
from workitem_agent.models import SearchCandidate

if TYPE_CHECKING:
    from workitem_agent.ado.client import AdoClient
    from workitem_agent.embeddings.base import EmbeddingProvider
    from workitem_agent.models import DuplicateDetectionConfig
    from workitem_agent.telemetry import TelemetryRecorder

logger = logging.getLogger(__name__)


@dataclass
class DupResult:
    """Bucketed results of a duplicate-detection run."""

    weak_matches: list[SearchCandidate] = field(default_factory=list)
    strong_matches: list[SearchCandidate] = field(default_factory=list)


def _cosine(a: list[float], b: list[float]) -> float:
    """Return cosine similarity in [0, 1]. Returns 0.0 for zero vectors."""
    va = np.array(a, dtype=float)
    vb = np.array(b, dtype=float)
    denom = float(np.linalg.norm(va)) * float(np.linalg.norm(vb))
    return float(np.dot(va, vb) / denom) if denom else 0.0


def _item_text(item: dict[str, Any]) -> str:
    """Concatenate title + plain-text description for embedding."""
    fields = item.get("fields", {})
    title = str(fields.get("System.Title", ""))
    raw_desc = str(fields.get("System.Description", "") or "")
    desc = re.sub(r"<[^>]+>", " ", raw_desc)
    return f"{title}\n{desc}".strip()


async def _fetch_candidates(
    client: AdoClient, wiql: str, max_results: int = 50
) -> tuple[list[dict[str, Any]], list[int]]:
    """Run WIQL pre-filter then fetch full work items in one event-loop run."""
    ids = await run_wiql_query(client, wiql, max_results)
    if not ids:
        return [], []
    items = await fetch_work_items(client, ids)
    return items, ids


def find_duplicates(
    title: str,
    description: str,
    *,
    client: AdoClient,
    embedding: EmbeddingProvider,
    config: DuplicateDetectionConfig,
    area_path: str,
    org_url: str,
    project: str,
    recorder: TelemetryRecorder,
    work_item_types: list[str] | None = None,
) -> DupResult:
    """Run two-stage duplicate detection against existing work items.

    Takes the title and description rather than a Draft: those are the only two
    fields it has ever read, and a standalone search has no draft to hand.

    ``work_item_types`` holds ADO type names to search; omitting it searches
    every type under the area path.

    Returns a DupResult with:
      - weak_matches: 0.65 ≤ similarity < 0.85, sorted descending
      - strong_matches: similarity ≥ 0.85, sorted descending
    """
    ts_start = datetime.now(tz=UTC).isoformat(timespec="milliseconds")
    embedding_model: str | None = getattr(embedding, "model", None)

    # Stage 1: lexical pre-filter
    keywords = extract_keywords(title, description)
    wiql = build_keyword_query(project, area_path, keywords, work_item_types)
    work_items: list[dict[str, Any]]
    work_items, candidate_ids = asyncio.run(_fetch_candidates(client, wiql, config.max_candidates))
    logger.info("Lexical pre-filter returned %d candidate(s)", len(candidate_ids))

    if not work_items:
        recorder.record(
            "dup_search",
            outcome="ok",
            ts_start=ts_start,
            ts_end=datetime.now(tz=UTC).isoformat(timespec="milliseconds"),
            embedding_count=0,
            embedding_model=embedding_model,
        )
        return DupResult()

    # Stage 2: embed + cosine similarity
    draft_text = f"{title}\n{re.sub(r'<[^>]+>', ' ', description)}".strip()
    candidate_texts = [_item_text(wi) for wi in work_items]
    all_texts = [draft_text, *candidate_texts]

    vecs = embedding.embed(all_texts)
    logger.info(
        "Embedded %d text(s) with model '%s'",
        len(all_texts),
        embedding_model or "unknown",
    )

    draft_vec = vecs[0]
    candidate_vecs = vecs[1:]

    draft_title_norm = title.strip().lower()
    draft_desc_norm = description.strip()

    weak: list[SearchCandidate] = []
    strong: list[SearchCandidate] = []

    for wi, vec in zip(work_items, candidate_vecs, strict=False):
        fields = wi.get("fields", {})
        item_id = int(str(wi.get("id", 0)))
        item_title = str(fields.get("System.Title", ""))
        item_desc = str(fields.get("System.Description", "") or "")
        item_type = str(fields.get("System.WorkItemType", "") or "")

        # Exclude self-matches (DESIGN note: prevent matching itself on re-run)
        if item_title.strip().lower() == draft_title_norm and item_desc.strip() == draft_desc_norm:
            continue

        sim = _cosine(draft_vec, vec)
        url = f"{org_url.rstrip('/')}/{project}/_workitems/edit/{item_id}"
        candidate = SearchCandidate(
            id=item_id,
            title=item_title,
            similarity=sim,
            url=url,
            work_item_type=item_type,
        )

        if sim >= config.strong_match_threshold:
            strong.append(candidate)
        elif sim >= config.weak_match_threshold:
            weak.append(candidate)

    strong.sort(key=lambda c: -c.similarity)
    weak.sort(key=lambda c: -c.similarity)

    recorder.record(
        "dup_search",
        outcome="ok",
        ts_start=ts_start,
        ts_end=datetime.now(tz=UTC).isoformat(timespec="milliseconds"),
        embedding_count=len(all_texts),
        embedding_model=embedding_model,
    )

    return DupResult(weak_matches=weak, strong_matches=strong)
