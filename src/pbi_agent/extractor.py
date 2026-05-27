"""LLM-based field extractor.

Stub for Phase 0. Implemented in Phase 2. See DESIGN §3.4.
"""

from __future__ import annotations

from pbi_agent.models import Draft


def extract(text_content: list[str]) -> Draft:
    """Extract PBI fields from freeform text using an LLM."""
    raise NotImplementedError


def extract_with_feedback(text_content: list[str], feedback: str) -> Draft:
    """Re-extract with linter/validator findings injected as feedback."""
    raise NotImplementedError
