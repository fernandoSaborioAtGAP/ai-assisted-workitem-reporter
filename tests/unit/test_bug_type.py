"""Bug-specific behaviour, all of it driven by ``witypes/bug/`` data.

Almost nothing outside ``witypes/bug/`` makes these pass. The exception is the
composition capability (``FieldSpec.compose``, the ``html_sections`` shaper, and
one line in ``ado/workitems.py``), which names no type and exists because an ADO
form may offer a single rich-text control where the type has several concepts.
Everything below is still spec data.

The generic conformance and prompt-composition suites already cover Bug via
their ``available_types()`` parametrisation; this module holds the assertions
that are specifically about *being a Bug*.
"""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import patch

import pytest

from tests.conftest import make_draft, make_tcfg
from workitem_agent.ado.workitems import create_work_item
from workitem_agent.engine.extractor import build_extract_tool, compose_extract_prompt
from workitem_agent.engine.linter import lint
from workitem_agent.engine.validator import validate
from workitem_agent.models import DescriptionQualityResult, Draft
from workitem_agent.telemetry import TelemetryRecorder
from workitem_agent.witypes import load_spec

BUG = load_spec("bug")
PBI = load_spec("product_backlog_item")

GOOD_DESC = (
    "<h3>In plain terms</h3><p>The splash screen never appears when the application "
    "starts, so users go straight to the login window with no sign the app is loading.</p>"
)
GOOD_STEPS = [
    "Close the application completely if it is running",
    "Launch the application from the desktop shortcut",
    "Observe the window that appears first on screen",
]
GOOD_EXPECTED = ["The splash screen appears while the application loads"]
GOOD_ACTUAL = ["The login window appears with no splash screen"]
GOOD_CRITERIA = ["The splash screen is shown for the whole load"]


def _bug_draft(**overrides: Any) -> Draft:
    base: dict[str, Any] = {
        "work_item_type": "bug",
        "title": "[Elekta-Mosaiq] [Startup] Splash screen is not shown on application launch",
        "description": GOOD_DESC,
        "repro_steps": list(GOOD_STEPS),
        "expected_behavior": list(GOOD_EXPECTED),
        "actual_behavior": list(GOOD_ACTUAL),
        "system_info": "<p>Build 2026.1.3, Windows 11, Chrome 141</p>",
        "acceptance_criteria": list(GOOD_CRITERIA),
        "tags": [],
    }
    base.update(overrides)
    return make_draft(**base)


def _validate(draft: Draft) -> Any:
    quality = DescriptionQualityResult()
    with patch("workitem_agent.engine.validator._check_description_quality", return_value=quality):
        return validate(
            draft,
            tcfg=make_tcfg(work_item_type="bug", prepend="[Elekta-Mosaiq]"),
            api_key="unused",
            attempt=1,
            recorder=TelemetryRecorder("bug-test", None),
        )


# ── criteria are held to the PBI bar ──────────────────────────────────────────


def test_lint_bug_with_no_acceptance_criteria_fails() -> None:
    """A Bug is a PBI whose Description is called Repro Steps — the criteria are
    not the thing that differs. No exemption list either way: the Bug spec simply
    does not override the shared field, so the required-field pass covers it."""
    result = lint(_bug_draft(acceptance_criteria=[]), BUG)
    assert not result.ok
    assert any(f.field == "acceptance_criteria" for f in result.findings)


def test_a_bug_and_a_pbi_fail_the_same_way_with_no_criteria() -> None:
    """One shared definition, so one message — the reason the override was dropped
    rather than its `required` flag flipped."""
    bug_fields = {f.field for f in lint(_bug_draft(acceptance_criteria=[]), BUG).findings}
    pbi_fields = {f.field for f in lint(make_draft(acceptance_criteria=[]), PBI).findings}
    assert bug_fields == pbi_fields == {"acceptance_criteria"}


def test_validate_bug_with_no_acceptance_criteria_names_the_bug_label() -> None:
    """`{label}` in the shared suggestion is what makes one definition serve both
    types: the same rule asks "for this Bug" here and "for this PBI" there."""
    result = _validate(_bug_draft(acceptance_criteria=[]))
    assert not result.ok
    error = next(e for e in result.errors if e.field == "acceptance_criteria")
    assert error.message == "At least one acceptance criterion is required."
    assert "for this Bug to be considered done" in error.suggestion


