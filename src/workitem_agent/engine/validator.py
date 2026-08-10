"""Draft field validator.

Type-blind: which fields are checked, by which rules, with which severities, all
come from the spec. This module owns only the loop, the telemetry, and the one
rule that needs the network — the LLM description-quality judge, which is
injected into ``RuleContext`` so ``engine/rules.py`` stays free of ``anthropic``.

See DESIGN §§7.2-7.4.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime

import anthropic

from workitem_agent.engine.rules import RULE_FNS, RuleContext
from workitem_agent.errors import LLMError
from workitem_agent.models import (
    DescriptionQualityResult,
    Draft,
    FieldError,
    ResolvedTypeConfig,
    ValidationResult,
)
from workitem_agent.telemetry import TelemetryRecorder
from workitem_agent.witypes import resolve_prompt
from workitem_agent.witypes.spec import WorkItemTypeSpec

# Code fence pattern reused from extractor
_FENCE_RE = re.compile(r"^```[a-z]*\n?(.*?)\n?```$", re.DOTALL)


def _check_description_quality(
    description: str,
    *,
    spec: WorkItemTypeSpec,
    model: str,
    api_key: str,
    prompt_name: str,
    attempt: int,
    recorder: TelemetryRecorder,
) -> DescriptionQualityResult:
    """Call the LLM to judge description completeness. See DESIGN §7.3.

    The prompt resolves type-local first, falling back to ``common/``. What
    "complete" means is not universal — a defect report and a piece of planned
    work are judged on different aspects — so the aspect vocabulary has to be
    per-type data like every other prompt.
    """
    template = resolve_prompt(spec, prompt_name)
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
    tcfg: ResolvedTypeConfig,
    api_key: str,
    attempt: int = 1,
    recorder: TelemetryRecorder,
) -> ValidationResult:
    """Run every rule the type's spec declares. See DESIGN §§7.2-7.4.

    Within a field, the first rule that produces an *error* stops the rest of
    that field's rules. A title that is three characters long has nothing useful
    to say about its subtype tag, and piling derived complaints into the retry
    feedback makes the model fix the wrong thing. Warnings never stop anything.
    """
    errors: list[FieldError] = []
    warnings: list[FieldError] = []
    # Warnings raised by the judge itself, appended after the loop so they keep
    # the pre-3B ordering (field warnings first, degradation notice last).
    judge_warnings: list[FieldError] = []
    # Both are re-pointed when the loop reaches the field carrying the rule, so
    # the judge reports against the right field and uses the type's own prompt.
    judged_field = tcfg.spec.narrative_field
    quality_prompt = "description_quality"

    ts_start = datetime.now(tz=UTC).isoformat(timespec="milliseconds")

    def judge(description: str) -> DescriptionQualityResult:
        """Injected into RuleContext so the rule layer never imports anthropic.

        A transient LLM failure degrades to a warning rather than blocking the
        submission — the judge is an opinion, not a gate.
        """
        try:
            return _check_description_quality(
                description,
                spec=tcfg.spec,
                model=tcfg.llm.description_quality_model,
                api_key=api_key,
                prompt_name=quality_prompt,
                attempt=attempt,
                recorder=recorder,
            )
        except LLMError:
            judge_warnings.append(
                FieldError(
                    field=judged_field,
                    message=(
                        "Could not run description quality check (LLM error). "
                        "Proceeding without quality judgment."
                    ),
                )
            )
            return DescriptionQualityResult()

    ctx = RuleContext(
        spec=tcfg.spec,
        title_prepend=tcfg.title.prepend,
        require_subtype_tag=tcfg.title.require_subtype_tag,
        quality_judge=judge,
    )

    for spec_field in tcfg.spec.fields:
        value = draft.get(spec_field.name)
        for rule in spec_field.rules:
            if rule.rule == "llm_description_quality":
                judged_field = spec_field.name
                quality_prompt = rule.prompt
            findings = RULE_FNS[rule.rule](value, spec_field, rule, ctx)
            if not findings:
                continue
            bucket = errors if rule.severity == "error" else warnings
            bucket.extend(
                FieldError(field=spec_field.name, message=message, suggestion=suggestion)
                for message, suggestion in findings
            )
            if rule.severity == "error":
                break

    warnings.extend(judge_warnings)

    ts_end = datetime.now(tz=UTC).isoformat(timespec="milliseconds")
    recorder.record(
        "validate",
        outcome="ok" if not errors else "failed",
        attempt=attempt,
        ts_start=ts_start,
        ts_end=ts_end,
    )

    return ValidationResult(ok=len(errors) == 0, errors=errors, warnings=warnings)
