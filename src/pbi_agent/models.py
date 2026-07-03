"""Pydantic data models for pbi-agent."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, Field

# ── Linter models (DESIGN §7.1) ──────────────────────────────────────────────


class LinterFinding(BaseModel):
    field: str
    rule: str
    snippet: str


class LinterResult(BaseModel):
    ok: bool
    findings: list[LinterFinding] = Field(default_factory=list)


# ── Validation models (DESIGN §7.3, §7.4) ────────────────────────────────────


class DescriptionQualityResult(BaseModel):
    covers_what: bool
    covers_where: bool
    covers_expected_vs_actual: bool
    missing_aspects: list[str] = Field(default_factory=list)
    suggested_prompt: str = ""


class FieldError(BaseModel):
    field: str
    message: str
    suggestion: str | None = None


class ValidationResult(BaseModel):
    ok: bool
    errors: list[FieldError] = Field(default_factory=list)
    warnings: list[FieldError] = Field(default_factory=list)


# ── Relation model (DESIGN §6) ────────────────────────────────────────────────


class Relation(BaseModel):
    """A link from the new PBI to another work item.

    `relation` is a friendly alias (e.g. "parent", "related") or a raw ADO link
    type reference name; resolved via pbi_agent.relations.resolve_relation_type.
    """

    id: int
    relation: str = "related"


# ── Draft model (DESIGN §8.2) ─────────────────────────────────────────────────


class Draft(BaseModel):
    title: str
    description: str
    acceptance_criteria: list[str] = Field(default_factory=list)
    area_path: str
    iteration_path: str
    tags: list[str] = Field(default_factory=list)
    relations: list[Relation] = Field(default_factory=list)
    attachments: list[str] = Field(default_factory=list)


# ── MissingField (DESIGN §8.2) ────────────────────────────────────────────────


class MissingField(BaseModel):
    field: str
    reason: str
    prompt: str


# ── DraftResponse (DESIGN §8.2) ───────────────────────────────────────────────


class DraftResponse(BaseModel):
    status: Literal["needs_info", "ready"]
    draft: Draft | None = None
    missing: list[MissingField] = Field(default_factory=list)
    warnings: list[FieldError] = Field(default_factory=list)


# ── SubmitResponse shapes (DESIGN §8.3) ──────────────────────────────────────


class WeakMatch(BaseModel):
    id: int
    title: str
    similarity: float
    url: str


class SubmitResponseCreated(BaseModel):
    status: Literal["created"]
    pbi_id: int
    url: str
    title: str
    weak_matches: list[WeakMatch] = Field(default_factory=list)


class SubmitResponseAppended(BaseModel):
    status: Literal["duplicate_appended"]
    pbi_id: int
    url: str
    similarity: float
    comment_added: str


class SubmitResponseNoAction(BaseModel):
    status: Literal["duplicate_no_new_info"]
    pbi_id: int
    url: str
    similarity: float
    reason: str


type SubmitResponse = SubmitResponseCreated | SubmitResponseAppended | SubmitResponseNoAction

# Discriminated union for Pydantic deserialization
SubmitResponseAnnotated = Annotated[
    SubmitResponseCreated | SubmitResponseAppended | SubmitResponseNoAction,
    Field(discriminator="status"),
]


# ── SearchResponse (DESIGN §8.4) ──────────────────────────────────────────────


class SearchCandidate(BaseModel):
    id: int
    title: str
    similarity: float
    url: str


class SearchResponse(BaseModel):
    query: str
    candidates: list[SearchCandidate] = Field(default_factory=list)


# ── Configuration models (DESIGN §4.2) ───────────────────────────────────────


class AzureDevOpsConfig(BaseModel):
    org_url: str
    project: str
    pat_env_var: str = "ADO_PAT"


class DefaultsConfig(BaseModel):
    area_path: str
    iteration_path: str
    relations: list[Relation] = Field(default_factory=list)


class TitleConfig(BaseModel):
    prepend: str = ""
    require_subtype_tag: bool = True


class DuplicateDetectionConfig(BaseModel):
    mode: Literal["semantic", "lexical"] = "semantic"
    strong_match_threshold: float = 0.85
    weak_match_threshold: float = 0.65
    search_scope: Literal["area_path", "project"] = "area_path"
    max_candidates: int = 50


class EmbeddingConfig(BaseModel):
    provider: Literal["local", "voyage", "openai"] = "local"
    model: str = "all-MiniLM-L6-v2"
    api_key_env_var: str = ""


class LlmConfig(BaseModel):
    extractor_model: str = "claude-opus-4-7"
    description_quality_model: str = "claude-sonnet-4-6"
    novelty_judge_model: str = "claude-sonnet-4-6"
    api_key_env_var: str = "ANTHROPIC_API_KEY"
    # Output-token cap for the extractor. A full PBI (HTML description + embedded
    # evidence excerpts + acceptance criteria) can be large; too low a cap
    # truncates the reply and yields a partially-parsed tool input (missing
    # fields). Extraction streams the reply so a large cap won't hit HTTP
    # timeouts. See DESIGN §3.4.
    extractor_max_tokens: int = 16384


class RetryConfig(BaseModel):
    extraction_max_attempts: int = 2


class TelemetryConfig(BaseModel):
    path: str = ""
    enabled: bool = True


class ExtractionConfig(BaseModel):
    infer_tags: bool = False


class ReportConfig(BaseModel):
    enabled: bool = True
    dir: str = "results"  # relative to the current working directory


class AgentConfig(BaseModel):
    azure_devops: AzureDevOpsConfig
    defaults: DefaultsConfig
    title: TitleConfig = Field(default_factory=TitleConfig)
    duplicate_detection: DuplicateDetectionConfig = Field(default_factory=DuplicateDetectionConfig)
    embedding: EmbeddingConfig = Field(default_factory=EmbeddingConfig)
    llm: LlmConfig = Field(default_factory=LlmConfig)
    retry: RetryConfig = Field(default_factory=RetryConfig)
    telemetry: TelemetryConfig = Field(default_factory=TelemetryConfig)
    extraction: ExtractionConfig = Field(default_factory=ExtractionConfig)
    report: ReportConfig = Field(default_factory=ReportConfig)
