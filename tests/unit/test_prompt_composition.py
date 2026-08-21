"""Prompt composition: the shell + partials must reproduce the frozen prompt.

`tests/fixtures/prompts/frozen_extract*.md` were captured from the monolithic
`prompts/extract.md` / `extract_retry.md` immediately before Phase 3A replaced
them. They are the parity oracle: if a composed prompt loses a field-rule bullet,
that is a silent quality regression no other test would catch.
"""

import re
from pathlib import Path

import pytest

from workitem_agent.engine.extractor import _subtype_note, _tags_note, compose_extract_prompt
from workitem_agent.errors import ConfigError
from workitem_agent.witypes import available_types, load_spec

FIXTURES = Path(__file__).parent.parent / "fixtures" / "prompts"

AREA = "Proj\\Area"
ITERATION = "Proj\\Sprint01"
INPUT = "# file: report.md\nThe thing is broken."
FINDINGS = "1. [field: title] Validation error: too short"

TYPES = available_types()


def _compose(slug: str, *, feedback: str | None = None, **kwargs: object) -> str:
    options: dict[str, object] = {
        "area_path": AREA,
        "iteration_path": ITERATION,
        "require_subtype_tag": True,
        "infer_tags": False,
        "input_text": INPUT,
        "feedback": feedback,
    }
    options.update(kwargs)
    return compose_extract_prompt(load_spec(slug), **options)  # type: ignore[arg-type]


def _frozen(name: str) -> str:
    """The frozen prompt with its bookkeeping header stripped and slots filled."""
    text = FIXTURES.joinpath(name).read_text(encoding="utf-8")
    text = re.sub(r"^<!--.*?-->\n", "", text, flags=re.DOTALL).strip() + "\n"
    return (
        text.replace("{area_path}", AREA)
        .replace("{iteration_path}", ITERATION)
        .replace("{subtype_note}", _subtype_note(True, []))
        .replace("{tags_note}", _tags_note(False))
        .replace("{findings}", FINDINGS)
        .replace("{input}", INPUT)
    )


def _bullets(text: str) -> list[str]:
    """Every instruction line of a prompt, whitespace-normalised."""
    return [
        " ".join(line.split())
        for line in text.splitlines()
        if line.strip().startswith(("-", "**", "#"))
    ]


# ── parity with the pre-3A prompts ────────────────────────────────────────────


def test_composed_pbi_prompt_is_identical_to_the_frozen_one():
    """The initial prompt is a pure refactor — not one byte moved."""
    assert _compose("product_backlog_item") == _frozen("frozen_extract.md")


def test_composed_pbi_retry_prompt_keeps_every_frozen_instruction():
    """The retry prompt drops only the "re-extracting" opener.

    The type preamble is shared with the initial prompt, and the retry block
    immediately below it says the previous attempt was rejected, so the sentence
    carried no information the model does not already get.
    """
    composed = _bullets(_compose("product_backlog_item", feedback=FINDINGS))
    missing = [
        line for line in _bullets(_frozen("frozen_extract_retry.md")) if line not in composed
    ]
    assert missing == []


# ── composition invariants, for every shipped type ───────────────────────────


@pytest.mark.parametrize("slug", TYPES)
@pytest.mark.parametrize("feedback", [None, FINDINGS], ids=["initial", "retry"])
def test_compose_leaves_no_unresolved_placeholders(slug: str, feedback: str | None):
    assert not re.search(r"\{[a-z_][a-z0-9_]*\}", _compose(slug, feedback=feedback))


@pytest.mark.parametrize("slug", TYPES)
@pytest.mark.parametrize("feedback", [None, FINDINGS], ids=["initial", "retry"])
def test_no_html_comment_reaches_the_model(slug: str, feedback: str | None):
    """Partial headers are bookkeeping; a dozen of them would be a dozen
    instruction-shaped comment blocks in the prompt."""
    assert "<!--" not in _compose(slug, feedback=feedback)


@pytest.mark.parametrize("slug", TYPES)
def test_compose_includes_a_rule_block_for_every_extracted_field_and_no_others(slug: str):
    """This is what the old two-file duplication test could never catch: per-type
    prompt drift. A Bug must not be asked for acceptance criteria it has no spec
    field for, and a PBI must not be asked for repro steps."""
    spec = load_spec(slug)
    prompt = _compose(slug)
    own = {f.name for f in spec.extract_fields()}
    for name in own:
        assert f"**{name}**" in prompt, f"{slug} is missing the {name} rule block"
    others = {f.name for other in TYPES for f in load_spec(other).extract_fields()} - own
    for name in others:
        assert f"**{name}**" not in prompt, f"{slug} asks for {name}, which it does not define"


