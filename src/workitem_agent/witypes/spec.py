"""Work item type specifications — the data model behind ``witypes/*/spec.toml``.

This module declares the *vocabulary*: which rule primitives exist, what
parameters each takes, and how a type's fields are described. It contains no
behaviour. Implementations live in ``engine/rules.py`` (rule primitives) and
``engine/shapers.py`` (draft value → ADO field value), keyed by the same names;
``tests/unit/test_witypes_spec.py`` asserts the two sides stay in step.

The rule list is a **closed discriminated union**: an unrecognised ``rule`` name,
or a known rule missing a required parameter, fails when the spec is loaded
rather than halfway through a run.

See DESIGN §6.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from workitem_agent.errors import ConfigError

# ── Field kinds ───────────────────────────────────────────────────────────────

FieldKind = Literal["string", "html", "string_list", "int"]
Severity = Literal["error", "warning"]

LIST_KINDS: frozenset[str] = frozenset({"string_list"})


# ── Rule primitives (DESIGN §6.2) ─────────────────────────────────────────────


class _RuleBase(BaseModel):
    """Common shape for every rule.

    ``message`` / ``suggestion`` override the primitive's built-in text. Both
    support one placeholder, ``{label}``, which renders the owning type's
    user-facing label — so shared field definitions can carry per-type wording
    without being duplicated per type.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    severity: Severity = "error"
    message: str = ""
    suggestion: str = ""


class LengthBetween(_RuleBase):
    """Field's stripped length must fall within [min, max]."""

    rule: Literal["length_between"]
    min: int
    max: int


class BracketSubtypeAfterPrepend(_RuleBase):
    """Title must carry a non-empty ``[Tag]`` after the configured prepend.

    A no-op when the resolved config sets ``require_subtype_tag = false``.
    """

    rule: Literal["bracket_subtype_after_prepend"]


class MinChars(_RuleBase):
    """Field's stripped length must be at least ``min``."""

    rule: Literal["min_chars"]
    min: int


class PlainTermsOpener(_RuleBase):
    """Description should open with an "In plain terms" section (DESIGN §7.2)."""

    rule: Literal["plain_terms_opener"]
    severity: Severity = "warning"


class LlmDescriptionQuality(_RuleBase):
    """Ask an LLM judge whether the narrative covers the required aspects."""

    rule: Literal["llm_description_quality"]
    prompt: str = "description_quality"


class NonEmptyList(_RuleBase):
    """List field must hold at least one non-blank item."""

    rule: Literal["non_empty_list"]


class MinWordsEach(_RuleBase):
    """Every item of a list field must contain at least ``n`` words."""

    rule: Literal["min_words_each"]
    n: int


class NonEmptyString(_RuleBase):
    """Field must be a non-blank string."""

    rule: Literal["non_empty_string"]


class TagCharset(_RuleBase):
    """Each tag must be alphanumeric-plus-spaces and at most ``max_len`` long."""

    rule: Literal["tag_charset"]
    max_len: int = 40
    severity: Severity = "warning"


RuleSpec = Annotated[
    LengthBetween
    | BracketSubtypeAfterPrepend
    | MinChars
    | PlainTermsOpener
    | LlmDescriptionQuality
    | NonEmptyList
    | MinWordsEach
    | NonEmptyString
    | TagCharset,
    Field(discriminator="rule"),
]

#: Every rule name the vocabulary admits. ``engine.rules.RULE_FNS`` must cover
#: exactly this set — asserted by test_witypes_spec.
RULE_NAMES: frozenset[str] = frozenset(
    {
        "length_between",
        "bracket_subtype_after_prepend",
        "min_chars",
        "plain_terms_opener",
        "llm_description_quality",
        "non_empty_list",
        "min_words_each",
        "non_empty_string",
        "tag_charset",
    }
)

#: Lint rule names a field may opt into, beyond the universal deny-list that
#: ``engine/linter.py`` applies to every lintable field.
LINT_NAMES: frozenset[str] = frozenset({"no_duplicate_items"})


# ── Field spec ────────────────────────────────────────────────────────────────


class ComposeSection(BaseModel):
    """One section of a composed field: which field supplies it, under what heading.

    An empty ``heading`` means the section's value is emitted as-is — used when
    the source field already carries its own heading markup.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    field: str
    heading: str = ""


class FieldSpec(BaseModel):
    """One field of a work item type: where it lives, how it is checked, shaped, prompted."""

    model_config = ConfigDict(extra="forbid")

    name: str
    kind: FieldKind
    label: str = ""
    """User-facing name used in validation messages. Defaults to ``name``."""

    item_label: str = "Item"
    """Singular noun for one element of a list field ("Criterion", "Step")."""

    ado_field: str = ""
    """ADO reference name. Empty means the field is not persisted directly."""

    required: bool = False
    """Whether the LLM must return it, and whether the linter flags it empty.

    Emptiness *validation* is expressed as rules (``non_empty_list``,
    ``non_empty_string``, ``min_chars``) rather than derived from this flag, so
    each field keeps exactly one error message for being empty.
    """

    extract: bool = True
    """Whether the field appears in the extractor's tool schema."""

    lintable: bool = True
    shaper: str = "text"
    omit_if_empty: bool = False
    """Skip the ADO patch operation entirely when the value is empty."""

    compose: list[ComposeSection] = Field(default_factory=list)
    """Other fields whose values make up this one, in render order.

    An ADO form sometimes offers a single rich-text control where the type
    really has several concepts (narrative, steps, expected, actual). Rather
    than merge them into one unvalidated blob, each keeps its own field — with
    its own rules and preview — and a non-extracted field with an ``ado_field``
    composes them at patch time. Empty when the field carries its own value.
    """

    rules: list[RuleSpec] = Field(default_factory=list)
    lint: list[str] = Field(default_factory=list)
    prompt_key: str = ""
    """Basename of the prompt partial describing this field. Defaults to ``name``."""

    preview_label: str = ""
    """Prefix used when previewing the value on the CLI ("AC", "Repro")."""

    missing_prompt: str = ""
    """Question shown to the user when the field is missing (needs_info)."""

    llm_description: str = ""
    default: str | int | None = None

    def resolved_label(self) -> str:
        return self.label or self.name

    def resolved_prompt_key(self) -> str:
        return self.prompt_key or self.name

    def is_list(self) -> bool:
        return self.kind in LIST_KINDS


