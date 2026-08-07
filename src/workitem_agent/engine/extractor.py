"""LLM-based field extractor.

See DESIGN §3.4.
"""

from __future__ import annotations

import json
import re

import anthropic
from anthropic.types import ToolParam

from workitem_agent.errors import IncompleteExtractionError, LLMError, _extract_llm_message
from workitem_agent.models import Draft, Relation
from workitem_agent.prompts import load_prompt

_REQUIRED_KEYS = {"title", "description", "acceptance_criteria", "tags"}
# Default output-token budget for the extractor, overridable via
# LlmConfig.extractor_max_tokens. A full PBI (HTML description + embedded
# evidence excerpts + acceptance criteria + tags) can be large; too low a cap
# truncates the reply and yields a partially-parsed tool input (missing fields).
# The reply is streamed so a large cap won't hit SDK HTTP timeouts. See DESIGN §3.4.
_MAX_TOKENS = 16384
# Strip leading/trailing ```json ... ``` fences the model sometimes emits.
_FENCE_RE = re.compile(r"^```[a-z]*\n?(.*?)\n?```$", re.DOTALL)

# Tool definition used to force structured JSON output from the Anthropic API.
# Using tool_use guarantees the API serialises string values correctly (all
# double-quote characters inside values are escaped), eliminating the class of
# "unescaped quotes in HTML content" JSON parse failures.
_PBI_TOOL: ToolParam = {
    "name": "extract_pbi",
    "description": "Return the extracted PBI fields.",
    "input_schema": {
        "type": "object",
        "properties": {
            "title": {"type": "string"},
            "description": {"type": "string"},
            "acceptance_criteria": {"type": "array", "items": {"type": "string"}},
            "tags": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["title", "description", "acceptance_criteria", "tags"],
    },
}


def _subtype_note(require: bool) -> str:
    if require:
        return (
            "- The title must start with a subtype tag in square brackets, "
            'e.g. "[Zero Stubs]" or "[Performance]", followed by a short description.'
        )
    return ""


def _tags_note(infer: bool) -> str:
    if infer:
        return (
            "- Include only tags that are clearly implied by the input "
            "(e.g. a subsystem name, a work category).\n"
            "- Empty list `[]` if no tags are obvious."
        )
    return (
        "- Only include tags that are **explicitly stated** in the input "
        '(e.g. the user writes "Tags: bug, sprint 3" or the document has a "Tags:" field).\n'
        "- Do **not** infer or guess tags from context, subsystem names, work categories, "
        "or any other implicit signal.\n"
        "- Return `[]` unless the input explicitly specifies tags."
    )


def _extract_json_object(text: str) -> str | None:
    """Find the first complete top-level JSON object in text via brace-depth tracking.

    Handles nested objects/arrays and escaped quotes inside strings correctly.
    Returns the substring from the opening to the matching closing brace, or None.
    """
    start = text.find("{")
    if start == -1:
        return None
    depth = 0
    in_string = False
    escape_next = False
    for i, ch in enumerate(text[start:], start):
        if escape_next:
            escape_next = False
            continue
        if ch == "\\" and in_string:
            escape_next = True
            continue
        if ch == '"':
            in_string = not in_string
            continue
        if in_string:
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start : i + 1]
    return None


def _validate_keys(data: dict[str, object], error_prefix: str) -> None:
    missing = _REQUIRED_KEYS - data.keys()
    if missing:
        raise LLMError(f"{error_prefix} response missing keys: {missing}")


def _data_from_tool_response(response: object) -> dict[str, object]:
    """Extract and validate the tool_use input from an Anthropic response.

    Raises LLMError if the first content block is not a tool_use, and
    IncompleteExtractionError (carrying the truncated flag) if any required
    field is missing — most often because the reply hit the output-token limit.
    """
    first_block = response.content[0]  # type: ignore[attr-defined]
    if not hasattr(first_block, "input"):
        raise LLMError(f"Unexpected content block type: {type(first_block).__name__}")

    data: dict[str, object] = first_block.input
    missing = _REQUIRED_KEYS - data.keys()
    if missing:
        present = [k for k in ("title", "description", "acceptance_criteria", "tags") if k in data]
        raise IncompleteExtractionError(
            missing=missing,
            present=present,
            truncated=getattr(response, "stop_reason", None) == "max_tokens",
        )
    return data


