"""Pydantic data models for workitem-agent."""

from __future__ import annotations

import urllib.parse
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator, model_validator

from workitem_agent.input_parser import _IMAGE_EXTS
from workitem_agent.witypes.spec import WorkItemTypeSpec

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
    """The judge's verdict — only what the validator acts on.

    The prompt still asks the model to reason through per-aspect coverage
    booleans, which improves the ``missing_aspects`` it lands on, but those
    booleans are read by nothing and are not modelled here: they are worded for
    a defect report ("expected vs actual") and would be wrong for a Feature,
    whose prompt names its own aspects.
    """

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
    """A link from the new work item to another one.

    `relation` is a friendly alias (e.g. "parent", "related") or a raw ADO link
    type reference name; resolved via workitem_agent.relations.resolve_relation_type.
    """

    id: int
    relation: str = "related"


# ── Attachment model (DESIGN §8.2, §10.7) ────────────────────────────────────


class Attachment(BaseModel):
    """An evidence file already uploaded to the ADO attachment store.

    ``url`` is the ADO attachment URL returned by the upload call — not a local
    path. ``name`` and ``is_image`` are kept alongside it so consumers can render
    a display name and decide between an inline <img> and a link, without having
    to re-derive either from the URL. The append path needs both (DESIGN §10.6),
    which is why a bare URL is no longer enough.
    """

    name: str
    url: str
    is_image: bool = False

    @classmethod
    def from_url(cls, url: str) -> Attachment:
        """Recover an Attachment from a bare ADO attachment URL.

        The upload response embeds the original file name in the ``fileName``
        query parameter, so a draft serialized as a plain list of URLs (the
        pre-Attachment shape) can still be read back.
        """
        query = urllib.parse.urlparse(url).query
        name = (urllib.parse.parse_qs(query).get("fileName") or [""])[0]
        if not name:
            name = urllib.parse.unquote(url.rsplit("/", 1)[-1].split("?", 1)[0])
        suffix = ("." + name.rsplit(".", 1)[-1]).lower() if "." in name else ""
        return cls(name=name, url=url, is_image=suffix in _IMAGE_EXTS)


# ── Draft model (DESIGN §8.2) ─────────────────────────────────────────────────


#: Universal value-bearing fields — every ADO work item type has them, so they stay
#: typed attributes instead of living in ``extras``. ``relations``/``attachments`` are
#: excluded because they are not spec fields and carry non-scalar values.
_UNIVERSAL_VALUE_FIELDS: frozenset[str] = frozenset(
    {"title", "description", "area_path", "iteration_path", "tags"}
)


class Draft(BaseModel):
    """A drafted work item, before submission.

    The universals above are typed because every ADO type has them. Per-type
    fields — acceptance criteria, repro steps, system info — live in ``extras``,
    keyed by the ``FieldSpec.name`` of the type named in ``work_item_type``.

    ``work_item_type`` is required with no default: MCP is stateless, so a submit
    call must be able to resolve the type spec from the draft alone. A default
    would quietly post a Bug draft to the Product Backlog Item endpoint.
    """

    model_config = ConfigDict(extra="forbid")

    work_item_type: str
    title: str
    description: str
    area_path: str
    iteration_path: str
    tags: list[str] = Field(default_factory=list)
    relations: list[Relation] = Field(default_factory=list)
    attachments: list[Attachment] = Field(default_factory=list)
    extras: dict[str, str | int | list[str]] = Field(default_factory=dict)

    @field_validator("attachments", mode="before")
    @classmethod
    def _coerce_attachments(cls, value: object) -> object:
        """Accept the legacy ``list[str]`` of URLs alongside the object form."""
        if isinstance(value, list):
            return [Attachment.from_url(v) if isinstance(v, str) else v for v in value]
        return value

    @model_validator(mode="before")
    @classmethod
    def _absorb_unknown_keys(cls, data: object) -> object:
        """Route non-universal top-level keys into ``extras``.

        Two callers depend on this. ``model_dump()`` emits ``acceptance_criteria``
        as a computed field, so a dump-then-validate round-trip — which MCP submit
        performs — hands it back at the top level. And a draft dict saved by an
        older build carries every field at the top level. Both land in ``extras``
        instead of tripping ``extra="forbid"``.
        """
        if not isinstance(data, dict):
            return data
        known = set(cls.model_fields)
        stray = {k: v for k, v in data.items() if k not in known}
        if not stray:
            return data
        declared_extras = data.get("extras") or {}
        if not isinstance(declared_extras, dict):
            return data
        # An explicit ``extras`` entry wins over a stray top-level key of the same name.
        merged = {**stray, **declared_extras}
        return {**{k: v for k, v in data.items() if k in known}, "extras": merged}

    def get(self, name: str) -> str | int | list[str] | None:
        """Read a field by spec name, whether it is a universal attribute or an extra.

        The single accessor that lets the validator, linter and ADO patch builder
        loop over ``spec.fields`` without knowing which side a field lives on.
        """
        if name in _UNIVERSAL_VALUE_FIELDS:
            value: str | int | list[str] = getattr(self, name)
            return value
        return self.extras.get(name)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def acceptance_criteria(self) -> list[str]:
        """Mirror of ``extras["acceptance_criteria"]``, kept so the dumped JSON shape
        is unchanged for callers written against the PBI-only build. Removed in
        Phase 7 along with the other back-compat aliases.
        """
        value = self.extras.get("acceptance_criteria", [])
        return [str(item) for item in value] if isinstance(value, list) else []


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
    work_item_type: str = ""


