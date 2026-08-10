"""Bug-specific behaviour, all of it driven by ``witypes/bug/`` data.

Nothing in ``engine/`` or ``ado/workitems.py`` changed to make these pass. That
is the point of the phase: if a future type needs a code change to work, the
seam is wrong.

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


def _bug_draft(**overrides: Any) -> Draft:
    base: dict[str, Any] = {
        "work_item_type": "bug",
        "title": "[Elekta-Mosaiq] [Startup] Splash screen is not shown on application launch",
        "description": GOOD_DESC,
        "repro_steps": list(GOOD_STEPS),
        "system_info": "<p>Build 2026.1.3, Windows 11, Chrome 141</p>",
        "acceptance_criteria": [],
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


# ── the acceptance-criteria asymmetry ─────────────────────────────────────────


def test_lint_bug_with_no_acceptance_criteria_is_ok() -> None:
    """No exemption list, no negative logic: the Bug spec simply marks the field
    optional, so the linter's required-field pass skips it."""
    result = lint(_bug_draft(acceptance_criteria=[]), BUG)
    assert result.ok, result.findings


def test_validate_bug_with_no_acceptance_criteria_is_ok() -> None:
    result = _validate(_bug_draft(acceptance_criteria=[]))
    assert result.ok, result.errors


def test_a_pbi_with_no_acceptance_criteria_still_fails() -> None:
    """The counterpart, so the test above is not passing for an accidental reason."""
    result = lint(make_draft(acceptance_criteria=[]), PBI)
    assert not result.ok
    assert any(f.field == "acceptance_criteria" for f in result.findings)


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


def test_repro_steps_are_written_as_an_html_list() -> None:
    ops = {op["path"]: op["value"] for op in _patch_for(_bug_draft()).patch}
    value = ops["/fields/Microsoft.VSTS.TCM.ReproSteps"]
    assert value.startswith("<ul>") and "<li>" in value
    assert all(step in value for step in GOOD_STEPS)


def test_system_info_is_written_when_present_and_omitted_when_not() -> None:
    with_info = {op["path"] for op in _patch_for(_bug_draft()).patch}
    assert "/fields/Microsoft.VSTS.TCM.SystemInfo" in with_info

    without = {op["path"] for op in _patch_for(_bug_draft(system_info="")).patch}
    assert "/fields/Microsoft.VSTS.TCM.SystemInfo" not in without


def test_empty_acceptance_criteria_are_omitted_rather_than_written_empty() -> None:
    paths = {op["path"] for op in _patch_for(_bug_draft(acceptance_criteria=[])).patch}
    assert "/fields/Microsoft.VSTS.Common.AcceptanceCriteria" not in paths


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


def test_bug_prompt_says_acceptance_criteria_are_optional() -> None:
    """The common partial says criteria define done; for a Bug the repro steps do.
    The type-local override is how that gets said without touching common/."""
    prompt = _bug_prompt()
    assert "Optional for a Bug" in prompt
    assert "must be true for this PBI to be considered done" not in prompt


def test_bug_tool_schema_requires_repro_steps_but_not_criteria() -> None:
    required = build_extract_tool(BUG)["input_schema"]["required"]
    assert "repro_steps" in required
    assert "acceptance_criteria" not in required
    assert "system_info" not in required


def test_field_order_drives_both_the_patch_and_the_prompt() -> None:
    """One ordering, declared once in spec.toml."""
    order = [f.name for f in BUG.fields]
    assert order == [
        "title",
        "description",
        "repro_steps",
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