# ── Type spec ─────────────────────────────────────────────────────────────────


class SpecDefaults(BaseModel):
    """Per-type default knobs — level 4 of the config precedence chain (DESIGN §4.3).

    ``None`` means "no opinion, inherit from the global config block".
    """

    model_config = ConfigDict(extra="forbid")

    require_subtype_tag: bool | None = None
    title_prepend: str | None = None
    title_subtype_examples: list[str] | None = None


class WorkItemTypeSpec(BaseModel):
    """Everything that makes one ADO work item type different from another."""

    model_config = ConfigDict(extra="forbid")

    slug: str
    """Registry key and ``--type`` value, e.g. ``product_backlog_item``."""

    ado_name: str
    """The ADO work item type name, e.g. ``Product Backlog Item``."""

    label: str
    """Short user-facing name used in messages and prompts, e.g. ``PBI``."""

    include: list[str] = Field(default_factory=list)
    """Field names pulled from ``common/fields.toml``, in patch order."""

    fields: list[FieldSpec] = Field(default_factory=list)
    """Fully resolved fields, in patch order. Populated by the registry loader."""

    narrative_field: str = "description"
    """Field the LLM quality judge inspects."""

    title_field: str = "title"
    dup_search_types: list[str] = Field(default_factory=list)
    """ADO type names to search when looking for duplicates."""

    constants: dict[str, str | int] = Field(default_factory=dict)
    """ADO fields set to a fixed value rather than extracted, keyed by reference name."""

    defaults: SpecDefaults = Field(default_factory=SpecDefaults)

    # ── lookups ───────────────────────────────────────────────────────────────

    def field(self, name: str) -> FieldSpec | None:
        return next((f for f in self.fields if f.name == name), None)

    def extract_fields(self) -> list[FieldSpec]:
        """Fields the LLM is asked to produce, in spec order."""
        return [f for f in self.fields if f.extract]

    def extract_required_keys(self) -> set[str]:
        """Names the extractor must see in the tool response."""
        return {f.name for f in self.fields if f.extract and f.required}

    def persisted_fields(self) -> list[FieldSpec]:
        """Fields that map to an ADO field, in patch order."""
        return [f for f in self.fields if f.ado_field]

    def value_for(
        self, spec_field: FieldSpec, get: Callable[[str], object]
    ) -> object | list[tuple[str, object]]:
        """The draft value to shape for ``spec_field``.

        A plain field yields its own value. A composed field yields
        ``(heading, value)`` pairs in ``compose`` order, with empty sections
        dropped — so an entirely empty composition is ``[]`` and honours
        ``omit_if_empty`` like any other field. ``get`` is normally ``Draft.get``.
        """
        if not spec_field.compose:
            return get(spec_field.name)
        sections: list[tuple[str, object]] = []
        for section in spec_field.compose:
            value = get(section.field)
            if value:
                sections.append((section.heading, value))
        return sections

    def render(self, text: str) -> str:
        """Substitute ``{label}`` in rule messages and prompts."""
        return text.replace("{label}", self.label)

    # ── draft conformance ─────────────────────────────────────────────────────

    def validate_extras(self, names: Iterable[str]) -> None:
        """Raise when a draft carries an ``extras`` key this type does not define.

        ``Draft`` itself cannot do this check: it must not import the type
        registry (see the architecture invariants in CLAUDE.md), so a typo'd key
        would otherwise be stored silently and vanish at create time. This turns
        it into an error at the one boundary that holds a resolved spec.
        """
        unknown = sorted(set(names) - {f.name for f in self.fields})
        if unknown:
            known = ", ".join(f.name for f in self.fields)
            raise ConfigError(
                f"Draft for '{self.slug}' carries field(s) this type does not define: "
                f"{', '.join(unknown)}. Known fields: {known}."
            )

    def text_pairs(self, get: Callable[[str], object]) -> list[tuple[str, str]]:
        """Flatten every lintable field into ``(field name, text)`` pairs.

        List fields contribute one pair per item, so the linter's deny-list rules
        run over each element separately. ``get`` is normally ``Draft.get``.
        """
        pairs: list[tuple[str, str]] = []
        for spec_field in self.fields:
            if not spec_field.lintable:
                continue
            value = get(spec_field.name)
            if value is None:
                continue
            if isinstance(value, list):
                pairs.extend((spec_field.name, str(item)) for item in value)
            else:
                pairs.append((spec_field.name, str(value)))
        return pairs