class CrossTypeMatch(BaseModel):
    """A strong match of a *different* ADO type than the item being created.

    Reported rather than acted on. Appending a Bug report into a Product Backlog
    Item's discussion would bury it under the wrong type, and dropping it as
    "no new info" would lose it outright, so the item is always created and the
    resemblance is surfaced here.
    """

    id: int
    title: str
    similarity: float
    url: str
    work_item_type: str = ""
    linked: bool = False
    """True when link_cross_type_matches added a `related` link to it."""


class _WorkItemRef(BaseModel):
    """The identity half of every submit response: which item, of which type.

    ``pbi_id`` survives as a computed mirror so a caller reading the dumped JSON
    keeps working. It is removed in Phase 7 with the other back-compat aliases.
    """

    work_item_id: int
    work_item_type: str
    url: str

    @computed_field  # type: ignore[prop-decorator]
    @property
    def pbi_id(self) -> int:
        return self.work_item_id


class SubmitResponseCreated(_WorkItemRef):
    status: Literal["created"]
    title: str
    weak_matches: list[WeakMatch] = Field(default_factory=list)
    cross_type_matches: list[CrossTypeMatch] = Field(default_factory=list)


class SubmitResponseAppended(_WorkItemRef):
    status: Literal["duplicate_appended"]
    similarity: float
    comment_added: str
    attachments_added: int = 0
    """How many evidence files were linked to the existing item alongside the
    comment. ``comment_added`` stays plain prose; the HTML body that carries the
    images lives only in the patch (DESIGN §10.6)."""


class SubmitResponseNoAction(_WorkItemRef):
    status: Literal["duplicate_no_new_info"]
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
    work_item_type: str = ""
    """ADO type name of the match ("Bug"), empty when ADO did not report one."""


class SearchResponse(BaseModel):
    query: str
    candidates: list[SearchCandidate] = Field(default_factory=list)


# ── Configuration models (DESIGN §4.2) ───────────────────────────────────────


class AzureDevOpsConfig(BaseModel):
    org_url: str
    project: str
    pat_env_var: str = "ADO_PAT"


class DefaultsConfig(BaseModel):
    work_item_type: str = "product_backlog_item"
    """Slug used when neither --type nor an MCP `type` argument is given."""

    area_path: str
    iteration_path: str
    relations: list[Relation] = Field(default_factory=list)


class TitleConfig(BaseModel):
    prepend: str = ""
    require_subtype_tag: bool = True

    subtype_examples: list[str] = Field(default_factory=list)
    """Subtype tags the extractor should prefer when one of them fits.

    A preference, not a schema: nothing validates the tag the model actually
    picks, by design (see DESIGN §7.2), and it may coin its own when none of
    these describes the issue. Keep the list representative — a list of one
    becomes the fallback tag for every input the model cannot place. Empty
    leaves the extractor with no vocabulary at all.
    """


class DuplicateDetectionConfig(BaseModel):
    strong_match_threshold: float = 0.85
    weak_match_threshold: float = 0.65
    max_candidates: int = 50

    type_scope: Literal["same_type", "all_configured", "any"] = "all_configured"
    """Which ADO types the duplicate search covers.

    ``same_type`` searches only the type being created; ``all_configured`` (the
    default) searches every enabled type's ``dup_search_types``; ``any`` drops
    the type filter entirely. Searching widely is safe because a match in
    another type never causes an append — see ``link_cross_type_matches``.
    """

    link_cross_type_matches: bool = False
    """Add a `related` link from the new item to any strong cross-type match."""


