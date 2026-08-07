"""Unit tests for extractor._parse_response and its JSON-extraction fallback."""

import json
from unittest.mock import MagicMock, patch

import pytest

from workitem_agent.engine import extractor
from workitem_agent.engine.extractor import _data_from_tool_response, _parse_response, _tags_note
from workitem_agent.errors import IncompleteExtractionError, LLMError
from workitem_agent.prompts import load_prompt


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

_VALID_JSON = json.dumps(_VALID_PAYLOAD)


def test_clean_json():
    data = _parse_response(_VALID_JSON, "Extractor")
    assert data["title"] == _VALID_PAYLOAD["title"]
    assert data["description"] == _VALID_PAYLOAD["description"]


def test_fenced_json():
    fenced = f"```json\n{_VALID_JSON}\n```"
    data = _parse_response(fenced, "Extractor")
    assert data["title"] == _VALID_PAYLOAD["title"]


def test_preamble_then_json():
    preamble = (
        "I can see an image is referenced but I cannot view or process the actual image "
        "content from the placeholder text alone.\n\n"
        "Since I must not invent information not supported by the input, I will create a "
        "minimal but valid PBI based solely on what is inferable.\n\n"
    )
    raw = preamble + _VALID_JSON
    data = _parse_response(raw, "Extractor")
    assert data["title"] == _VALID_PAYLOAD["title"]
    assert data["acceptance_criteria"] == _VALID_PAYLOAD["acceptance_criteria"]


def test_preamble_with_nested_json():
    nested_payload = {
        "title": "Dashboard timeout on slow networks",
        "description": '<p>Error: <code>{"status": 504}</code> appears after 30s.</p>',
        "acceptance_criteria": [
            "Given slow network, when dashboard loads, then timeout message shown within 5s"
        ],
        "tags": ["dashboard", "network"],
    }
    raw = "Here is the extracted PBI:\n\n" + json.dumps(nested_payload)
    data = _parse_response(raw, "Extractor")
    assert data["title"] == nested_payload["title"]
    assert "504" in data["description"]


def test_no_json_at_all():
    with pytest.raises(LLMError, match="non-JSON output"):
        _parse_response("I am unable to extract a PBI from this input.", "Extractor")


def test_description_with_unescaped_quotes():
    # Regression: LLM emitting HTML with unescaped " chars inside a JSON string value.
    # _parse_response must raise rather than silently return garbage.
    # The real fix is tool_use (see extractor.py); this test guards the fallback path.
    bad_json = (
        '{"title": "T", '
        '"description": "<p>Use \\"Active\\" not "Active"</p>", '
        '"acceptance_criteria": ["AC"], "tags": []}'
    )
    with pytest.raises(LLMError, match="non-JSON output"):
        _parse_response(bad_json, "Extractor")


def test_missing_required_key():
    incomplete = json.dumps(
        {"title": "Something", "description": "Desc", "tags": []}
        # acceptance_criteria is missing
    )
    with pytest.raises(LLMError, match="missing keys"):
        _parse_response(incomplete, "Extractor")


# ── _data_from_tool_response (tool_use path) ──────────────────────────────────


def test_tool_response_complete_returns_data():
    resp = _Response(_Block(dict(_VALID_PAYLOAD)), stop_reason="end_turn")
    data = _data_from_tool_response(resp)
    assert data["title"] == _VALID_PAYLOAD["title"]


def test_tool_response_truncated_raises_incomplete_truncated():
    # Reply cut off at the token limit — only the first field survived.
    resp = _Response(_Block({"title": "Partial title"}), stop_reason="max_tokens")
    with pytest.raises(IncompleteExtractionError) as exc_info:
        _data_from_tool_response(resp)
    exc = exc_info.value
    assert exc.truncated is True
    assert exc.missing == {"description", "acceptance_criteria", "tags"}
    assert exc.present == ["title"]
    # IncompleteExtractionError is a LLMError subclass (existing handlers still catch it).
    assert isinstance(exc, LLMError)


def test_tool_response_missing_keys_not_truncated():
    resp = _Response(
        _Block({"title": "T", "description": "D", "tags": []}),
        stop_reason="end_turn",
    )
    with pytest.raises(IncompleteExtractionError) as exc_info:
        _data_from_tool_response(resp)
    exc = exc_info.value
    assert exc.truncated is False
    assert exc.missing == {"acceptance_criteria"}


def test_tool_response_non_tool_block_raises_llmerror():
    resp = _Response(_TextBlock(), stop_reason="end_turn")
    with pytest.raises(LLMError, match="Unexpected content block type"):
        _data_from_tool_response(resp)


def test_tags_note_infer_false_requires_explicit():
    note = _tags_note(infer=False)
    assert "explicitly stated" in note
    assert "not" in note.lower()


def test_tags_note_infer_true_allows_inference():
    note = _tags_note(infer=True)
    assert "clearly implied" in note


# ── prompt contract ──────────────────────────────────────────────────────────


def _description_block(prompt: str) -> str:
    """Slice out the **description** field-rule block of an extractor prompt."""
    start = prompt.index("**description**")
    return prompt[start : prompt.index("**acceptance_criteria**", start)]


def test_extract_prompts_require_plain_terms_opening():
    """Both extractor prompts must ask for the plain-terms opener (DESIGN §7.2)."""
    for name in ("extract", "extract_retry"):
        block = _description_block(load_prompt(name))
        assert "<h3>In plain terms</h3>" in block, name
        assert "layman terms" in block, name


def test_extract_prompts_share_identical_description_rules():
    """extract.md and extract_retry.md must not drift apart on description rules."""
    assert _description_block(load_prompt("extract")) == _description_block(
        load_prompt("extract_retry")
    )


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
    assert captured["tool_choice"] == {"type": "tool", "name": "extract_pbi"}


def test_extract_default_max_tokens():
    response = _Response(_Block(dict(_VALID_PAYLOAD)), stop_reason="end_turn")
    response.usage = _Usage(1, 1)  # type: ignore[attr-defined]
    captured: dict[str, object] = {}

    with patch("anthropic.Anthropic", return_value=_fake_client(response, captured)):
        extractor.extract(
            ["# file: report.md\nSomething is broken."],
            llm_model="claude-sonnet-4-6",
            api_key="sk-test",
            area_path="Proj\\Area",
            iteration_path="Proj",
        )

    assert captured["max_tokens"] == extractor._MAX_TOKENS == 16384
