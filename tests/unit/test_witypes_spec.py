"""Conformance tests for the work item type registry and shipped specs.

Parametrized over ``available_types()``, so a new type inherits the whole suite
by existing — which is the point of the seam.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest
from pydantic import ValidationError

from workitem_agent.engine.rules import RULE_FNS
from workitem_agent.engine.shapers import SHAPERS
from workitem_agent.errors import ConfigError
from workitem_agent.witypes import (
    available_types,
    canonical_type,
    load_spec,
    resolve_prompt,
    type_aliases,
)
from workitem_agent.witypes.spec import LINT_NAMES, RULE_NAMES, FieldSpec, WorkItemTypeSpec

TYPES = available_types()
WITYPES_DIR = Path(__file__).parents[2] / "src" / "workitem_agent" / "witypes"


# ── registry ──────────────────────────────────────────────────────────────────


def test_registry_lists_the_shipped_types() -> None:
    """Adding a type is a data change, so this list grows without any code moving."""
    assert available_types() == ["bug", "feature", "product_backlog_item"]


def test_common_is_not_a_type() -> None:
    assert "common" not in available_types()


def test_unknown_slug_raises_config_error_listing_known_types() -> None:
    with pytest.raises(ConfigError) as exc:
        load_spec("no_such_type")
    assert "no_such_type" in str(exc.value)
    assert "product_backlog_item" in str(exc.value)


def test_load_spec_is_cached() -> None:
    assert load_spec("product_backlog_item") is load_spec("product_backlog_item")


# ── short forms (aliases) ─────────────────────────────────────────────────────


def test_every_alias_comes_from_a_spec_label() -> None:
    """Aliases are data, not a table code has to maintain."""
    for alias, slug in type_aliases().items():
        assert slug in available_types()
        assert load_spec(slug).label.lower() == alias


def test_no_alias_shadows_a_slug() -> None:
    """A canonical slug always wins, so a label can never redirect another type."""
    slugs = {slug.lower() for slug in available_types()}
    assert not slugs & set(type_aliases())


def test_the_pbi_label_is_accepted_as_a_type() -> None:
    assert canonical_type("PBI") == "product_backlog_item"
    assert canonical_type("pbi") == "product_backlog_item"
    assert canonical_type("  Pbi  ") == "product_backlog_item"


@pytest.mark.parametrize("slug", TYPES)
def test_a_slug_survives_canonicalisation_in_any_casing(slug: str) -> None:
    assert canonical_type(slug) == slug
    assert canonical_type(slug.upper()) == slug
    assert canonical_type(f"  {slug}  ") == slug


def test_an_unknown_type_is_returned_unchanged_for_the_caller_to_report() -> None:
    """argparse and load_spec already word the error; canonical_type must not eat it."""
    assert canonical_type("no_such_type") == "no_such_type"
    assert canonical_type("") == ""


def test_an_alias_shares_the_cached_spec_with_its_slug() -> None:
    assert load_spec("PBI") is load_spec("product_backlog_item")


# ── every shipped spec ────────────────────────────────────────────────────────


@pytest.mark.parametrize("slug", TYPES)
def test_spec_round_trips(slug: str) -> None:
    spec = load_spec(slug)
    assert spec.slug == slug
    assert spec.ado_name
    assert spec.label
    assert spec.fields, "a type with no fields cannot produce a work item"


@pytest.mark.parametrize("slug", TYPES)
def test_every_rule_name_has_an_implementation(slug: str) -> None:
    for spec_field in load_spec(slug).fields:
        for rule in spec_field.rules:
            assert rule.rule in RULE_FNS, f"{slug}.{spec_field.name}: no impl for {rule.rule}"


@pytest.mark.parametrize("slug", TYPES)
def test_every_shaper_name_has_an_implementation(slug: str) -> None:
    for spec_field in load_spec(slug).fields:
        assert spec_field.shaper in SHAPERS, f"{slug}.{spec_field.name}: {spec_field.shaper}"


@pytest.mark.parametrize("slug", TYPES)
def test_every_lint_name_is_known(slug: str) -> None:
    for spec_field in load_spec(slug).fields:
        assert set(spec_field.lint) <= LINT_NAMES


@pytest.mark.parametrize("slug", TYPES)
def test_required_extracted_fields_are_persisted(slug: str) -> None:
    """A field the LLM must produce is pointless unless it reaches ADO.

    Reaching ADO means either owning an ``ado_field`` or being composed into a
    field that does — a form offering one rich-text control for several concepts
    is the reason ``compose`` exists.
    """
    spec = load_spec(slug)
    composed = {section.field for f in spec.fields if f.ado_field for section in f.compose}
    for spec_field in spec.fields:
        if spec_field.required and spec_field.extract:
            assert spec_field.ado_field or spec_field.name in composed, (
                f"{slug}.{spec_field.name} has no ado_field and is composed into nothing"
            )


@pytest.mark.parametrize("slug", TYPES)
def test_unpersisted_fields_are_composed_into_a_persisted_one(slug: str) -> None:
    """No extracted field may fall off the edge — the whole point of the bug fix."""
    spec = load_spec(slug)
    composed = {section.field for f in spec.fields if f.ado_field for section in f.compose}
    orphans = [f.name for f in spec.extract_fields() if not f.ado_field and f.name not in composed]
    assert not orphans, f"{slug}: extracted but never persisted: {orphans}"


@pytest.mark.parametrize("slug", TYPES)
def test_narrative_and_title_fields_exist(slug: str) -> None:
    spec = load_spec(slug)
    assert spec.field(spec.narrative_field) is not None
    assert spec.field(spec.title_field) is not None


@pytest.mark.parametrize("slug", TYPES)
def test_every_extracted_field_has_a_prompt_partial(slug: str) -> None:
    spec = load_spec(slug)
    for spec_field in spec.extract_fields():
        assert resolve_prompt(spec, f"field_{spec_field.resolved_prompt_key()}").strip()


@pytest.mark.parametrize("slug", TYPES)
def test_type_preamble_prompt_exists(slug: str) -> None:
    assert resolve_prompt(load_spec(slug), "type").strip()


# ── the vocabulary is closed on both sides ────────────────────────────────────


def test_rule_vocabulary_and_implementations_match_exactly() -> None:
    assert set(RULE_FNS) == set(RULE_NAMES)


# ── PBI spec encodes today's behaviour ────────────────────────────────────────


def test_pbi_field_order_matches_the_ado_patch_order() -> None:
    """Patch order is what lets the parity gate diff patch documents byte for byte."""
    spec = load_spec("product_backlog_item")
    assert [f.name for f in spec.fields] == [
        "title",
        "description",
        "acceptance_criteria",
        "area_path",
        "iteration_path",
        "tags",
    ]


def test_pbi_ado_field_map_matches_todays_patch_document() -> None:
    spec = load_spec("product_backlog_item")
    assert [(f.name, f.ado_field) for f in spec.persisted_fields()] == [
        ("title", "System.Title"),
        ("description", "System.Description"),
        ("acceptance_criteria", "Microsoft.VSTS.Common.AcceptanceCriteria"),
        ("area_path", "System.AreaPath"),
        ("iteration_path", "System.IterationPath"),
        ("tags", "System.Tags"),
    ]


def test_pbi_extracts_exactly_the_four_fields_the_tool_schema_has_today() -> None:
    spec = load_spec("product_backlog_item")
    assert [f.name for f in spec.extract_fields()] == [
        "title",
        "description",
        "acceptance_criteria",
        "tags",
    ]
    assert spec.extract_required_keys() == {"title", "description", "acceptance_criteria"}


def test_pbi_tool_schema_carries_no_field_descriptions_yet() -> None:
    """Today's tool schema is bare `{"type": ...}`; keep it that way for parity."""
    spec = load_spec("product_backlog_item")
    assert all(not f.llm_description for f in spec.extract_fields())


