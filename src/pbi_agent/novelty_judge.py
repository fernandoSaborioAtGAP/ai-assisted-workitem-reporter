"""Novelty judge: LLM call deciding whether a new report adds information.

Implemented in Phase 6. See DESIGN §9.3.
"""

from __future__ import annotations

import json
import re

import anthropic

from pbi_agent.errors import LLMError, _extract_llm_message
from pbi_agent.prompts import load_prompt
from pbi_agent.telemetry import TelemetryRecorder

_FENCE_RE = re.compile(r"^```[a-z]*\n?(.*?)\n?```$", re.DOTALL)


def _parse_judgment(raw: str) -> tuple[bool, str | None]:
    """Parse the LLM response into (adds_new_info, new_info_summary)."""
    fence_match = _FENCE_RE.match(raw)
    if fence_match:
        raw = fence_match.group(1).strip()

    # Try to extract a JSON object if there is preamble text.
    start = raw.find("{")
    if start > 0:
        raw = raw[start:]
    end = raw.rfind("}")
    if end != -1 and end < len(raw) - 1:
        raw = raw[: end + 1]

    try:
        data: dict[str, object] = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise LLMError(
            f"Novelty judge returned non-JSON output: {exc}\nExcerpt: {raw[:300]}"
        ) from exc

    if "adds_new_info" not in data:
        raise LLMError(f"Novelty judge response missing 'adds_new_info': {data}")

    adds_new_info = bool(data["adds_new_info"])
    summary_raw = data.get("new_info_summary")
    new_info_summary: str | None = str(summary_raw).strip() if summary_raw else None
    return adds_new_info, new_info_summary


def judge_novelty(
    existing_pbi: dict[str, object],
    new_report: dict[str, object],
    *,
    llm_model: str,
    api_key: str,
    recorder: TelemetryRecorder,
) -> tuple[bool, str | None]:
    """Determine if new_report adds information not present in existing_pbi.

    Args:
        existing_pbi: Full ADO work item dict (with "fields" sub-dict).
        new_report: Dict with "title" and "description" keys.
        llm_model: Anthropic model ID to use.
        api_key: Anthropic API key.
        recorder: Telemetry recorder for token accounting.

    Returns:
        (adds_new_info, new_info_summary) — summary is None when adds_new_info is False.

    Raises:
        LLMError: On API error or unparseable response.
    """
    fields: dict[str, object] = {}
    if isinstance(existing_pbi.get("fields"), dict):
        fields = existing_pbi["fields"]  # type: ignore[assignment]

    existing_title = str(fields.get("System.Title", "")).strip()
    existing_description = str(fields.get("System.Description", "")).strip()
    existing_discussion = str(fields.get("System.History", "")).strip()

    new_title = str(new_report.get("title", "")).strip()
    new_description = str(new_report.get("description", "")).strip()

    template = load_prompt("novelty_judge")
    prompt = (
        template.replace("{existing_title}", existing_title)
        .replace("{existing_description}", existing_description)
        .replace("{existing_discussion}", existing_discussion)
        .replace("{new_title}", new_title)
        .replace("{new_description}", new_description)
    )

    client = anthropic.Anthropic(api_key=api_key)
    try:
        response = client.messages.create(
            model=llm_model,
            max_tokens=512,
            messages=[{"role": "user", "content": prompt}],
        )
    except anthropic.APIError as exc:
        raise LLMError(_extract_llm_message(exc, context="novelty judge")) from exc

    first_block = response.content[0]
    if not hasattr(first_block, "text"):
        raise LLMError(f"Unexpected content block type: {type(first_block).__name__}")

    tokens_in = response.usage.input_tokens
    tokens_out = response.usage.output_tokens
    recorder.record(
        "novelty_judge",
        outcome="ok",
        llm_model=llm_model,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
    )

    return _parse_judgment(first_block.text.strip())
