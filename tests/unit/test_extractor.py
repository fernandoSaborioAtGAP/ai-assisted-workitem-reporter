"""Unit tests for extractor._parse_response and its JSON-extraction fallback."""

import json

import pytest

from pbi_agent.errors import IncompleteExtractionError, LLMError
from pbi_agent.extractor import _data_from_tool_response, _parse_response, _tags_note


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
