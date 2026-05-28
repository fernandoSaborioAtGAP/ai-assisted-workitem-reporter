"""LLM-based field extractor.

Phase 2 implements extract() using the Anthropic sync client.
extract_with_feedback() is implemented in Phase 3.
See DESIGN §3.4.
"""

from __future__ import annotations

import json
import re

import anthropic

from pbi_agent.errors import LLMError
from pbi_agent.models import Draft
from pbi_agent.prompts import load_prompt

_REQUIRED_KEYS = {"title", "description", "acceptance_criteria", "tags"}
# Strip leading/trailing ```json ... ``` fences the model sometimes emits.
_FENCE_RE = re.compile(r"^```[a-z]*\n?(.*?)\n?```$", re.DOTALL)


def extract(
    text_content: list[str],
    *,
    llm_model: str,
    api_key: str,
    area_path: str,
    iteration_path: str,
    parent_id: int | None = None,
    related_ids: list[int] | None = None,
    require_subtype_tag: bool = False,
) -> tuple[Draft, int, int]:
    """Extract PBI fields from freeform text using the Anthropic API.

    Returns (draft, tokens_in, tokens_out). The draft title does NOT include
    the prepend — core.draft() applies it after extraction.
    """
    template = load_prompt("extract")

    subtype_note = (
        "- The title must start with a subtype tag in square brackets, "
        'e.g. "[Zero Stubs]" or "[Performance]", followed by a short description.'
        if require_subtype_tag
        else ""
    )

    combined_input = "\n\n---\n\n".join(text_content)

    prompt = (
        template.replace("{area_path}", area_path)
        .replace("{iteration_path}", iteration_path)
        .replace("{subtype_note}", subtype_note)
        .replace("{input}", combined_input)
    )

    client = anthropic.Anthropic(api_key=api_key)
    try:
        response = client.messages.create(
            model=llm_model,
            max_tokens=2048,
            messages=[{"role": "user", "content": prompt}],
        )
    except anthropic.APIError as exc:
        raise LLMError(f"Anthropic API error: {exc}") from exc

    first_block = response.content[0]
    if not hasattr(first_block, "text"):
        raise LLMError(f"Unexpected content block type: {type(first_block).__name__}")
    raw = first_block.text.strip()
    tokens_in: int = response.usage.input_tokens
    tokens_out: int = response.usage.output_tokens

    # Strip accidental code fences
    fence_match = _FENCE_RE.match(raw)
    if fence_match:
        raw = fence_match.group(1).strip()

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise LLMError(f"Extractor returned non-JSON output: {exc}\n---\n{raw[:500]}") from exc

    missing = _REQUIRED_KEYS - data.keys()
    if missing:
        raise LLMError(f"Extractor response missing keys: {missing}")

    draft = Draft(
        title=str(data["title"]).strip(),
        description=str(data["description"]).strip(),
        acceptance_criteria=[str(c).strip() for c in data.get("acceptance_criteria", [])],
        tags=[str(t).strip() for t in data.get("tags", [])],
        area_path=area_path,
        iteration_path=iteration_path,
        parent_id=parent_id,
        related_ids=related_ids or [],
    )

    return draft, tokens_in, tokens_out


def extract_with_feedback(text_content: list[str], feedback: str) -> Draft:
    """Re-extract with linter/validator findings injected as feedback. Phase 3."""
    raise NotImplementedError
