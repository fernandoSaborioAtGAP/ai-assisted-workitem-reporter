"""Feature-specific behaviour, all of it driven by ``witypes/feature/`` data.

As with Bug, nothing in ``engine/`` or ``ado/workitems.py`` changed. What makes
Feature interesting is that it is the first type to override a *judged* prompt
rather than only field-rule text: "complete" means something different for work
that has not been built yet.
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
from workitem_agent.witypes import load_spec, resolve_prompt

FEATURE = load_spec("feature")
PBI = load_spec("product_backlog_item")
BUG = load_spec("bug")

GOOD_DESC = (
    "<h3>In plain terms</h3><p>Schedulers re-type the same appointment notes every "
    "morning because nothing carries them forward from the previous day. Letting them "
    "copy a note forward would save about ten minutes per scheduler per day.</p>"
)


def _feature_draft(**overrides: Any) -> Draft:
    base: dict[str, Any] = {
        "work_item_type": "feature",
        "title": "[Elekta-Mosaiq] [Scheduling] Carry appointment notes forward between days",
        "description": GOOD_DESC,
        "acceptance_criteria": [],
        "tags": [],
    }
    base.update(overrides)
    return make_draft(**base)


def _validate(draft: Draft, quality: DescriptionQualityResult | None = None) -> Any:
    with patch(
        "workitem_agent.engine.validator._check_description_quality",
        return_value=quality or DescriptionQualityResult(),
    ):
        return validate(
            draft,
            tcfg=make_tcfg(work_item_type="feature", prepend="[Elekta-Mosaiq]"),
            api_key="unused",
            attempt=1,
            recorder=TelemetryRecorder("feature-test", None),
        )


# ── shape ─────────────────────────────────────────────────────────────────────


def test_feature_has_no_defect_fields() -> None:
    assert FEATURE.field("repro_steps") is None
    assert FEATURE.field("system_info") is None


def test_feature_keeps_acceptance_criteria_but_does_not_require_them() -> None:
    field = FEATURE.field("acceptance_criteria")
    assert field is not None
    assert field.required is False
    assert lint(_feature_draft(acceptance_criteria=[]), FEATURE).ok
    assert _validate(_feature_draft(acceptance_criteria=[])).ok


def test_stated_criteria_are_still_held_to_the_same_bar() -> None:
    """Optional does not mean unchecked."""
    result = _validate(_feature_draft(acceptance_criteria=["Works well"]))
    assert not result.ok
    assert result.errors[0].field == "acceptance_criteria"
    assert "fewer than 5 words" in result.errors[0].message


def test_feature_posts_to_the_feature_endpoint_with_its_priority() -> None:
    client = _FakeClient()
    asyncio.run(create_work_item(client, _feature_draft(), FEATURE))  # type: ignore[arg-type]
    assert client.path == "_apis/wit/workitems/$Feature"
    ops = {op["path"]: op["value"] for op in client.patch}
    assert ops["/fields/Microsoft.VSTS.Common.Priority"] == 2


def test_priority_is_written_as_a_number_not_a_string() -> None:
    """ADO rejects a string here, and TOML integers must survive the round trip."""
    assert FEATURE.constants["Microsoft.VSTS.Common.Priority"] == 2
    assert isinstance(FEATURE.constants["Microsoft.VSTS.Common.Priority"], int)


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


# ── the judged prompt is the interesting override ─────────────────────────────


def test_feature_judges_on_what_why_for_whom_not_expected_vs_actual() -> None:
    prompt = resolve_prompt(FEATURE, "description_quality")
    assert "covers_why" in prompt
    assert "covers_for_whom" in prompt
    assert "covers_expected_vs_actual" not in prompt
    assert "Do not ask for expected-vs-actual behaviour." in prompt


@pytest.mark.parametrize("slug", ["product_backlog_item", "bug"])
def test_the_other_types_keep_the_common_judged_prompt(slug: str) -> None:
    assert resolve_prompt(load_spec(slug), "description_quality") == resolve_prompt(
        PBI, "description_quality"
    )
    assert "covers_expected_vs_actual" in resolve_prompt(load_spec(slug), "description_quality")


def test_the_judges_verdict_still_reaches_the_validator() -> None:
    """Whatever aspect vocabulary a type uses, the validator only reads
    missing_aspects and suggested_prompt — which is why dropping the per-aspect
    booleans from the model let this override exist at all."""
    verdict = DescriptionQualityResult(
        missing_aspects=["who it is for"],
        suggested_prompt="Which role or site asked for this?",
    )
    result = _validate(_feature_draft(), verdict)
    assert not result.ok
    assert result.errors[0].message == "Description is missing: who it is for"
    assert result.errors[0].suggestion == "Which role or site asked for this?"


# ── the prompt ────────────────────────────────────────────────────────────────


def _feature_prompt() -> str:
    return compose_extract_prompt(
        FEATURE,
        area_path="A",
        iteration_path="I",
        require_subtype_tag=True,
        infer_tags=False,
        input_text="evidence",
    )


def test_feature_prompt_frames_a_capability_not_a_defect() -> None:
    prompt = _feature_prompt()
    assert "capability that does not exist yet" in prompt
    assert "**repro_steps**" not in prompt
    assert "**system_info**" not in prompt


def test_feature_prompt_says_criteria_are_optional() -> None:
    assert "Optional for a Feature" in _feature_prompt()


def test_feature_tool_schema_requires_only_title_and_description() -> None:
    assert set(build_extract_tool(FEATURE)["input_schema"]["required"]) == {
        "title",
        "description",
    }


# ── the three types stay distinct ─────────────────────────────────────────────


def test_each_type_has_its_own_endpoint_and_required_set() -> None:
    assert (PBI.ado_name, BUG.ado_name, FEATURE.ado_name) == (
        "Product Backlog Item",
        "Bug",
        "Feature",
    )
    assert PBI.extract_required_keys() == {"title", "description", "acceptance_criteria"}
    assert BUG.extract_required_keys() == {
        "title",
        "description",
        "repro_steps",
        "acceptance_criteria",
    }
    assert FEATURE.extract_required_keys() == {"title", "description"}