def test_stated_criteria_are_still_held_to_the_word_count() -> None:
    result = _validate(_bug_draft(acceptance_criteria=["Works"]))
    assert not result.ok
    assert any(e.field == "acceptance_criteria" for e in result.errors)


# ── repro steps are what a Bug requires instead ───────────────────────────────


def test_validate_bug_missing_repro_steps_errors() -> None:
    result = _validate(_bug_draft(repro_steps=[]))
    assert not result.ok
    assert [e.field for e in result.errors] == ["repro_steps"]
    assert result.errors[0].message == "At least one reproduction step is required."


def test_validate_bug_short_repro_step_errors() -> None:
    result = _validate(_bug_draft(repro_steps=["Open it"]))
    assert not result.ok
    assert result.errors[0].field == "repro_steps"
    assert "fewer than 5 words" in result.errors[0].message


def test_lint_bug_flags_duplicate_repro_steps() -> None:
    result = lint(_bug_draft(repro_steps=[GOOD_STEPS[0], GOOD_STEPS[0]]), BUG)
    assert any(f.rule == "duplicated_item" and f.field == "repro_steps" for f in result.findings)


def test_a_pbi_never_asks_for_repro_steps() -> None:
    assert PBI.field("repro_steps") is None
    assert "repro_steps" not in build_extract_tool(PBI)["input_schema"]["properties"]


# ── the ADO patch ─────────────────────────────────────────────────────────────


class _FakeClient:
    org_url = "https://dev.azure.com/test"
    project = "TestProject"

    def __init__(self) -> None:
        self.path = ""
        self.patch: list[dict[str, Any]] = []

    async def post_json_patch(self, path: str, doc: list[dict[str, Any]]) -> dict[str, Any]:
        self.path = path
        self.patch = doc
        return {"id": 1}


def _patch_for(draft: Draft) -> _FakeClient:
    client = _FakeClient()
    asyncio.run(create_work_item(client, draft, BUG))  # type: ignore[arg-type]
    return client


def test_bug_posts_to_the_bug_endpoint() -> None:
    """``$`` is a literal marker in the ADO route; only the type name is escaped,
    which is why the PBI endpoint reads ``$Product%20Backlog%20Item``."""
    assert _patch_for(_bug_draft()).path == "_apis/wit/workitems/$Bug"


def test_repro_steps_field_carries_the_whole_readable_body() -> None:
    """The Bug form has no Description control, so everything a reader needs —
    narrative, steps, expected, actual — is composed into Repro Steps."""
    ops = {op["path"]: op["value"] for op in _patch_for(_bug_draft()).patch}
    value = ops["/fields/Microsoft.VSTS.TCM.ReproSteps"]

    assert value.startswith(GOOD_DESC)  # its own <h3>In plain terms</h3>, no added heading
    assert "<h3>Steps to reproduce</h3><ul>" in value
    assert all(step in value for step in GOOD_STEPS)
    assert f"<h3>Expected</h3><ul><li>{GOOD_EXPECTED[0]}</li></ul>" in value
    assert f"<h3>Actual</h3><ul><li>{GOOD_ACTUAL[0]}</li></ul>" in value


def test_the_narrative_is_still_written_to_system_description() -> None:
    """Invisible on the form, but it is what the embeddings and the quality judge
    read — the composition into Repro Steps is additional, not a move."""
    ops = {op["path"]: op["value"] for op in _patch_for(_bug_draft()).patch}
    assert ops["/fields/System.Description"] == GOOD_DESC


def test_absent_expected_and_actual_drop_their_sections_entirely() -> None:
    """Both are optional; a report that states neither must not grow empty headings."""
    draft = _bug_draft(expected_behavior=[], actual_behavior=[])
    ops = {op["path"]: op["value"] for op in _patch_for(draft).patch}
    value = ops["/fields/Microsoft.VSTS.TCM.ReproSteps"]
    assert "<h3>Expected</h3>" not in value
    assert "<h3>Actual</h3>" not in value
    assert "<h3>Steps to reproduce</h3>" in value


def test_repro_steps_is_not_persisted_on_its_own() -> None:
    """Two ops on the same path would be a silent last-one-wins."""
    paths = [op["path"] for op in _patch_for(_bug_draft()).patch]
    assert paths.count("/fields/Microsoft.VSTS.TCM.ReproSteps") == 1
    assert BUG.field("repro_steps").ado_field == ""  # type: ignore[union-attr]