def test_pbi_paths_are_config_sourced_not_extracted() -> None:
    spec = load_spec("product_backlog_item")
    for name in ("area_path", "iteration_path"):
        spec_field = spec.field(name)
        assert spec_field is not None
        assert spec_field.extract is False


def test_pbi_only_tags_is_omitted_when_empty() -> None:
    """Today only the Tags op is conditional; AcceptanceCriteria emits <ul></ul>."""
    spec = load_spec("product_backlog_item")
    assert [f.name for f in spec.fields if f.omit_if_empty] == ["tags"]


def test_pbi_requires_a_subtype_tag_by_default() -> None:
    assert load_spec("product_backlog_item").defaults.require_subtype_tag is True


def test_pbi_dup_search_stays_within_its_own_type_for_now() -> None:
    assert load_spec("product_backlog_item").dup_search_types == ["Product Backlog Item"]


def test_label_renders_todays_pbi_wording_in_shared_messages() -> None:
    """The shared acceptance-criteria suggestion must read "this PBI" for a PBI."""
    spec = load_spec("product_backlog_item")
    ac = spec.field("acceptance_criteria")
    assert ac is not None
    suggestion = next(r.suggestion for r in ac.rules if r.rule == "non_empty_list")
    assert spec.render(suggestion) == (
        "What needs to be true for this PBI to be considered done? List one or more criteria."
    )


