"""Deterministic output linter: deny-list checks on LLM-extracted draft.

Stub for Phase 0. Implemented in Phase 3. See DESIGN §7.1.
"""

from __future__ import annotations

from pbi_agent.models import Draft, LinterResult


def lint(draft: Draft) -> LinterResult:
    """Check draft for known LLM failure modes (placeholders, apologies, etc.)."""
    raise NotImplementedError