def test_system_info_is_written_when_present_and_omitted_when_not() -> None:
    with_info = {op["path"] for op in _patch_for(_bug_draft()).patch}
    assert "/fields/Microsoft.VSTS.TCM.SystemInfo" in with_info

    without = {op["path"] for op in _patch_for(_bug_draft(system_info="")).patch}
    assert "/fields/Microsoft.VSTS.TCM.SystemInfo" not in without


def test_acceptance_criteria_are_always_written_like_a_pbis() -> None:
    """`omit_if_empty` went away with the override, so the op is unconditional."""
    ops = {op["path"]: op["value"] for op in _patch_for(_bug_draft()).patch}
    assert ops["/fields/Microsoft.VSTS.Common.AcceptanceCriteria"] == (
        f"<ul><li>{GOOD_CRITERIA[0]}</li></ul>"
    )

    empty = {op["path"]: op["value"] for op in _patch_for(_bug_draft(acceptance_criteria=[])).patch}
    assert empty["/fields/Microsoft.VSTS.Common.AcceptanceCriteria"] == "<ul></ul>"


def test_the_projects_always_required_fields_are_set_explicitly() -> None:
    """Value Area and Severity carry server-side defaults, so a create would
    probably succeed without them. The spec sets them anyway."""
    ops = {op["path"]: op["value"] for op in _patch_for(_bug_draft()).patch}
    assert ops["/fields/Microsoft.VSTS.Common.ValueArea"] == "Business"
    assert ops["/fields/Microsoft.VSTS.Common.Severity"] == "3 - Medium"


def test_config_can_override_a_constant() -> None:
    """A team that wants every reported Bug to land as Severity 2 changes config,
    not the shipped spec."""
    tcfg = make_tcfg(work_item_type="bug")
    assert tcfg.constants["Microsoft.VSTS.Common.Severity"] == "3 - Medium"


# ── the prompt ────────────────────────────────────────────────────────────────


def _bug_prompt() -> str:
    return compose_extract_prompt(
        BUG,
        area_path="A",
        iteration_path="I",
        require_subtype_tag=True,
        infer_tags=False,
        input_text="evidence",
    )


def test_bug_prompt_asks_for_repro_steps_and_system_info() -> None:
    prompt = _bug_prompt()
    assert "**repro_steps**" in prompt
    assert "**system_info**" in prompt


def test_bug_prompt_asks_for_expected_and_actual_separately() -> None:
    """Splitting them out of the narrative is what makes them visible on the form."""
    prompt = _bug_prompt()
    assert "**expected_behavior**" in prompt
    assert "**actual_behavior**" in prompt


def test_bug_body_is_composed_rather_than_extracted() -> None:
    """It holds no information of its own, so asking the model for it would be a
    second chance to paraphrase what the other fields already say."""
    assert "bug_body" not in build_extract_tool(BUG)["input_schema"]["properties"]
    assert "**bug_body**" not in _bug_prompt()


def test_bug_prompt_requires_criteria_and_points_them_at_the_expected_behaviour() -> None:
    """The type-local partial exists only for wording: the shared one hard-codes
    the noun "PBI", and prompt partials get no `{label}` substitution."""
    prompt = _bug_prompt()
    assert "Optional for a Bug" not in prompt
    assert "Minimum 1 item" in prompt
    assert "Start from `expected_behavior`" in prompt
    assert "PBI" not in prompt


def test_bug_tool_schema_requires_repro_steps_and_criteria() -> None:
    required = build_extract_tool(BUG)["input_schema"]["required"]
    assert "repro_steps" in required
    assert "acceptance_criteria" in required
    assert "system_info" not in required


def test_field_order_drives_both_the_patch_and_the_prompt() -> None:
    """One ordering, declared once in spec.toml."""
    order = [f.name for f in BUG.fields]
    assert order == [
        "title",
        "description",
        "repro_steps",
        "expected_behavior",
        "actual_behavior",
        "bug_body",
        "system_info",
        "acceptance_criteria",
        "area_path",
        "iteration_path",
        "tags",
    ]
    prompt = _bug_prompt()
    positions = [prompt.index(f"**{f.name}**") for f in BUG.extract_fields()]
    assert positions == sorted(positions)


@pytest.mark.parametrize("slug", ["bug", "product_backlog_item"])
def test_each_type_searches_its_own_kind_for_duplicates(slug: str) -> None:
    """Cross-type search arrives in Phase 6; until then each type stays in its lane."""
    assert load_spec(slug).dup_search_types == [load_spec(slug).ado_name]