# ── loader error handling ─────────────────────────────────────────────────────


def test_include_of_unknown_shared_field_raises(tmp_path: Path) -> None:
    """Guards the most likely spec typo: naming a field common/fields.toml lacks."""
    from workitem_agent.witypes import _resolve_fields

    with pytest.raises(ConfigError) as exc:
        _resolve_fields("demo", ["title", "not_a_field"], {})
    assert "not_a_field" in str(exc.value)
    assert "Available shared fields" in str(exc.value)


def test_unknown_rule_name_is_rejected_when_parsing_a_field() -> None:
    """The rule union is closed, so a typo fails at load rather than mid-run."""
    with pytest.raises(ValidationError) as exc:
        FieldSpec(name="x", kind="string", rules=[{"rule": "no_such_rule"}])
    assert "no_such_rule" in str(exc.value) or "discriminator" in str(exc.value).lower()


def test_known_rule_missing_a_required_param_is_rejected() -> None:
    with pytest.raises(ValidationError, match="n"):
        FieldSpec(name="x", kind="string", rules=[{"rule": "min_words_each"}])  # needs n


def test_unknown_field_key_is_rejected() -> None:
    with pytest.raises(ValidationError, match="typoed_key"):
        FieldSpec(name="x", kind="string", typoed_key=True)


def test_unknown_spec_key_is_rejected() -> None:
    with pytest.raises(ValidationError, match="not_a_key"):
        WorkItemTypeSpec(slug="x", ado_name="X", label="X", not_a_key=1)


def test_narrative_field_must_name_a_real_field() -> None:
    from workitem_agent.witypes import _validate_spec

    spec = WorkItemTypeSpec(
        slug="demo",
        ado_name="Demo",
        label="Demo",
        fields=[FieldSpec(name="title", kind="string")],
        narrative_field="nope",
    )
    with pytest.raises(ConfigError, match="narrative_field"):
        _validate_spec(spec)


def test_duplicate_field_names_are_rejected() -> None:
    from workitem_agent.witypes import _validate_spec

    spec = WorkItemTypeSpec(
        slug="demo",
        ado_name="Demo",
        label="Demo",
        fields=[FieldSpec(name="title", kind="string"), FieldSpec(name="title", kind="string")],
        narrative_field="title",
        title_field="title",
    )
    with pytest.raises(ConfigError, match="duplicate field"):
        _validate_spec(spec)


