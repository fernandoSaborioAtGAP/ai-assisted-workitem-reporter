"""Novelty judge: LLM call deciding whether a new report adds information.

Stub for Phase 0. Implemented in Phase 6. See DESIGN §9.3.
"""

from __future__ import annotations


def judge_novelty(
    existing_pbi: dict[str, object],
    new_report: dict[str, object],
) -> tuple[bool, str | None]:
    """Determine if new_report adds information not present in existing_pbi.

    Returns:
        (adds_new_info, new_info_summary) — summary is None when adds_new_info is False.
    """
    raise NotImplementedError
