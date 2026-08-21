"""The 5-level per-type precedence chain (DESIGN §4.3).

    CLI flag / MCP argument
      > [types.<slug>].<key>
      > global [defaults] / [title] / ...
      > the spec's own [defaults] block
      > the pydantic model default

Every knob that can differ per type gets a case per level, because a precedence
bug is silent: the run succeeds and writes the item to the wrong place.
"""

from __future__ import annotations

import pytest

from tests.conftest import make_config
from workitem_agent.config import resolve_slug, resolve_type
from workitem_agent.errors import ConfigError
from workitem_agent.models import (
    AgentConfig,
    DuplicateDetectionOverride,
    ExtractionOverride,
    LlmOverride,
    Relation,
    TitleOverride,
    TypeOverrideConfig,
)

PBI = "product_backlog_item"


def cfg_with_type(**override_kwargs: object) -> AgentConfig:
    """A config whose [types.product_backlog_item] table sets the given keys."""
    config = make_config(prepend="[Global]", area_path=r"Global\Area", iteration_path="Global")
    config.types = {PBI: TypeOverrideConfig(**override_kwargs)}  # type: ignore[arg-type]
    return config


# ── choosing the slug ─────────────────────────────────────────────────────────


def test_slug_defaults_to_the_configured_type() -> None:
    assert resolve_slug(make_config()) == PBI


def test_slug_comes_from_the_override_when_given() -> None:
    assert resolve_slug(make_config(), {"work_item_type": PBI}) == PBI


def test_unknown_slug_is_a_config_error_listing_the_known_types() -> None:
    with pytest.raises(ConfigError) as exc:
        resolve_type(make_config(), "no_such_type")
    assert "no_such_type" in str(exc.value)
    assert PBI in str(exc.value)


def test_a_disabled_type_cannot_be_used() -> None:
    config = cfg_with_type(enabled=False)
    with pytest.raises(ConfigError, match="disabled"):
        resolve_type(config, PBI)


# ── short forms resolve to the canonical slug ─────────────────────────────────


def test_a_short_form_override_resolves_to_the_canonical_slug() -> None:
    assert resolve_slug(make_config(), {"work_item_type": "PBI"}) == PBI


def test_a_short_form_in_the_config_default_resolves_too() -> None:
    """A hand-written [defaults].work_item_type bypasses argparse entirely."""
    config = make_config()
    config.defaults.work_item_type = "pbi"
    assert resolve_slug(config) == PBI


def test_a_short_form_still_picks_up_the_per_type_table() -> None:
    """The [types.<slug>] lookup is keyed on the slug, so canonicalising must come first."""
    config = cfg_with_type(area_path=r"Type\Area")
    assert resolve_type(config, "PBI").area_path == r"Type\Area"
    assert resolve_type(config, "PBI").spec.slug == PBI


def test_a_disabled_type_is_rejected_under_its_short_form() -> None:
    config = cfg_with_type(enabled=False)
    with pytest.raises(ConfigError, match="disabled"):
        resolve_type(config, "PBI")


# ── area_path / iteration_path ────────────────────────────────────────────────


def test_area_path_falls_back_to_the_global_default() -> None:
    config = make_config(area_path=r"Global\Area")
    assert resolve_type(config, PBI).area_path == r"Global\Area"


def test_per_type_area_path_beats_the_global_default() -> None:
    config = cfg_with_type(area_path=r"Type\Area")
    assert resolve_type(config, PBI).area_path == r"Type\Area"


def test_override_area_path_beats_the_per_type_table() -> None:
    config = cfg_with_type(area_path=r"Type\Area")
    resolved = resolve_type(config, PBI, {"area_path": r"Flag\Area"})
    assert resolved.area_path == r"Flag\Area"


def test_iteration_path_follows_the_same_chain() -> None:
    config = cfg_with_type(iteration_path="Type\\Sprint")
    assert resolve_type(config, PBI).iteration_path == "Type\\Sprint"
    assert resolve_type(config, PBI, {"iteration_path": "Flag"}).iteration_path == "Flag"


