"""Draft field validator.

Phase 2: existence-only checks (required fields are non-empty).
Full field rules (length, ADO path resolution, LLM quality check) are Phase 3.
See DESIGN §7.2-7.4.
"""

from __future__ import annotations

from pbi_agent.models import Draft, FieldError, ValidationResult


def validate(draft: Draft) -> ValidationResult:
    """Phase 2: presence check only. Full rules added in Phase 3."""
    errors: list[FieldError] = []

    for name, value in [
        ("title", draft.title),
        ("description", draft.description),
        ("area_path", draft.area_path),
        ("iteration_path", draft.iteration_path),
    ]:
        if not (value and value.strip()):
            errors.append(
                FieldError(field=name, message=f"{name} is required but was not extracted")
            )

    if not draft.acceptance_criteria:
        errors.append(
            FieldError(
                field="acceptance_criteria",
                message="at least one acceptance criterion is required",
            )
        )

    return ValidationResult(ok=len(errors) == 0, errors=errors)
