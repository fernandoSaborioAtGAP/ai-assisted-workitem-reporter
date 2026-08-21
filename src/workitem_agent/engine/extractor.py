"""LLM-based field extractor.

Type-blind: everything that varies between work item types — which fields exist,
what the tool schema looks like, which prompt partials describe them — arrives as
a ``WorkItemTypeSpec`` argument.

See DESIGN §3.4.
"""

from __future__ import annotations

import re

import anthropic
from anthropic.types import ToolParam

from workitem_agent.errors import (
    ConfigError,
    IncompleteExtractionError,
    LLMError,
    _extract_llm_message,
)
from workitem_agent.models import Draft, Relation
from workitem_agent.witypes import resolve_prompt
from workitem_agent.witypes.spec import WorkItemTypeSpec

# Default output-token budget for the extractor, overridable via
# LlmConfig.extractor_max_tokens. A full work item (HTML description + embedded
# evidence excerpts + list fields + tags) can be large; too low a cap truncates
# the reply and yields a partially-parsed tool input (missing fields).
# The reply is streamed so a large cap won't hit SDK HTTP timeouts. See DESIGN §3.4.
_MAX_TOKENS = 16384

#: JSON-schema fragment per FieldSpec.kind.
_KIND_SCHEMA: dict[str, dict[str, object]] = {
    "string": {"type": "string"},
    "html": {"type": "string"},
    "string_list": {"type": "array", "items": {"type": "string"}},
    "int": {"type": "integer"},
}

#: Placeholders filled after the unresolved-token guard runs, because both inject
#: free text (model findings, user evidence) that may legitimately contain braces.
_DEFERRED_PLACEHOLDERS = ("findings", "input")

_PLACEHOLDER_RE = re.compile(r"\{([a-z_][a-z0-9_]*)\}")


# ── tool schema ───────────────────────────────────────────────────────────────


def build_extract_tool(spec: WorkItemTypeSpec) -> ToolParam:
    """Build the Anthropic tool definition that forces structured output.

    Using tool_use guarantees the API serialises string values correctly (all
    double-quote characters inside values are escaped), eliminating the class of
    "unescaped quotes in HTML content" JSON parse failures.

    ``required`` lists only fields the spec marks required, so an optional field
    may be omitted by the model rather than costing a retry.
    """
    properties: dict[str, object] = {}
    for spec_field in spec.extract_fields():
        schema = dict(_KIND_SCHEMA[spec_field.kind])
        if spec_field.llm_description:
            schema["description"] = spec.render(spec_field.llm_description)
        properties[spec_field.name] = schema
    return {
        "name": f"extract_{spec.slug}",
        "description": f"Return the extracted {spec.label} fields.",
        "input_schema": {
            "type": "object",
            "properties": properties,
            "required": [f.name for f in spec.extract_fields() if f.required],
        },
    }


# ── prompt composition ────────────────────────────────────────────────────────


def _subtype_note(require: bool, examples: list[str]) -> str:
    """The Context-section line telling the model to open the title with a `[Tag]`.

    The tag is free-form — no rule validates which one the model picks — so this
    note is the only thing steering the choice, which makes the wording
    load-bearing in both directions. A lone hardcoded example becomes the tag the
    model reaches for on anything it cannot place; wording that pushes too hard
    the other way makes it invent a new tag even when a project tag fits exactly.
    Hence: categorise from the input, prefer the configured vocabulary when one
    of it fits, coin a tag only when none does. An empty ``examples`` keeps the
    first sentence and drops the vocabulary.
    """
    if not require:
        return ""
    note = (
        "- The title must start with a subtype tag in square brackets, "
        "followed by a short description.\n"
        "- Pick the tag that names THIS issue's category, judged from the input "
        "itself — not from the shape or length of the evidence."
    )
    if examples:
        rendered = ", ".join(f'"[{example}]"' for example in examples)
        note += (
            "\n- Prefer one of the categories this project already uses when it "
            f"genuinely fits: {rendered}. Coin a different short tag only when "
            "none of them describes the issue."
        )
    return note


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


def compose_extract_prompt(
    spec: WorkItemTypeSpec,
    *,
    area_path: str,
    iteration_path: str,
    require_subtype_tag: bool,
    subtype_examples: list[str] | None = None,
    infer_tags: bool,
    input_text: str,
    feedback: str | None = None,
) -> str:
    """Assemble the extractor prompt from the type's prompt partials.

    One shell, one type preamble, one partial per extracted field — resolved
    type-local first and falling back to ``witypes/common/prompts/``. Field-rule
    order is the spec's field order, so ordering is data-driven too.
    """
    field_rules = "\n\n".join(
        resolve_prompt(spec, f"field_{f.resolved_prompt_key()}").strip()
        for f in spec.extract_fields()
    )
    retry_block = (
        resolve_prompt(spec, "retry_preamble").strip() + "\n\n" if feedback is not None else ""
    )
    prompt = (
        resolve_prompt(spec, "extract_shell")
        .replace("{type_block}", resolve_prompt(spec, "type").strip())
        .replace("{retry_block}", retry_block)
        .replace("{field_rules}", field_rules)
        .replace("{area_path}", area_path)
        .replace("{iteration_path}", iteration_path)
        .replace("{subtype_note}", _subtype_note(require_subtype_tag, subtype_examples or []))
        .replace("{tags_note}", _tags_note(infer_tags))
    )
    _assert_no_unresolved_placeholders(prompt, spec)
    return prompt.replace("{findings}", feedback or "").replace("{input}", input_text)