# ── relations ─────────────────────────────────────────────────────────────────


def test_relations_fall_back_to_the_global_default() -> None:
    config = make_config(relations=[Relation(id=1, relation="parent")])
    assert [r.id for r in resolve_type(config, PBI).relations] == [1]


def test_per_type_relations_replace_rather_than_extend() -> None:
    config = make_config(relations=[Relation(id=1, relation="parent")])
    config.types = {PBI: TypeOverrideConfig(relations=[Relation(id=2, relation="affects")])}
    assert [r.id for r in resolve_type(config, PBI).relations] == [2]


def test_an_empty_relations_override_clears_links_rather_than_falling_back() -> None:
    """`--relations ""` means "no links", which is a value, not an absence."""
    config = make_config(relations=[Relation(id=1, relation="parent")])
    assert resolve_type(config, PBI, {"relations": []}).relations == []


def test_an_empty_per_type_relations_table_also_clears_links() -> None:
    config = make_config(relations=[Relation(id=1, relation="parent")])
    config.types = {PBI: TypeOverrideConfig(relations=[])}
    assert resolve_type(config, PBI).relations == []


# ── title ─────────────────────────────────────────────────────────────────────


def test_title_prepend_falls_back_to_the_global_block() -> None:
    assert resolve_type(make_config(prepend="[Global]"), PBI).title.prepend == "[Global]"


def test_per_type_title_prepend_wins() -> None:
    config = cfg_with_type(title=TitleOverride(prepend="[Type]"))
    assert resolve_type(config, PBI).title.prepend == "[Type]"


def _config_from_toml_dict(**extra: object) -> AgentConfig:
    """Parse a config the way load_config does, so `model_fields_set` is honest.

    The precedence chain distinguishes "the file set this" from "the model
    defaulted it", which only holds for configs built from raw input — the test
    factory always passes every key explicitly.
    """
    return AgentConfig.model_validate(
        {
            "azure_devops": {"org_url": "https://dev.azure.com/test", "project": "TestProject"},
            "defaults": {"area_path": r"TestProject\MyArea", "iteration_path": "TestProject"},
            **extra,
        }
    )


def test_require_subtype_tag_uses_the_specs_default_when_the_config_is_silent() -> None:
    """Level 4 of the chain: the PBI spec ships require_subtype_tag = true.

    A model default must not shadow this, or a type could never express its own
    opinion about a knob the config file leaves unset.
    """
    config = _config_from_toml_dict()
    assert "require_subtype_tag" not in config.title.model_fields_set
    assert resolve_type(config, PBI).title.require_subtype_tag is True


def test_an_explicit_global_setting_beats_the_specs_default() -> None:
    config = _config_from_toml_dict(title={"require_subtype_tag": False})
    assert resolve_type(config, PBI).title.require_subtype_tag is False


def test_per_type_setting_beats_an_explicit_global_setting() -> None:
    config = _config_from_toml_dict(
        title={"require_subtype_tag": False},
        types={PBI: {"title": {"require_subtype_tag": True}}},
    )
    assert resolve_type(config, PBI).title.require_subtype_tag is True


def test_subtype_examples_default_to_none_at_all() -> None:
    """No spec ships examples, so a silent config must produce a bare prompt.

    Anything else reinstates the fallback tag this knob exists to remove.
    """
    config = _config_from_toml_dict()
    assert resolve_type(config, PBI).title.subtype_examples == []


def test_subtype_examples_follow_the_same_precedence_as_prepend() -> None:
    config = _config_from_toml_dict(title={"subtype_examples": ["Bug", "UI"]})
    assert resolve_type(config, PBI).title.subtype_examples == ["Bug", "UI"]

    config = _config_from_toml_dict(
        title={"subtype_examples": ["Bug", "UI"]},
        types={PBI: {"title": {"subtype_examples": ["Crash"]}}},
    )
    assert resolve_type(config, PBI).title.subtype_examples == ["Crash"]


