"""Unit tests for core.draft() honoring the per-invocation `overrides` dict.

Verifies that overrides['relations'] replaces the configured relations for the
run (including an explicit empty list clearing all links), and that omitting
overrides falls back to config.defaults.relations. See DESIGN §4.3, BACKLOG #4.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest

from pbi_agent import core
from pbi_agent.models import (
    AgentConfig,
    AzureDevOpsConfig,
    DefaultsConfig,
    Draft,
    DuplicateDetectionConfig,
    EmbeddingConfig,
    LinterResult,
    LlmConfig,
    Relation,
    RetryConfig,
    TelemetryConfig,
    TitleConfig,
    ValidationResult,
)
from pbi_agent.telemetry import TelemetryRecorder

PROJECT = "TestProject"

_CONFIG_RELATIONS = [Relation(id=100, relation="parent")]


def _make_config() -> AgentConfig:
    return AgentConfig(
        azure_devops=AzureDevOpsConfig(
            org_url="https://dev.azure.com/testorg", project=PROJECT, pat_env_var="ADO_PAT"
        ),
        defaults=DefaultsConfig(
            area_path=f"{PROJECT}\\MyArea",
            iteration_path=PROJECT,
            relations=list(_CONFIG_RELATIONS),
        ),
        title=TitleConfig(prepend="[Prepend]", require_subtype_tag=False),
        duplicate_detection=DuplicateDetectionConfig(),
        embedding=EmbeddingConfig(),
        llm=LlmConfig(extractor_model="claude-sonnet-4-6", api_key_env_var="ANTHROPIC_API_KEY"),
        retry=RetryConfig(extraction_max_attempts=2),
        telemetry=TelemetryConfig(enabled=False),
    )


def _make_draft() -> Draft:
    return Draft(
        title="Some title",
        description="<p>A perfectly adequate description of the problem.</p>",
        acceptance_criteria=["The feature works correctly in all the expected cases"],
        area_path=f"{PROJECT}\\MyArea",
        iteration_path=PROJECT,
        tags=[],
    )


def _recorder() -> TelemetryRecorder:
    return TelemetryRecorder("test", None)


@pytest.fixture(autouse=True)
def _api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")


def _relations_passed_to_extract(overrides: dict[str, object] | None) -> list[Relation]:
    """Run core.draft() (extract mocked) and return the relations kwarg it received."""
    with (
        patch.object(core._ext, "extract", return_value=(_make_draft(), 10, 20)) as mock_extract,
        patch.object(core._lint, "lint", return_value=LinterResult(ok=True)),
        patch.object(core._val, "validate", return_value=ValidationResult(ok=True)),
    ):
        resp = core.draft([], config=_make_config(), recorder=_recorder(), overrides=overrides)
    assert resp.status == "ready"
    return mock_extract.call_args.kwargs["relations"]


def test_overrides_relations_replace_config() -> None:
    override = [Relation(id=760879, relation="affects")]
    assert _relations_passed_to_extract({"relations": override}) == override


def test_overrides_relations_accepts_dicts() -> None:
    """MCP delivers overrides as JSON — a list of {id, relation} mappings."""
    passed = _relations_passed_to_extract({"relations": [{"id": 5, "relation": "successor"}]})
    assert passed == [Relation(id=5, relation="successor")]


def test_overrides_empty_relations_clears_links() -> None:
    """An explicit empty list clears all links rather than falling back to config."""
    assert _relations_passed_to_extract({"relations": []}) == []


def test_no_overrides_uses_config_relations() -> None:
    assert _relations_passed_to_extract(None) == _CONFIG_RELATIONS


def test_overrides_without_relations_key_uses_config() -> None:
    assert _relations_passed_to_extract({"area_path": "X"}) == _CONFIG_RELATIONS