def _assert_no_unresolved_placeholders(prompt: str, spec: WorkItemTypeSpec) -> None:
    """Fail loudly on a typo'd or forgotten placeholder rather than shipping it.

    Without this a mis-spelled ``{iteraton_path}`` reaches the model verbatim and
    the only symptom is a subtly worse extraction. Across a dozen partials that
    risk multiplies.
    """
    unresolved = sorted(
        set(_PLACEHOLDER_RE.findall(prompt)) - set(_DEFERRED_PLACEHOLDERS),
    )
    if unresolved:
        raise ConfigError(
            f"Unresolved placeholder(s) in the '{spec.slug}' extractor prompt: "
            f"{', '.join('{' + name + '}' for name in unresolved)}. "
            "Check the prompt partials under witypes/ for a typo."
        )


# ── response handling ─────────────────────────────────────────────────────────


def _data_from_tool_response(response: object, spec: WorkItemTypeSpec) -> dict[str, object]:
    """Extract and validate the tool_use input from an Anthropic response.

    Raises LLMError if the first content block is not a tool_use, and
    IncompleteExtractionError (carrying the truncated flag) if any required
    field is missing — most often because the reply hit the output-token limit.
    """
    first_block = response.content[0]  # type: ignore[attr-defined]
    if not hasattr(first_block, "input"):
        raise LLMError(f"Unexpected content block type: {type(first_block).__name__}")

    data: dict[str, object] = first_block.input
    missing = spec.extract_required_keys() - data.keys()
    if missing:
        present = [f.name for f in spec.extract_fields() if f.name in data]
        raise IncompleteExtractionError(
            missing=missing,
            present=present,
            truncated=getattr(response, "stop_reason", None) == "max_tokens",
        )
    return data


def _coerce(value: object, kind: str) -> str | int | list[str]:
    if kind == "string_list":
        return [str(item).strip() for item in value] if isinstance(value, list) else []
    if kind == "int":
        return value if isinstance(value, int) else 0
    return str(value).strip() if value is not None else ""


def _build_draft(
    data: dict[str, object],
    *,
    spec: WorkItemTypeSpec,
    area_path: str,
    iteration_path: str,
    relations: list[Relation],
) -> Draft:
    """Turn the tool response into a Draft, routing each field by the spec.

    A field whose name is a universal ``Draft`` attribute lands there; everything
    else goes into ``extras``.
    """
    payload: dict[str, object] = {
        "work_item_type": spec.slug,
        "area_path": area_path,
        "iteration_path": iteration_path,
        "relations": relations,
    }
    extras: dict[str, str | int | list[str]] = {}
    for spec_field in spec.extract_fields():
        value = _coerce(data.get(spec_field.name), spec_field.kind)
        if spec_field.name in Draft.model_fields:
            payload[spec_field.name] = value
        else:
            extras[spec_field.name] = value
    payload["extras"] = extras
    return Draft.model_validate(payload)


# ── entry point ───────────────────────────────────────────────────────────────


def extract(
    text_content: list[str],
    *,
    spec: WorkItemTypeSpec,
    llm_model: str,
    api_key: str,
    area_path: str,
    iteration_path: str,
    relations: list[Relation] | None = None,
    require_subtype_tag: bool = False,
    subtype_examples: list[str] | None = None,
    infer_tags: bool = False,
    max_tokens: int = _MAX_TOKENS,
    feedback: str | None = None,
) -> tuple[Draft, int, int]:
    """Extract the type's fields from freeform text using the Anthropic API.

    Passing ``feedback`` makes this a re-extraction: the retry preamble is
    prepended and the findings are injected, so the model is told what the
    previous attempt got wrong.

    Returns (draft, tokens_in, tokens_out). The draft title does NOT include
    the prepend — core.draft() applies it after extraction.
    """
    prompt = compose_extract_prompt(
        spec,
        area_path=area_path,
        iteration_path=iteration_path,
        require_subtype_tag=require_subtype_tag,
        subtype_examples=subtype_examples,
        infer_tags=infer_tags,
        input_text="\n\n---\n\n".join(text_content),
        feedback=feedback,
    )
    tool = build_extract_tool(spec)

    client = anthropic.Anthropic(api_key=api_key)
    try:
        with client.messages.stream(
            model=llm_model,
            max_tokens=max_tokens,
            tools=[tool],
            tool_choice={"type": "tool", "name": tool["name"]},
            messages=[{"role": "user", "content": prompt}],
        ) as stream:
            response = stream.get_final_message()
    except anthropic.APIError as exc:
        raise LLMError(
            _extract_llm_message(exc, context="retry" if feedback is not None else "")
        ) from exc

    data = _data_from_tool_response(response, spec)
    draft = _build_draft(
        data,
        spec=spec,
        area_path=area_path,
        iteration_path=iteration_path,
        relations=relations or [],
    )
    return draft, response.usage.input_tokens, response.usage.output_tokens