class EmbeddingConfig(BaseModel):
    provider: Literal["local", "voyage", "openai"] = "local"
    model: str = "all-MiniLM-L6-v2"
    api_key_env_var: str = ""


class LlmConfig(BaseModel):
    extractor_model: str = "claude-opus-4-7"
    description_quality_model: str = "claude-sonnet-4-6"
    novelty_judge_model: str = "claude-sonnet-4-6"
    api_key_env_var: str = "ANTHROPIC_API_KEY"
    # Output-token cap for the extractor. A full work item (HTML description + embedded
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


class EvidenceConfig(BaseModel):
    """What the CLI does to the evidence directory after a successful submit.

    ``rename_on_success`` renames it to '<work item ID> - <original name>'
    (DESIGN §5.3). False leaves the folder exactly as the user named it.
    """

    rename_on_success: bool = True


# ── Per-type overrides (DESIGN §4.2) ─────────────────────────────────────────
#
# Every field is optional with an explicit None sentinel meaning "no opinion,
# inherit from the global block". Deliberately *not* pydantic's
# `model_fields_set` introspection: the sentinel is visible in the type, trivial
# to test, and survives round-tripping through a dict.


class TitleOverride(BaseModel):
    prepend: str | None = None
    require_subtype_tag: bool | None = None
    subtype_examples: list[str] | None = None


class DuplicateDetectionOverride(BaseModel):
    strong_match_threshold: float | None = None
    weak_match_threshold: float | None = None
    max_candidates: int | None = None
    type_scope: Literal["same_type", "all_configured", "any"] | None = None
    link_cross_type_matches: bool | None = None


class ExtractionOverride(BaseModel):
    infer_tags: bool | None = None


class LlmOverride(BaseModel):
    extractor_model: str | None = None
    description_quality_model: str | None = None
    novelty_judge_model: str | None = None
    extractor_max_tokens: int | None = None


class TypeOverrideConfig(BaseModel):
    """A `[types.<slug>]` table. Everything optional; absent means "inherit"."""

    enabled: bool = True
    area_path: str | None = None
    iteration_path: str | None = None
    relations: list[Relation] | None = None
    dup_search_types: list[str] | None = None
    constants: dict[str, str | int] | None = None
    """ADO fields set to a fixed value on create, keyed by reference name."""

    title: TitleOverride | None = None
    duplicate_detection: DuplicateDetectionOverride | None = None
    extraction: ExtractionOverride | None = None
    llm: LlmOverride | None = None


class ResolvedTypeConfig(BaseModel):
    """Everything one run needs about its work item type, already resolved.

    Produced by ``config.resolve_type``; never parsed from TOML. Downstream
    stages read this instead of reaching into ``AgentConfig``, which is what
    keeps "per type" confined to one function and one object rather than a slug
    threaded through ten signatures.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    spec: WorkItemTypeSpec
    area_path: str
    iteration_path: str
    relations: list[Relation] = Field(default_factory=list)
    title: TitleConfig = Field(default_factory=TitleConfig)
    duplicate_detection: DuplicateDetectionConfig = Field(default_factory=DuplicateDetectionConfig)
    extraction: ExtractionConfig = Field(default_factory=ExtractionConfig)
    llm: LlmConfig = Field(default_factory=LlmConfig)
    dup_search_types: list[str] = Field(default_factory=list)
    """This type's own ADO names — what ``same_type`` scope searches."""

    search_types: list[str] = Field(default_factory=list)
    """The effective search set after ``type_scope`` is applied. Empty means
    "no type filter", which is what ``type_scope = "any"`` asks for."""
    constants: dict[str, str | int] = Field(default_factory=dict)

    @property
    def slug(self) -> str:
        return self.spec.slug

    @property
    def ado_name(self) -> str:
        return self.spec.ado_name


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
    evidence: EvidenceConfig = Field(default_factory=EvidenceConfig)
    types: dict[str, TypeOverrideConfig] = Field(default_factory=dict)

    @field_validator("types")
    @classmethod
    def _reject_unknown_type_slugs(
        cls, value: dict[str, TypeOverrideConfig]
    ) -> dict[str, TypeOverrideConfig]:
        """A `[types.buug]` typo must fail at startup, not be silently ignored."""
        from workitem_agent.witypes import available_types

        known = available_types()
        unknown = sorted(set(value) - set(known))
        if unknown:
            raise ValueError(
                f"unknown work item type(s) in [types]: {', '.join(unknown)}. "
                f"Available types: {', '.join(known)}"
            )
        return value
