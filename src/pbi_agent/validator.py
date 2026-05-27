"""Field-level validator including LLM description-quality check.

Stub for Phase 0. Implemented in Phase 3. See DESIGN §7.2-7.4.
"""

from __future__ import annotations

from pbi_agent.models import Draft, ValidationResult


def validate(draft: Draft) -> ValidationResult:
    """Validate all fields in the draft against field rules."""
    raise NotImplementedError