@pytest.mark.parametrize("slug", TYPES)
def test_field_rule_order_follows_the_spec(slug: str):
    spec = load_spec(slug)
    prompt = _compose(slug)
    positions = [prompt.index(f"**{f.name}**") for f in spec.extract_fields()]
    assert positions == sorted(positions)


@pytest.mark.parametrize("slug", TYPES)
def test_retry_prompt_contains_the_findings(slug: str):
    assert FINDINGS in _compose(slug, feedback=FINDINGS)


@pytest.mark.parametrize("slug", TYPES)
def test_initial_prompt_omits_the_retry_preamble(slug: str):
    prompt = _compose(slug)
    assert "A previous extraction attempt was rejected" not in prompt
    assert "What went wrong in the previous attempt" not in prompt


# ── the config-driven prose fragments still switch ───────────────────────────


@pytest.mark.parametrize("slug", TYPES)
def test_subtype_note_is_omitted_when_not_required(slug: str):
    assert "subtype tag in square brackets" not in _compose(slug, require_subtype_tag=False)
    assert "subtype tag in square brackets" in _compose(slug, require_subtype_tag=True)


@pytest.mark.parametrize("slug", TYPES)
def test_subtype_note_ships_no_example_tag_by_default(slug: str):
    """The regression guard.

    A hardcoded example used to live in `_subtype_note`, and it became the tag
    the model reached for whenever the input did not obviously fit a category —
    every long evidence report came out `[Zero Stubs]`. Examples are now opt-in
    config, so an unconfigured prompt must name none.
    """
    prompt = _compose(slug, require_subtype_tag=True)
    assert "Zero Stubs" not in prompt
    assert "Prefer one of the categories" not in prompt
    assert "judged from the input itself" in prompt


@pytest.mark.parametrize("slug", TYPES)
def test_configured_subtype_examples_are_rendered_in_order(slug: str):
    prompt = _compose(slug, require_subtype_tag=True, subtype_examples=["Crash", "UI"])
    assert '"[Crash]", "[UI]"' in prompt
    # A preference, not a closed set: a tag nothing in the list describes is still
    # allowed, or the vocabulary would silently become a schema the rules don't enforce.
    assert "Coin a different short tag" in prompt
    assert "judged from the input itself" in prompt


def test_subtype_examples_are_ignored_when_the_tag_is_not_required():
    assert _subtype_note(False, ["Crash", "UI"]) == ""


@pytest.mark.parametrize("slug", TYPES)
def test_infer_tags_switches_the_tags_guidance(slug: str):
    assert "clearly implied" in _compose(slug, infer_tags=True)
    assert "explicitly stated" in _compose(slug, infer_tags=False)


# ── the guard ────────────────────────────────────────────────────────────────


def test_unresolved_placeholder_is_an_error_not_a_silent_ship(monkeypatch: pytest.MonkeyPatch):
    """A typo'd placeholder must fail loudly. Shipped verbatim to the model, the
    only symptom would be a subtly worse extraction."""
    import workitem_agent.engine.extractor as ext

    real = ext.resolve_prompt

    def fake(spec: object, name: str) -> str:
        text = real(spec, name)  # type: ignore[arg-type]
        return text + "\n{iteraton_path}\n" if name == "extract_shell" else text

    monkeypatch.setattr(ext, "resolve_prompt", fake)
    with pytest.raises(ConfigError, match=r"\{iteraton_path\}"):
        _compose("product_backlog_item")


def test_braces_in_the_evidence_do_not_trip_the_guard():
    """`{input}` is substituted after the guard precisely because evidence can
    contain JSON, format strings, or Clarion templates."""
    prompt = _compose("product_backlog_item", input_text='Error: {"status": 504} and {retry_block}')
    assert '{"status": 504}' in prompt


def test_braces_in_the_findings_do_not_trip_the_guard():
    prompt = _compose("product_backlog_item", feedback="snippet: '{placeholder}'")
    assert "{placeholder}" in prompt
