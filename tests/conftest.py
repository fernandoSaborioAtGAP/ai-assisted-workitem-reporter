"""Shared test factories.

Every test that needs a ``Draft`` or an ``AgentConfig`` builds it here rather
than instantiating the models directly. That keeps the model-reshaping phases
(a ``work_item_type`` field on ``Draft``, per-type tables on ``AgentConfig``) to
a single-file change instead of a sweep across ~2000 lines of tests.

Call sites keep their own distinctive field values by passing them as
overrides — the factories supply structure, not test data.
"""

from __future__ import annotations

from typing import Any

from workitem_agent.config import resolve_type
from workitem_agent.models import (
    AgentConfig,
    AzureDevOpsConfig,
    DefaultsConfig,
    Draft,
    DuplicateDetectionConfig,
    EmbeddingConfig,
    EvidenceConfig,
    ExtractionConfig,
    LlmConfig,
    Relation,
    ReportConfig,
    ResolvedTypeConfig,
    RetryConfig,
    TelemetryConfig,
    TitleConfig,
)

DEFAULT_ORG = "https://dev.azure.com/test"
DEFAULT_PROJECT = "TestProject"
DEFAULT_TYPE = "product_backlog_item"

_DRAFT_DEFAULTS: dict[str, Any] = {
    "title": "[Elekta-Mosaiq] [Zero Stubs] Login page crashes on empty password",
    "description": (
        "<h3>In plain terms</h3><p>The login page crashes when submitting an empty "
        "password field. Expected: validation error. Actual: 500 error.</p>"
    ),
    "acceptance_criteria": [
        "The user sees a validation error when submitting an empty password",
        "The server returns a 400 response for missing password field",
    ],
    "area_path": rf"{DEFAULT_PROJECT}\MyArea",
    "iteration_path": DEFAULT_PROJECT,
    "tags": [],
}


def make_draft(*, work_item_type: str = DEFAULT_TYPE, **overrides: Any) -> Draft:
    """Build a ``Draft``, overriding any field by keyword.

    Per-type fields may be passed at the top level (``acceptance_criteria=[...]``,
    ``repro_steps=[...]``) — ``Draft`` routes anything that is not a universal
    attribute into ``extras`` itself, so call sites do not have to know which
    side of the model a field lives on.
    """
    data: dict[str, Any] = {
        **_DRAFT_DEFAULTS,
        **overrides,
        "work_item_type": work_item_type,
    }
    return Draft(**data)


def make_config(
    *,
    org_url: str = DEFAULT_ORG,
    project: str = DEFAULT_PROJECT,
    pat_env_var: str = "ADO_PAT",
    area_path: str | None = None,
    iteration_path: str | None = None,
    relations: list[Relation] | None = None,
    prepend: str = "",
    require_subtype_tag: bool = True,
    duplicate_detection: DuplicateDetectionConfig | None = None,
    embedding: EmbeddingConfig | None = None,
    extractor_model: str | None = None,
    description_quality_model: str | None = None,
    novelty_judge_model: str | None = None,
    api_key_env_var: str | None = None,
    extractor_max_tokens: int | None = None,
    extraction_max_attempts: int = 2,
    infer_tags: bool | None = None,
    telemetry_enabled: bool = False,
    telemetry_path: str | None = None,
    report_enabled: bool | None = None,
    report_dir: str | None = None,
    evidence_rename_on_success: bool | None = None,
) -> AgentConfig:
    """Build an ``AgentConfig``. Any sub-config knob left as ``None`` keeps the model default."""
    llm_kwargs = _drop_none(
        extractor_model=extractor_model,
        description_quality_model=description_quality_model,
        novelty_judge_model=novelty_judge_model,
        api_key_env_var=api_key_env_var,
        extractor_max_tokens=extractor_max_tokens,
    )
    telemetry_kwargs = _drop_none(path=telemetry_path)
    report_kwargs = _drop_none(enabled=report_enabled, dir=report_dir)
    evidence_kwargs = _drop_none(rename_on_success=evidence_rename_on_success)
    extraction_kwargs = _drop_none(infer_tags=infer_tags)

    return AgentConfig(
        azure_devops=AzureDevOpsConfig(
            org_url=org_url,
            project=project,
            pat_env_var=pat_env_var,
        ),
        defaults=DefaultsConfig(
            area_path=area_path if area_path is not None else rf"{project}\MyArea",
            iteration_path=iteration_path if iteration_path is not None else project,
            relations=relations or [],
        ),
        title=TitleConfig(prepend=prepend, require_subtype_tag=require_subtype_tag),
        duplicate_detection=duplicate_detection or DuplicateDetectionConfig(),
        embedding=embedding or EmbeddingConfig(),
        llm=LlmConfig(**llm_kwargs),
        retry=RetryConfig(extraction_max_attempts=extraction_max_attempts),
        telemetry=TelemetryConfig(enabled=telemetry_enabled, **telemetry_kwargs),
        extraction=ExtractionConfig(**extraction_kwargs),
        report=ReportConfig(**report_kwargs),
        evidence=EvidenceConfig(**evidence_kwargs),
    )


def make_tcfg(*, work_item_type: str = DEFAULT_TYPE, **config_overrides: Any) -> ResolvedTypeConfig:
    """Build the ``ResolvedTypeConfig`` the pipeline stages take.

    Goes through ``config.resolve_type`` rather than constructing the model
    directly, so tests exercise the real precedence chain and cannot drift from
    what production resolves.
    """
    return resolve_type(make_config(**config_overrides), work_item_type)


def _drop_none(**kwargs: Any) -> dict[str, Any]:
    return {k: v for k, v in kwargs.items() if v is not None}
