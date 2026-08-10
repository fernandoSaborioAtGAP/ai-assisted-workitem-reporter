"""Capture Phase 3B parity goldens from the frozen ai-assisted-pbi-reporter.

Run this from the *baseline* checkout (`ai-assisted-pbi-reporter` @ 48f28050),
which is never modified:

    cd "S:/Elekta-Mosaiq/Lab/Tools/AI Assisted PBI Reporter"
    uv run python "<workitem-agent>/scripts/capture_baseline_goldens.py" <output.json>

It dumps three things the spec-driven rewrite must reproduce:

1. the JSON patch document `create_pbi` posts, and the URL it posts to;
2. the WIQL text `build_keyword_query` emits;
3. a `(ok, errors, warnings)` table for a fixed set of draft variants.

The description-quality judge is stubbed, so no network and no API key: the
table measures the deterministic rules, and the LLM rule is exercised through
an injected verdict instead.

The output is checked in as `tests/fixtures/golden/baseline_48f28050.json` and
replayed by `tests/unit/test_parity_baseline.py`.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any
from unittest.mock import patch

from pbi_agent.ado.wiql import build_keyword_query
from pbi_agent.ado.workitems import create_pbi
from pbi_agent.models import (
    AgentConfig,
    AzureDevOpsConfig,
    DefaultsConfig,
    DescriptionQualityResult,
    Draft,
    DuplicateDetectionConfig,
    EmbeddingConfig,
    LlmConfig,
    Relation,
    ReportConfig,
    RetryConfig,
    TelemetryConfig,
    TitleConfig,
)
from pbi_agent.telemetry import TelemetryRecorder
from pbi_agent.validator import validate

PROJECT = "TestProject"
AREA = rf"{PROJECT}\MyArea"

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


def _config(*, prepend: str = "[Elekta-Mosaiq]", require_subtype_tag: bool = True) -> AgentConfig:
    return AgentConfig(
        azure_devops=AzureDevOpsConfig(
            org_url="https://dev.azure.com/test", project=PROJECT, pat_env_var="ADO_PAT"
        ),
        defaults=DefaultsConfig(area_path=AREA, iteration_path=PROJECT),
        title=TitleConfig(prepend=prepend, require_subtype_tag=require_subtype_tag),
        duplicate_detection=DuplicateDetectionConfig(),
        embedding=EmbeddingConfig(),
        llm=LlmConfig(),
        retry=RetryConfig(),
        telemetry=TelemetryConfig(enabled=False),
        report=ReportConfig(),
    )


def _draft(**overrides: Any) -> Draft:
    data: dict[str, Any] = {
        "title": "[Elekta-Mosaiq] [Zero Stubs] Login page crashes on empty password",
        "description": GOOD_DESC,
        "acceptance_criteria": list(GOOD_AC),
        "area_path": AREA,
        "iteration_path": PROJECT,
        "tags": [],
    }
    data.update(overrides)
    return Draft(**data)


# ── 1. golden JSON patch ──────────────────────────────────────────────────────


def capture_patch() -> dict[str, Any]:
    captured: dict[str, Any] = {}

    class _FakeClient:
        org_url = "https://dev.azure.com/test"
        project = PROJECT

        async def post_json_patch(self, path: str, doc: list[dict[str, Any]]) -> dict[str, Any]:
            captured["path"] = path
            captured["patch"] = doc
            return {"id": 1}

    draft = _draft(
        tags=["login", "crash"],
        relations=[Relation(id=760879, relation="parent"), Relation(id=1, relation="related")],
        attachments=["https://dev.azure.com/test/_apis/wit/attachments/abc"],
    )
    asyncio.run(create_pbi(_FakeClient(), draft))  # type: ignore[arg-type]
    return captured


# ── 2. golden WIQL ────────────────────────────────────────────────────────────


def capture_wiql() -> dict[str, str]:
    return {
        "with_keywords": build_keyword_query(PROJECT, AREA, ["login", "crash", "o'brien"]),
        "no_keywords": build_keyword_query(PROJECT, AREA, []),
        "quoted_area": build_keyword_query(PROJECT, r"Proj\O'Brien", ["x"]),
    }


# ── 3. golden validator table ─────────────────────────────────────────────────

#: name -> (draft overrides, config overrides, judge verdict)
VARIANTS: list[tuple[str, dict[str, Any], dict[str, Any], dict[str, Any]]] = [
    ("all_good", {}, {}, {}),
    ("title_too_short", {"title": "Bug"}, {}, {}),
    ("title_too_long", {"title": "[Elekta-Mosaiq] [Zero Stubs] " + "x" * 260}, {}, {}),
    ("title_missing_subtype_tag", {"title": "[Elekta-Mosaiq] Login page crashes badly"}, {}, {}),
    ("title_tag_but_no_text", {"title": "[Elekta-Mosaiq] [Zero Stubs]"}, {}, {}),
    (
        "title_missing_tag_but_not_required",
        {"title": "[Elekta-Mosaiq] Login page crashes badly"},
        {"require_subtype_tag": False},
        {},
    ),
    ("title_no_prepend_but_tagged", {"title": "[Zero Stubs] Login page crashes badly"}, {}, {}),
    ("description_too_short", {"description": "<p>Broken.</p>"}, {}, {}),
    ("description_no_plain_terms_opener", {"description": NO_OPENER_DESC}, {}, {}),
    (
        "description_quality_flags_missing_aspects",
        {},
        {},
        {"missing_aspects": ["expected vs actual"], "suggested_prompt": "What did you expect?"},
    ),
    ("acceptance_criteria_empty", {"acceptance_criteria": []}, {}, {}),
    ("acceptance_criteria_short_item", {"acceptance_criteria": ["Too short"]}, {}, {}),
    (
        "acceptance_criteria_one_short_one_ok",
        {"acceptance_criteria": ["Works fine", GOOD_AC[0]]},
        {},
        {},
    ),
    ("area_path_blank", {"area_path": "   "}, {}, {}),
    ("iteration_path_blank", {"iteration_path": ""}, {}, {}),
    ("tag_too_long", {"tags": ["x" * 41]}, {}, {}),
    ("tag_bad_charset", {"tags": ["has-a-hyphen"]}, {}, {}),
    ("tags_ok", {"tags": ["login", "crash 2"]}, {}, {}),
    (
        "everything_wrong_at_once",
        {"title": "Bug", "description": "<p>x</p>", "acceptance_criteria": [], "tags": ["a-b"]},
        {},
        {},
    ),
]


def capture_validator() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for name, draft_over, cfg_over, verdict in VARIANTS:
        quality = DescriptionQualityResult(
            covers_what=True,
            covers_where=True,
            covers_expected_vs_actual=True,
            missing_aspects=verdict.get("missing_aspects", []),
            suggested_prompt=verdict.get("suggested_prompt", ""),
        )
        with patch("pbi_agent.validator._check_description_quality", return_value=quality):
            result = validate(
                _draft(**draft_over),
                config=_config(**cfg_over),
                api_key="unused",
                attempt=1,
                recorder=TelemetryRecorder("golden", None),
            )
        rows.append(
            {
                "name": name,
                "ok": result.ok,
                "errors": [e.model_dump() for e in result.errors],
                "warnings": [w.model_dump() for w in result.warnings],
            }
        )
    return rows


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("baseline_goldens.json")
    payload = {
        "_source": "ai-assisted-pbi-reporter @ 48f28050",
        "create": capture_patch(),
        "wiql": capture_wiql(),
        "validator": capture_validator(),
    }
    out.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