def test_an_empty_subtype_examples_list_is_a_real_value_not_an_absence() -> None:
    """`subtype_examples = []` means "show none", and must not fall through."""
    config = _config_from_toml_dict(
        title={"subtype_examples": ["Bug", "UI"]},
        types={PBI: {"title": {"subtype_examples": []}}},
    )
    assert resolve_type(config, PBI).title.subtype_examples == []


# ── partial block overrides ───────────────────────────────────────────────────


def test_a_partial_override_keeps_the_unset_keys_of_the_global_block() -> None:
    """Overriding one threshold must not reset the others to model defaults."""
    config = cfg_with_type(
        duplicate_detection=DuplicateDetectionOverride(strong_match_threshold=0.95)
    )
    resolved = resolve_type(config, PBI)
    assert resolved.duplicate_detection.strong_match_threshold == 0.95
    assert resolved.duplicate_detection.weak_match_threshold == 0.65
    assert resolved.duplicate_detection.max_candidates == 50


def test_per_type_llm_model_override() -> None:
    config = cfg_with_type(llm=LlmOverride(extractor_model="claude-opus-4-7"))
    resolved = resolve_type(config, PBI)
    assert resolved.llm.extractor_model == "claude-opus-4-7"
    assert resolved.llm.api_key_env_var == "ANTHROPIC_API_KEY"


def test_per_type_extraction_override() -> None:
    config = cfg_with_type(extraction=ExtractionOverride(infer_tags=True))
    assert resolve_type(config, PBI).extraction.infer_tags is True


def test_an_empty_override_table_changes_nothing() -> None:
    """`[types.product_backlog_item]` with no keys must be a no-op."""
    base = make_config(prepend="[Global]", area_path=r"Global\Area", iteration_path="Global")
    plain = resolve_type(base, PBI)

    base.types = {PBI: TypeOverrideConfig()}
    with_table = resolve_type(base, PBI)

    assert with_table.area_path == plain.area_path
    assert with_table.iteration_path == plain.iteration_path
    assert with_table.title == plain.title
    assert with_table.duplicate_detection == plain.duplicate_detection
    assert with_table.llm == plain.llm


# ── spec-sourced values ───────────────────────────────────────────────────────


def test_dup_search_types_come_from_the_spec_by_default() -> None:
    assert resolve_type(make_config(), PBI).dup_search_types == ["Product Backlog Item"]


def test_per_type_dup_search_types_win() -> None:
    config = cfg_with_type(dup_search_types=["Bug", "Product Backlog Item"])
    assert resolve_type(config, PBI).dup_search_types == ["Bug", "Product Backlog Item"]


def test_constants_default_to_empty_and_can_be_set_per_type() -> None:
    assert resolve_type(make_config(), PBI).constants == {}
    config = cfg_with_type(constants={"Microsoft.VSTS.Common.ValueArea": "Business"})
    assert resolve_type(config, PBI).constants == {"Microsoft.VSTS.Common.ValueArea": "Business"}


def test_resolved_config_exposes_the_spec_identity() -> None:
    resolved = resolve_type(make_config(), PBI)
    assert resolved.slug == PBI
    assert resolved.ado_name == "Product Backlog Item"
    assert resolved.spec.label == "PBI"


# ── config parsing ────────────────────────────────────────────────────────────


def test_an_unknown_types_table_is_rejected_at_load() -> None:
    """A [types.buug] typo must fail loudly, not be silently ignored."""
    with pytest.raises(Exception) as exc:
        AgentConfig.model_validate(
            {
                "azure_devops": {"org_url": "https://x", "project": "P"},
                "defaults": {"area_path": "P", "iteration_path": "P"},
                "types": {"buug": {}},
            }
        )
    assert "buug" in str(exc.value)
    assert PBI in str(exc.value)
