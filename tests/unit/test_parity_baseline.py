"""Phase 3B parity gate: the spec-driven pipeline must reproduce the baseline.

`tests/fixtures/golden/baseline_48f28050.json` was captured by
`scripts/capture_baseline_goldens.py` running inside the frozen
`ai-assisted-pbi-reporter` checkout at commit `48f28050` — the commit this repo
was forked from. Nothing in that repo is modified.

Phases 0 through 3B rewrote the extractor, validator, linter, WIQL builder and
create path around per-type specs. This module is the evidence that a Product
Backlog Item still comes out byte-identical at the end of it.

A failure here is a behaviour regression, not a stale fixture. Do not re-capture
the golden to make it pass — re-capture only when the baseline itself is
deliberately superseded.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from tests.conftest import make_draft, make_tcfg
from workitem_agent.ado.wiql import build_keyword_query
from workitem_agent.ado.workitems import create_work_item
from workitem_agent.engine.validator import validate
from workitem_agent.models import DescriptionQualityResult, Draft, Relation
from workitem_agent.telemetry import TelemetryRecorder
from workitem_agent.witypes import load_spec

GOLDEN = json.loads(
    (Path(__file__).parents[1] / "fixtures" / "golden" / "baseline_48f28050.json").read_text(
        encoding="utf-8"
    )
)

PBI = load_spec("product_backlog_item")
PROJECT = "TestProject"
AREA = rf"{PROJECT}\MyArea"

# Reproduced verbatim from the capture script, so both sides judge the same drafts.
GOOD_DESC = (
    "<h3>In plain terms</h3><p>The login page crashes when submitting an empty "
    "password field. Expected: a validation error. Actual: a 500 error page.</p>"
)
NO_OPENER_DESC = (
    "<p>The login page crashes when submitting an empty password field. "
    "Expected: a validation error. Actual: a 500 error page.</p>"
)
GOOD_AC = [
    "The user sees a validation error when submitting an empty password",
    "The server returns a 400 response for missing password field",
]

VARIANTS: dict[str, tuple[dict[str, Any], dict[str, Any], dict[str, Any]]] = {
    "all_good": ({}, {}, {}),
    "title_too_short": ({"title": "Bug"}, {}, {}),
    "title_too_long": ({"title": "[Elekta-Mosaiq] [Zero Stubs] " + "x" * 260}, {}, {}),
    "title_missing_subtype_tag": ({"title": "[Elekta-Mosaiq] Login page crashes badly"}, {}, {}),
    "title_tag_but_no_text": ({"title": "[Elekta-Mosaiq] [Zero Stubs]"}, {}, {}),
    "title_missing_tag_but_not_required": (
        {"title": "[Elekta-Mosaiq] Login page crashes badly"},
        {"require_subtype_tag": False},
        {},
    ),
    "title_no_prepend_but_tagged": ({"title": "[Zero Stubs] Login page crashes badly"}, {}, {}),
    "description_too_short": ({"description": "<p>Broken.</p>"}, {}, {}),
    "description_no_plain_terms_opener": ({"description": NO_OPENER_DESC}, {}, {}),
    "description_quality_flags_missing_aspects": (
        {},
        {},
        {"missing_aspects": ["expected vs actual"], "suggested_prompt": "What did you expect?"},
    ),
    "acceptance_criteria_empty": ({"acceptance_criteria": []}, {}, {}),
    "acceptance_criteria_short_item": ({"acceptance_criteria": ["Too short"]}, {}, {}),
    "acceptance_criteria_one_short_one_ok": (
        {"acceptance_criteria": ["Works fine", GOOD_AC[0]]},
        {},
        {},
    ),
    "area_path_blank": ({"area_path": "   "}, {}, {}),
    "iteration_path_blank": ({"iteration_path": ""}, {}, {}),
    "tag_too_long": ({"tags": ["x" * 41]}, {}, {}),
    "tag_bad_charset": ({"tags": ["has-a-hyphen"]}, {}, {}),
    "tags_ok": ({"tags": ["login", "crash 2"]}, {}, {}),
    "everything_wrong_at_once": (
        {"title": "Bug", "description": "<p>x</p>", "acceptance_criteria": [], "tags": ["a-b"]},
        {},
        {},
    ),
}


_BASE_DRAFT: dict[str, Any] = {
    "title": "[Elekta-Mosaiq] [Zero Stubs] Login page crashes on empty password",
    "description": GOOD_DESC,
    "acceptance_criteria": list(GOOD_AC),
    "area_path": AREA,
    "iteration_path": PROJECT,
    "tags": [],
}


def _draft(**overrides: Any) -> Draft:
    return make_draft(**{**_BASE_DRAFT, **overrides})


# ── 1. golden JSON patch ──────────────────────────────────────────────────────


class _FakeClient:
    org_url = "https://dev.azure.com/test"
    project = PROJECT

    def __init__(self) -> None:
        self.path = ""
        self.patch: list[dict[str, Any]] = []

    async def post_json_patch(self, path: str, doc: list[dict[str, Any]]) -> dict[str, Any]:
        self.path = path
        self.patch = doc
        return {"id": 1}


def _capture_patch() -> _FakeClient:
    client = _FakeClient()
    draft = _draft(
        tags=["login", "crash"],
        relations=[Relation(id=760879, relation="parent"), Relation(id=1, relation="related")],
        attachments=["https://dev.azure.com/test/_apis/wit/attachments/abc"],
    )
    asyncio.run(create_work_item(client, draft, PBI))  # type: ignore[arg-type]
    return client


def test_create_posts_to_the_same_endpoint_as_the_baseline() -> None:
    assert _capture_patch().path == GOLDEN["create"]["path"]


def test_json_patch_document_is_byte_identical_to_the_baseline() -> None:
    """Same operations, same order, same values — the spec-driven builder is a refactor."""
    assert _capture_patch().patch == GOLDEN["create"]["patch"]


def test_empty_tags_are_omitted_from_the_patch() -> None:
    """The baseline wrote System.Tags only ``if draft.tags``; ``omit_if_empty`` on the
    spec is what carries that forward. Not in the golden because the captured draft
    had tags, so it is asserted here against the behaviour it replaced."""
    client = _FakeClient()
    asyncio.run(create_work_item(client, _draft(tags=[]), PBI))  # type: ignore[arg-type]
    assert not any(op["path"] == "/fields/System.Tags" for op in client.patch)


# ── 2. golden WIQL ────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("case", "args"),
    [
        ("with_keywords", (PROJECT, AREA, ["login", "crash", "o'brien"])),
        ("no_keywords", (PROJECT, AREA, [])),
        ("quoted_area", (PROJECT, r"Proj\O'Brien", ["x"])),
    ],
)
def test_wiql_matches_the_baseline_modulo_the_in_clause(case: str, args: tuple[Any, ...]) -> None:
    """The only intended change is the single-type equality becoming a set membership,
    which is what lets one query span Bug and PBI in Phase 6."""
    expected = GOLDEN["wiql"][case].replace(
        "[System.WorkItemType] = 'Product Backlog Item'",
        "[System.WorkItemType] IN ('Product Backlog Item')",
    )
    assert build_keyword_query(*args, ["Product Backlog Item"]) == expected


# ── 3. golden validator table ─────────────────────────────────────────────────


@pytest.mark.parametrize("name", list(VARIANTS))
def test_validator_verdict_matches_the_baseline(name: str) -> None:
    draft_over, cfg_over, verdict = VARIANTS[name]
    expected = next(row for row in GOLDEN["validator"] if row["name"] == name)

    quality = DescriptionQualityResult(
        missing_aspects=verdict.get("missing_aspects", []),
        suggested_prompt=verdict.get("suggested_prompt", ""),
    )
    with patch("workitem_agent.engine.validator._check_description_quality", return_value=quality):
        result = validate(
            _draft(**draft_over),
            tcfg=make_tcfg(
                org_url="https://dev.azure.com/test",
                project=PROJECT,
                area_path=AREA,
                iteration_path=PROJECT,
                prepend="[Elekta-Mosaiq]",
                require_subtype_tag=cfg_over.get("require_subtype_tag", True),
            ),
            api_key="unused",
            attempt=1,
            recorder=TelemetryRecorder("parity", None),
        )

    assert result.ok == expected["ok"]
    assert [e.model_dump() for e in result.errors] == expected["errors"]
    assert [w.model_dump() for w in result.warnings] == expected["warnings"]


def test_every_captured_variant_is_replayed() -> None:
    """Guards against a variant silently dropping out of the replay set."""
    assert {row["name"] for row in GOLDEN["validator"]} == set(VARIANTS)