def test_compose_from_an_unknown_field_is_rejected() -> None:
    """A typo'd section name would otherwise vanish silently at create time."""
    from workitem_agent.witypes import _validate_spec

    spec = WorkItemTypeSpec(
        slug="demo",
        ado_name="Demo",
        label="Demo",
        fields=[
            FieldSpec(name="title", kind="string"),
            FieldSpec(
                name="body",
                kind="html",
                ado_field="X.Body",
                compose=[{"field": "titel", "heading": "Title"}],
            ),
        ],
        narrative_field="title",
        title_field="title",
    )
    with pytest.raises(ConfigError, match="composes from 'titel'"):
        _validate_spec(spec)


def test_compose_from_itself_is_rejected() -> None:
    from workitem_agent.witypes import _validate_spec

    spec = WorkItemTypeSpec(
        slug="demo",
        ado_name="Demo",
        label="Demo",
        fields=[
            FieldSpec(name="title", kind="string"),
            FieldSpec(name="body", kind="html", ado_field="X.Body", compose=[{"field": "body"}]),
        ],
        narrative_field="title",
        title_field="title",
    )
    with pytest.raises(ConfigError, match="composes from itself"):
        _validate_spec(spec)


def test_value_for_returns_the_plain_value_when_nothing_is_composed() -> None:
    spec = load_spec("product_backlog_item")
    field = spec.field("title")
    assert field is not None
    assert spec.value_for(field, {"title": "A title"}.get) == "A title"


def test_value_for_drops_empty_sections() -> None:
    spec = load_spec("bug")
    field = spec.field("bug_body")
    assert field is not None
    values: dict[str, object] = {
        "description": "<p>narrative</p>",
        "repro_steps": ["Open the thing and look at it"],
        "expected_behavior": [],
        "actual_behavior": None,
    }
    assert spec.value_for(field, values.get) == [
        ("", "<p>narrative</p>"),
        ("Steps to reproduce", ["Open the thing and look at it"]),
    ]


# ── prompt resolution ─────────────────────────────────────────────────────────


def test_type_local_prompt_wins_over_common() -> None:
    """`type.md` exists only per type; a shared field partial falls back to common."""
    spec = load_spec("product_backlog_item")
    assert "Product Backlog Item" in resolve_prompt(spec, "type")
    assert "**title**" in resolve_prompt(spec, "field_title")


def test_resolve_prompt_strips_the_bookkeeping_header() -> None:
    text = resolve_prompt(load_spec("product_backlog_item"), "field_title")
    assert "<!--" not in text
    assert "version:" not in text


def test_missing_prompt_raises_with_the_paths_searched() -> None:
    spec = load_spec("product_backlog_item")
    with pytest.raises(ConfigError) as exc:
        resolve_prompt(spec, "field_nonexistent")
    assert "common" in str(exc.value)


@pytest.mark.parametrize("bad", ["../secrets", "a\\b", "", "/etc/passwd"])
def test_resolve_prompt_rejects_path_traversal(bad: str) -> None:
    """Prompt names come from spec data, so treat them as untrusted input."""
    spec = load_spec("product_backlog_item")
    with pytest.raises(ConfigError, match="Invalid prompt name"):
        resolve_prompt(spec, bad)


# Phase 1 kept the partials verbatim-identical to the monolithic prompts/extract.md
# and a test here policed the copies. Phase 3A deleted that prompt and composes from
# the partials instead, so parity now lives in tests/unit/test_prompt_composition.py,
# measured against the frozen fixture rather than a live duplicate.


def test_every_prompt_file_carries_a_version_header() -> None:
    """bump_prompts.py stamps these; a missing header means it was never tracked."""
    root = Path(__file__).parents[2] / "src" / "workitem_agent" / "witypes"
    prompts = sorted(root.rglob("prompts/*.md"))
    assert prompts, "expected prompt partials under witypes/"
    for path in prompts:
        head = path.read_text(encoding="utf-8")
        assert head.lstrip().startswith("<!--"), f"{path.name} has no header block"


def test_shipped_spec_toml_files_parse_as_toml() -> None:
    root = Path(__file__).parents[2] / "src" / "workitem_agent" / "witypes"
    for path in sorted(root.rglob("*.toml")):
        with path.open("rb") as fh:
            assert tomllib.load(fh) is not None
