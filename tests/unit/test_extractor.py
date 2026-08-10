"""Unit tests for the type-blind extractor: tool schema, tool response, streaming.

Prompt composition has its own module, ``test_prompt_composition.py``.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from workitem_agent.engine import extractor
from workitem_agent.engine.extractor import (
    _data_from_tool_response,
    _tags_note,
    build_extract_tool,
)
from workitem_agent.errors import IncompleteExtractionError, LLMError
from workitem_agent.witypes import available_types, load_spec

PBI = load_spec("product_backlog_item")
FROZEN_TOOL = json.loads(
    (Path(__file__).parent.parent / "fixtures" / "prompts" / "frozen_tool_schema.json").read_text(
        encoding="utf-8"
    )
)


class _Block:
    """Minimal stand-in for a tool_use content block (has .input)."""

    def __init__(self, data: dict[str, object]) -> None:
        self.input = data


class _TextBlock:
    """Content block without .input (e.g. a plain text block)."""


class _Response:
    def __init__(self, block: object, stop_reason: str) -> None:
        self.content = [block]
        self.stop_reason = stop_reason


_VALID_PAYLOAD = {
    "title": "Login page crashes on empty password",
    "description": "<p>Submitting an empty password causes a 500 error.</p>",
    "acceptance_criteria": ["Given empty password, when submitted, then error message shown"],
    "tags": ["login", "crash"],
}


# ── build_extract_tool ────────────────────────────────────────────────────────


def test_tool_schema_matches_the_frozen_one_except_optional_tags():
    """The spec-built PBI schema reproduces the hand-written one it replaced.

    The single intended difference: ``tags`` is ``required = false`` in the spec,
    so the model may omit the key instead of costing a retry. ``_build_draft``
    already defaulted an absent ``tags`` to ``[]``, so no draft changes.
    """
    tool = build_extract_tool(PBI)
    assert tool["description"] == FROZEN_TOOL["description"]
    assert tool["input_schema"]["properties"] == FROZEN_TOOL["input_schema"]["properties"]
    assert tool["input_schema"]["required"] == [
        k for k in FROZEN_TOOL["input_schema"]["required"] if k != "tags"
    ]


def test_tool_name_is_derived_from_the_slug():
    assert build_extract_tool(PBI)["name"] == "extract_product_backlog_item"


@pytest.mark.parametrize("slug", available_types())
def test_tool_schema_covers_exactly_the_specs_extracted_fields(slug: str):
    spec = load_spec(slug)
    tool = build_extract_tool(spec)
    assert list(tool["input_schema"]["properties"]) == [f.name for f in spec.extract_fields()]
    assert set(tool["input_schema"]["required"]) == spec.extract_required_keys()


@pytest.mark.parametrize("slug", available_types())
def test_list_fields_become_string_arrays(slug: str):
    spec = load_spec(slug)
    properties = build_extract_tool(spec)["input_schema"]["properties"]
    for spec_field in spec.extract_fields():
        expected = (
            {"type": "array", "items": {"type": "string"}}
            if spec_field.is_list()
            else {"type": "string"}
        )
        if spec_field.kind != "int":
            assert properties[spec_field.name] == expected, spec_field.name


# ── _data_from_tool_response (tool_use path) ──────────────────────────────────


def test_tool_response_complete_returns_data():
    resp = _Response(_Block(dict(_VALID_PAYLOAD)), stop_reason="end_turn")
    data = _data_from_tool_response(resp, PBI)
    assert data["title"] == _VALID_PAYLOAD["title"]


def test_tool_response_truncated_raises_incomplete_truncated():
    # Reply cut off at the token limit — only the first field survived.
    resp = _Response(_Block({"title": "Partial title"}), stop_reason="max_tokens")
    with pytest.raises(IncompleteExtractionError) as exc_info:
        _data_from_tool_response(resp, PBI)
    exc = exc_info.value
    assert exc.truncated is True
    # `tags` is optional in the spec, so its absence is not a shortfall.
    assert exc.missing == {"description", "acceptance_criteria"}
    assert exc.present == ["title"]
    # IncompleteExtractionError is a LLMError subclass (existing handlers still catch it).
    assert isinstance(exc, LLMError)


def test_tool_response_missing_optional_field_is_accepted():
    """An omitted optional field no longer burns a retry."""
    resp = _Response(
        _Block({"title": "T", "description": "D", "acceptance_criteria": ["AC"]}),
        stop_reason="end_turn",
    )
    assert _data_from_tool_response(resp, PBI)["title"] == "T"


def test_tool_response_missing_keys_not_truncated():
    resp = _Response(
        _Block({"title": "T", "description": "D", "tags": []}),
        stop_reason="end_turn",
    )
    with pytest.raises(IncompleteExtractionError) as exc_info:
        _data_from_tool_response(resp, PBI)
    exc = exc_info.value
    assert exc.truncated is False
    assert exc.missing == {"acceptance_criteria"}


def test_tool_response_non_tool_block_raises_llmerror():
    resp = _Response(_TextBlock(), stop_reason="end_turn")
    with pytest.raises(LLMError, match="Unexpected content block type"):
        _data_from_tool_response(resp, PBI)


# ── _build_draft routes fields by the spec ───────────────────────────────────


def test_build_draft_puts_universals_on_the_model_and_the_rest_in_extras():
    draft = extractor._build_draft(
        dict(_VALID_PAYLOAD),
        spec=PBI,
        area_path="Proj\\Area",
        iteration_path="Proj",
        relations=[],
    )
    assert draft.work_item_type == "product_backlog_item"
    assert draft.title == _VALID_PAYLOAD["title"]
    assert draft.tags == ["login", "crash"]
    assert draft.extras == {"acceptance_criteria": _VALID_PAYLOAD["acceptance_criteria"]}
    # The computed mirror keeps the pre-3A JSON shape for callers.
    assert draft.acceptance_criteria == _VALID_PAYLOAD["acceptance_criteria"]


def test_build_draft_defaults_an_absent_optional_list_to_empty():
    payload = {k: v for k, v in _VALID_PAYLOAD.items() if k != "tags"}
    draft = extractor._build_draft(
        payload, spec=PBI, area_path="A", iteration_path="I", relations=[]
    )
    assert draft.tags == []


def test_build_draft_strips_whitespace():
    payload = {**_VALID_PAYLOAD, "title": "  padded  ", "acceptance_criteria": ["  item  "]}
    draft = extractor._build_draft(
        payload, spec=PBI, area_path="A", iteration_path="I", relations=[]
    )
    assert draft.title == "padded"
    assert draft.acceptance_criteria == ["item"]


# ── tags note ─────────────────────────────────────────────────────────────────


def test_tags_note_infer_false_requires_explicit():
    note = _tags_note(infer=False)
    assert "explicitly stated" in note
    assert "not" in note.lower()


def test_tags_note_infer_true_allows_inference():
    note = _tags_note(infer=True)
    assert "clearly implied" in note


# ── extract() streaming + configurable budget ────────────────────────────────


class _Usage:
    def __init__(self, tokens_in: int, tokens_out: int) -> None:
        self.input_tokens = tokens_in
        self.output_tokens = tokens_out


class _StreamCtx:
    """Stand-in for the client.messages.stream() context manager."""

    def __init__(self, response: object) -> None:
        self._response = response

    def __enter__(self) -> "_StreamCtx":
        return self

    def __exit__(self, *exc: object) -> bool:
        return False

    def get_final_message(self) -> object:
        return self._response


def _fake_client(response: object, captured: dict[str, object]) -> MagicMock:
    def _stream(**kwargs: object) -> _StreamCtx:
        captured.update(kwargs)
        return _StreamCtx(response)

    client = MagicMock()
    client.messages.stream.side_effect = _stream
    return client


def test_extract_streams_and_threads_max_tokens():
    response = _Response(_Block(dict(_VALID_PAYLOAD)), stop_reason="end_turn")
    response.usage = _Usage(100, 50)  # type: ignore[attr-defined]
    captured: dict[str, object] = {}

    with patch("anthropic.Anthropic", return_value=_fake_client(response, captured)):
        draft, tok_in, tok_out = extractor.extract(
            ["# file: report.md\nSomething is broken."],
            spec=PBI,
            llm_model="claude-sonnet-4-6",
            api_key="sk-test",
            area_path="Proj\\Area",
            iteration_path="Proj",
            max_tokens=32000,
        )

    assert draft.title == _VALID_PAYLOAD["title"]
    assert (tok_in, tok_out) == (100, 50)
    # Reply is streamed (not messages.create) with the configured budget.
    assert captured["max_tokens"] == 32000
    assert captured["tool_choice"] == {"type": "tool", "name": "extract_product_backlog_item"}


def test_extract_default_max_tokens():
    response = _Response(_Block(dict(_VALID_PAYLOAD)), stop_reason="end_turn")
    response.usage = _Usage(1, 1)  # type: ignore[attr-defined]
    captured: dict[str, object] = {}

    with patch("anthropic.Anthropic", return_value=_fake_client(response, captured)):
        extractor.extract(
            ["# file: report.md\nSomething is broken."],
            spec=PBI,
            llm_model="claude-sonnet-4-6",
            api_key="sk-test",
            area_path="Proj\\Area",
            iteration_path="Proj",
        )

    assert captured["max_tokens"] == extractor._MAX_TOKENS == 16384


def test_extract_without_feedback_sends_the_initial_prompt():
    response = _Response(_Block(dict(_VALID_PAYLOAD)), stop_reason="end_turn")
    response.usage = _Usage(1, 1)  # type: ignore[attr-defined]
    captured: dict[str, object] = {}

    with patch("anthropic.Anthropic", return_value=_fake_client(response, captured)):
        extractor.extract(
            ["evidence"],
            spec=PBI,
            llm_model="m",
            api_key="sk-test",
            area_path="A",
            iteration_path="I",
        )

    prompt = captured["messages"][0]["content"]  # type: ignore[index]
    assert "A previous extraction attempt was rejected" not in prompt


def test_extract_with_feedback_sends_the_retry_prompt():
    response = _Response(_Block(dict(_VALID_PAYLOAD)), stop_reason="end_turn")
    response.usage = _Usage(1, 1)  # type: ignore[attr-defined]
    captured: dict[str, object] = {}

    with patch("anthropic.Anthropic", return_value=_fake_client(response, captured)):
        extractor.extract(
            ["evidence"],
            spec=PBI,
            llm_model="m",
            api_key="sk-test",
            area_path="A",
            iteration_path="I",
            feedback="1. [field: title] too short",
        )

    prompt = captured["messages"][0]["content"]  # type: ignore[index]
    assert "A previous extraction attempt was rejected" in prompt
    assert "1. [field: title] too short" in prompt
