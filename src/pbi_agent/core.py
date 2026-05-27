"""Core library functions: draft(), submit(), search().

Stub for Phase 0. Implemented progressively in Phases 2-6.
"""

from __future__ import annotations

from pbi_agent.models import (
    DraftResponse,
    SearchResponse,
    SubmitResponse,
)


def draft(
    input_text: str,
    attachments: list[str] | None = None,
    overrides: dict[str, object] | None = None,
) -> DraftResponse:
    """Parse input, extract fields, validate. Returns draft or missing-fields list."""
    raise NotImplementedError


def submit(draft_input: object) -> SubmitResponse:
    """Run duplicate check, then create or append PBI. Returns outcome."""
    raise NotImplementedError


def search(query: str, scope: str | None = None) -> SearchResponse:
    """Standalone duplicate search. No side effects."""
    raise NotImplementedError
