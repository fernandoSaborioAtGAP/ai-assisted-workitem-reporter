"""Draft field validator.

Full field rules including the LLM description-quality check.
See DESIGN SS7.2-7.4.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime

import anthropic

from workitem_agent.errors import LLMError
from workitem_agent.models import (
    AgentConfig,
    DescriptionQualityResult,
    Draft,
    FieldError,
    ValidationResult,
)
from workitem_agent.prompts import load_prompt
from workitem_agent.telemetry import TelemetryRecorder

# Code fence pattern reused from extractor
_FENCE_RE = re.compile(r"^```[a-z]*\n?(.*?)\n?```$", re.DOTALL)
_TAG_RE = re.compile(r"^[A-Za-z0-9 ]+$")
_BRACKET_TAG_RE = re.compile(r"^\[([^\]]+)\](.*)$", re.DOTALL)

# ── Plain-terms opener (DESIGN §7.2) ─────────────────────────────────────────
# Deliberately loose: the heading may be <h2>/<h3>/<strong>, wrapped in <p>,
# numbered ("0."), colon-suffixed, or upper-cased, so strip tags and look for the
# phrase near the top of the visible text rather than matching an exact HTML
# shape. Warning-only: a false negative costs one stderr line, never a retry.
_TAG_STRIP_RE = re.compile(r"<[^>]+>")
_PLAIN_TERMS_HEAD_CHARS = 400
_PLAIN_TERMS_RE = re.compile(r"\bin\s+plain\s+(?:terms|english|language)\b", re.IGNORECASE)


def _has_plain_terms_opening(description: str) -> bool:
    """True if the description opens with a plain-language 'In plain terms' section."""
    head = _TAG_STRIP_RE.sub(" ", description)[:_PLAIN_TERMS_HEAD_CHARS]
    return bool(_PLAIN_TERMS_RE.search(head))


def _check_description_quality(
    description: str,
    *,
    model: str,
    api_key: str,
    attempt: int,
    recorder: TelemetryRecorder,
) -> DescriptionQualityResult:
    """Call the LLM to judge description completeness. See DESIGN §7.3."""
    template = load_prompt("description_quality")
    prompt = template.replace("{description}", description)

    ts_start = datetime.now(tz=UTC).isoformat(timespec="milliseconds")
    client = anthropic.Anthropic(api_key=api_key)
    try:
        response = client.messages.create(
            model=model,
            max_tokens=512,
            messages=[{"role": "user", "content": prompt}],
        )
    except anthropic.APIError as exc:
        ts_end = datetime.now(tz=UTC).isoformat(timespec="milliseconds")
        recorder.record(
            "description_quality",
            outcome="failed",
            attempt=attempt,
            ts_start=ts_start,
            ts_end=ts_end,
            llm_model=model,
            error_class="LLMError",
        )
        raise LLMError(f"Description quality check failed: {exc}") from exc

    ts_end = datetime.now(tz=UTC).isoformat(timespec="milliseconds")
    first_block = response.content[0]
    if not hasattr(first_block, "text"):
        recorder.record(
            "description_quality",
            outcome="failed",
            attempt=attempt,
            ts_start=ts_start,
            ts_end=ts_end,
            llm_model=model,
            error_class="UnexpectedContentBlock",
        )
        raise LLMError(f"Unexpected content block type: {type(first_block).__name__}")

    raw = first_block.text.strip()
    tok_in: int = response.usage.input_tokens
    tok_out: int = response.usage.output_tokens

    fence_match = _FENCE_RE.match(raw)
    if fence_match:
        raw = fence_match.group(1).strip()

    try:
        data = json.loads(raw)
        result = DescriptionQualityResult.model_validate(data)
    except Exception as exc:
        recorder.record(
            "description_quality",
            outcome="failed",
            attempt=attempt,
            ts_start=ts_start,
            ts_end=ts_end,
            llm_model=model,
            tokens_in=tok_in,
            tokens_out=tok_out,
            error_class="ParseError",
        )
        raise LLMError(f"Description quality response not parseable: {exc}") from exc

    outcome = "ok" if not result.missing_aspects else "retry"
    recorder.record(
        "description_quality",
        outcome=outcome,
        attempt=attempt,
        ts_start=ts_start,
        ts_end=ts_end,
        llm_model=model,
        tokens_in=tok_in,
        tokens_out=tok_out,
    )
    return result


def validate(
    draft: Draft,
    *,
    config: AgentConfig,
    api_key: str,
    attempt: int = 1,
    recorder: TelemetryRecorder,
) -> ValidationResult:
    """Full field validation with LLM description-quality check. See DESIGN SS7.2-7.4."""
    errors: list[FieldError] = []
    warnings: list[FieldError] = []

    ts_start = datetime.now(tz=UTC).isoformat(timespec="milliseconds")

    # ── title ──────────────────────────────────────────────────────────────────
    title = draft.title.strip()
    if len(title) < 10 or len(title) > 255:
        errors.append(
            FieldError(
                field="title",
                message=f"Title must be 10-255 characters (got {len(title)})",
                suggestion=(
                    "Short title needed. If you want a sub-type tag like [Zero Stubs], include it."
                ),
            )
        )
    elif config.title.require_subtype_tag:
        prepend = config.title.prepend.strip()
        remainder = title[len(prepend) :].strip() if title.startswith(prepend) else title
        tag_match = _BRACKET_TAG_RE.match(remainder)
        if not tag_match or not tag_match.group(2).strip():
            errors.append(
                FieldError(
                    field="title",
                    message=(
                        "Title must contain a subtype tag after the prepend, "
                        "e.g. [Zero Stubs] description of issue"
                    ),
                    suggestion=(
                        "Short title needed. "
                        "If you want a sub-type tag like [Zero Stubs], include it."
                    ),
                )
            )

    # ── description ────────────────────────────────────────────────────────────
    desc = draft.description.strip()
    if len(desc) < 50:
        errors.append(
            FieldError(
                field="description",
                message=f"Description must be at least 50 characters (got {len(desc)})",
                suggestion="Provide a more complete description of the issue.",
            )
        )
    else:
        if not _has_plain_terms_opening(desc):
            warnings.append(
                FieldError(
                    field="description",
                    message=(
                        "Description does not open with a plain-language "
                        "'In plain terms' section (not blocking; submitted as-is)."
                    ),
                    suggestion=(
                        "Add an <h3>In plain terms</h3> heading plus one 2-4 sentence "
                        "paragraph at the top of the description, describing the problem "
                        "and its cause without code identifiers or file references."
                    ),
                )
            )
        try:
            quality = _check_description_quality(
                desc,
                model=config.llm.description_quality_model,
                api_key=api_key,
                attempt=attempt,
                recorder=recorder,
            )
            if quality.missing_aspects:
                errors.append(
                    FieldError(
                        field="description",
                        message=f"Description is missing: {', '.join(quality.missing_aspects)}",
                        suggestion=quality.suggested_prompt or None,
                    )
                )
        except LLMError:
            # LLM transient failure degrades gracefully — don't block submission
            warnings.append(
                FieldError(
                    field="description",
                    message=(
                        "Could not run description quality check (LLM error). "
                        "Proceeding without quality judgment."
                    ),
                )
            )

    # ── acceptance_criteria ────────────────────────────────────────────────────
    if not draft.acceptance_criteria:
        errors.append(
            FieldError(
                field="acceptance_criteria",
                message="At least one acceptance criterion is required.",
                suggestion=(
                    "What needs to be true for this PBI to be considered done? "
                    "List one or more criteria."
                ),
            )
        )
    else:
        for i, criterion in enumerate(draft.acceptance_criteria):
            word_count = len(criterion.split())
            if word_count < 5:
                errors.append(
                    FieldError(
                        field="acceptance_criteria",
                        message=f"Criterion {i + 1} has fewer than 5 words: {criterion!r}",
                        suggestion=(
                            "Each criterion must describe a testable condition in at least 5 words."
                        ),
                    )
                )

    # ── area_path / iteration_path ─────────────────────────────────────────────
    # Always sourced from config; existence in ADO is verified by --check.
    if not draft.area_path.strip():
        errors.append(FieldError(field="area_path", message="area_path is required"))
    if not draft.iteration_path.strip():
        errors.append(FieldError(field="iteration_path", message="iteration_path is required"))

    # ── tags ───────────────────────────────────────────────────────────────────
    for tag in draft.tags:
        if len(tag) > 40 or not _TAG_RE.match(tag):
            warnings.append(
                FieldError(
                    field="tags",
                    message=(
                        f"Tag {tag!r} is too long or contains invalid characters "
                        "(max 40, alphanumeric + spaces only)"
                    ),
                )
            )

    ts_end = datetime.now(tz=UTC).isoformat(timespec="milliseconds")
    recorder.record(
        "validate",
        outcome="ok" if not errors else "failed",
        attempt=attempt,
        ts_start=ts_start,
        ts_end=ts_end,
    )

    return ValidationResult(ok=len(errors) == 0, errors=errors, warnings=warnings)