def _parse_response(raw: str, error_prefix: str) -> dict[str, object]:
    """Parse LLM text response into a validated JSON dict."""
    fence_match = _FENCE_RE.match(raw)
    if fence_match:
        raw = fence_match.group(1).strip()

    try:
        data: dict[str, object] = json.loads(raw)
    except json.JSONDecodeError as first_exc:
        # LLM added preamble text before the JSON — try to extract the embedded object.
        candidate = _extract_json_object(raw)
        if candidate:
            try:
                data = json.loads(candidate)
            except json.JSONDecodeError as exc:
                raise LLMError(
                    f"{error_prefix} returned non-JSON output: {exc}\n"
                    f"LLM raw output (excerpt):\n{raw[:500]}"
                ) from exc
        else:
            raise LLMError(
                f"{error_prefix} returned non-JSON output: {first_exc}\n"
                f"LLM raw output (excerpt):\n{raw[:500]}"
            ) from first_exc

    _validate_keys(data, error_prefix)
    return data


def _build_draft(
    data: dict[str, object],
    *,
    area_path: str,
    iteration_path: str,
    relations: list[Relation],
) -> Draft:
    raw_ac = data.get("acceptance_criteria", [])
    raw_tags = data.get("tags", [])
    criteria = [str(c).strip() for c in (raw_ac if isinstance(raw_ac, list) else [])]
    tags = [str(t).strip() for t in (raw_tags if isinstance(raw_tags, list) else [])]
    return Draft(
        title=str(data["title"]).strip(),
        description=str(data["description"]).strip(),
        acceptance_criteria=criteria,
        tags=tags,
        area_path=area_path,
        iteration_path=iteration_path,
        relations=relations,
    )


def extract(
    text_content: list[str],
    *,
    llm_model: str,
    api_key: str,
    area_path: str,
    iteration_path: str,
    relations: list[Relation] | None = None,
    require_subtype_tag: bool = False,
    infer_tags: bool = False,
    max_tokens: int = _MAX_TOKENS,
) -> tuple[Draft, int, int]:
    """Extract PBI fields from freeform text using the Anthropic API.

    Returns (draft, tokens_in, tokens_out). The draft title does NOT include
    the prepend — core.draft() applies it after extraction.
    """
    template = load_prompt("extract")
    combined_input = "\n\n---\n\n".join(text_content)
    prompt = (
        template.replace("{area_path}", area_path)
        .replace("{iteration_path}", iteration_path)
        .replace("{subtype_note}", _subtype_note(require_subtype_tag))
        .replace("{tags_note}", _tags_note(infer_tags))
        .replace("{input}", combined_input)
    )

    client = anthropic.Anthropic(api_key=api_key)
    try:
        with client.messages.stream(
            model=llm_model,
            max_tokens=max_tokens,
            tools=[_PBI_TOOL],
            tool_choice={"type": "tool", "name": "extract_pbi"},
            messages=[{"role": "user", "content": prompt}],
        ) as stream:
            response = stream.get_final_message()
    except anthropic.APIError as exc:
        raise LLMError(_extract_llm_message(exc)) from exc

    data = _data_from_tool_response(response)
    draft = _build_draft(
        data,
        area_path=area_path,
        iteration_path=iteration_path,
        relations=relations or [],
    )
    return draft, response.usage.input_tokens, response.usage.output_tokens


def extract_with_feedback(
    text_content: list[str],
    feedback: str,
    *,
    llm_model: str,
    api_key: str,
    area_path: str,
    iteration_path: str,
    relations: list[Relation] | None = None,
    require_subtype_tag: bool = False,
    infer_tags: bool = False,
    max_tokens: int = _MAX_TOKENS,
) -> tuple[Draft, int, int]:
    """Re-extract PBI fields with linter/validator findings injected as feedback.

    Returns (draft, tokens_in, tokens_out).
    """
    template = load_prompt("extract_retry")
    combined_input = "\n\n---\n\n".join(text_content)
    prompt = (
        template.replace("{area_path}", area_path)
        .replace("{iteration_path}", iteration_path)
        .replace("{subtype_note}", _subtype_note(require_subtype_tag))
        .replace("{tags_note}", _tags_note(infer_tags))
        .replace("{findings}", feedback)
        .replace("{input}", combined_input)
    )

    client = anthropic.Anthropic(api_key=api_key)
    try:
        with client.messages.stream(
            model=llm_model,
            max_tokens=max_tokens,
            tools=[_PBI_TOOL],
            tool_choice={"type": "tool", "name": "extract_pbi"},
            messages=[{"role": "user", "content": prompt}],
        ) as stream:
            response = stream.get_final_message()
    except anthropic.APIError as exc:
        raise LLMError(_extract_llm_message(exc, context="retry")) from exc

    data = _data_from_tool_response(response)
    draft = _build_draft(
        data,
        area_path=area_path,
        iteration_path=iteration_path,
        relations=relations or [],
    )
    return draft, response.usage.input_tokens, response.usage.output_tokens
