"""Cross-type duplicate awareness: search widely, append narrowly.

The safety property this module exists to pin: a strong match of a *different*
ADO type never takes over the submission. Appending a Bug report into a Product
Backlog Item's discussion buries it under the wrong type, and dropping it as
"no new info" loses it outright. So the item is always created and the
resemblance is reported.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from tests.conftest import make_config, make_draft, make_tcfg
from workitem_agent.ado.wiql import build_keyword_query
from workitem_agent.config import resolve_type
from workitem_agent.core import submit
from workitem_agent.engine.dup_detector import DupResult
from workitem_agent.models import (
    DuplicateDetectionOverride,
    SearchCandidate,
    TypeOverrideConfig,
)
from workitem_agent.telemetry import TelemetryRecorder


def _candidate(item_id: int, work_item_type: str, similarity: float = 0.95) -> SearchCandidate:
    return SearchCandidate(
        id=item_id,
        title=f"Existing {work_item_type} {item_id}",
        similarity=similarity,
        url=f"https://dev.azure.com/test/proj/_workitems/edit/{item_id}",
        work_item_type=work_item_type,
    )


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ADO_PAT", "test-pat")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")


def _submit(dup_result: DupResult, work_item_type: str = "bug") -> Any:
    """Run submit() with ADO and the embedder stubbed, returning the response."""
    with (
        patch("workitem_agent.core.find_duplicates", return_value=dup_result),
        patch("workitem_agent.core.AdoClient"),
        patch("workitem_agent.core.make_embedding_provider"),
        patch("workitem_agent.core.create_work_item", return_value={"id": 555}),
        patch("workitem_agent.core.add_relations") as mock_link,
        patch("workitem_agent.core.judge_novelty", return_value=(True, "new info")) as mock_judge,
        patch("workitem_agent.core.append_to_discussion") as mock_append,
        patch("workitem_agent.core.fetch_work_items", return_value=[{"fields": {}}]),
    ):
        response = submit(
            make_draft(work_item_type=work_item_type, repro_steps=["Launch the app and wait"])
            if work_item_type == "bug"
            else make_draft(work_item_type=work_item_type),
            config=make_config(),
            recorder=TelemetryRecorder("cross-type", None),
        )
    return response, mock_link, mock_judge, mock_append


# ── the safety property ───────────────────────────────────────────────────────


def test_a_strong_cross_type_match_still_creates_and_never_appends() -> None:
    dup = DupResult(strong_matches=[_candidate(101, "Product Backlog Item")])
    response, _link, judge, append = _submit(dup)

    assert response.status == "created"
    assert response.work_item_id == 555
    append.assert_not_called()
    judge.assert_not_called()  # the novelty judge is same-type business only


def test_the_cross_type_match_is_reported_on_the_response() -> None:
    dup = DupResult(strong_matches=[_candidate(101, "Product Backlog Item", 0.93)])
    response, _link, _judge, _append = _submit(dup)

    assert len(response.cross_type_matches) == 1
    match = response.cross_type_matches[0]
    assert (match.id, match.work_item_type) == (101, "Product Backlog Item")
    assert match.similarity == pytest.approx(0.93)
    assert match.linked is False


def test_a_strong_same_type_match_still_appends() -> None:
    """The pre-Phase-6 path is untouched for a match of the same kind."""
    dup = DupResult(strong_matches=[_candidate(202, "Bug")])
    response, _link, judge, append = _submit(dup)

    assert response.status == "duplicate_appended"
    assert response.work_item_id == 202
    judge.assert_called_once()
    append.assert_called_once()


def test_same_type_wins_when_both_kinds_match() -> None:
    """A same-type match anywhere in the strong list takes precedence over a
    higher-scoring cross-type one — otherwise a near-identical Bug would be
    filed twice because a PBI happened to score better."""
    dup = DupResult(
        strong_matches=[_candidate(101, "Product Backlog Item", 0.99), _candidate(202, "Bug", 0.90)]
    )
    response, _link, _judge, append = _submit(dup)

    assert response.status == "duplicate_appended"
    assert response.work_item_id == 202
    append.assert_called_once()


def test_a_match_with_no_reported_type_is_treated_as_same_type() -> None:
    """Preserves the pre-Phase-6 behaviour for anything the search cannot classify."""
    dup = DupResult(strong_matches=[_candidate(303, "")])
    response, _link, _judge, append = _submit(dup)

    assert response.status == "duplicate_appended"
    append.assert_called_once()


# ── linking ───────────────────────────────────────────────────────────────────


def test_cross_type_matches_are_not_linked_by_default() -> None:
    dup = DupResult(strong_matches=[_candidate(101, "Product Backlog Item")])
    _response, link, _judge, _append = _submit(dup)
    link.assert_not_called()


def test_link_cross_type_matches_adds_a_related_link() -> None:
    cfg = make_config()
    cfg.types["bug"] = TypeOverrideConfig(
        duplicate_detection=DuplicateDetectionOverride(link_cross_type_matches=True)
    )
    dup = DupResult(strong_matches=[_candidate(101, "Product Backlog Item")])

    with (
        patch("workitem_agent.core.find_duplicates", return_value=dup),
        patch("workitem_agent.core.AdoClient"),
        patch("workitem_agent.core.make_embedding_provider"),
        patch("workitem_agent.core.create_work_item", return_value={"id": 555}),
        patch("workitem_agent.core.add_relations") as mock_link,
    ):
        response = submit(
            make_draft(work_item_type="bug", repro_steps=["Launch the app and wait"]),
            config=cfg,
            recorder=TelemetryRecorder("cross-type", None),
        )

    mock_link.assert_called_once()
    linked_relations = mock_link.call_args.args[2]
    assert [r.id for r in linked_relations] == [101]
    assert [r.relation for r in linked_relations] == ["related"]
    assert response.cross_type_matches[0].linked is True


def test_a_failed_link_does_not_fail_the_create() -> None:
    """The item exists; losing an advisory link is not worth an error."""
    from workitem_agent.errors import AdoApiError

    cfg = make_config()
    cfg.types["bug"] = TypeOverrideConfig(
        duplicate_detection=DuplicateDetectionOverride(link_cross_type_matches=True)
    )
    dup = DupResult(strong_matches=[_candidate(101, "Product Backlog Item")])

    with (
        patch("workitem_agent.core.find_duplicates", return_value=dup),
        patch("workitem_agent.core.AdoClient"),
        patch("workitem_agent.core.make_embedding_provider"),
        patch("workitem_agent.core.create_work_item", return_value={"id": 555}),
        patch("workitem_agent.core.add_relations", side_effect=AdoApiError(400, "nope")),
    ):
        response = submit(
            make_draft(work_item_type="bug", repro_steps=["Launch the app and wait"]),
            config=cfg,
            recorder=TelemetryRecorder("cross-type", None),
        )

    assert response.status == "created"
    assert response.cross_type_matches[0].linked is False


# ── type_scope ────────────────────────────────────────────────────────────────


def test_all_configured_is_the_default_and_spans_every_enabled_type() -> None:
    tcfg = make_tcfg(work_item_type="bug")
    assert tcfg.duplicate_detection.type_scope == "all_configured"
    assert set(tcfg.search_types) == {"Bug", "Feature", "Product Backlog Item"}
    assert tcfg.search_types[0] == "Bug", "the item's own type is searched first"


def test_same_type_scope_narrows_to_the_types_own_names() -> None:
    cfg = make_config()
    cfg.duplicate_detection.type_scope = "same_type"
    assert resolve_type(cfg, "bug").search_types == ["Bug"]


def test_any_scope_drops_the_type_filter_entirely() -> None:
    cfg = make_config()
    cfg.duplicate_detection.type_scope = "any"
    tcfg = resolve_type(cfg, "bug")
    assert tcfg.search_types == []
    query = build_keyword_query("P", "P\\A", ["x"], tcfg.search_types)
    assert "System.WorkItemType" not in query
    assert "IN ()" not in query


def test_a_disabled_type_is_left_out_of_the_search() -> None:
    cfg = make_config()
    cfg.types["feature"] = TypeOverrideConfig(enabled=False)
    assert set(resolve_type(cfg, "bug").search_types) == {"Bug", "Product Backlog Item"}


def test_scope_is_overridable_per_type() -> None:
    cfg = make_config()
    cfg.types["bug"] = TypeOverrideConfig(
        duplicate_detection=DuplicateDetectionOverride(type_scope="same_type")
    )
    assert resolve_type(cfg, "bug").search_types == ["Bug"]
    assert set(resolve_type(cfg, "feature").search_types) == {
        "Bug",
        "Feature",
        "Product Backlog Item",
    }


# ── search is cross-type ──────────────────────────────────────────────────────


def test_standalone_search_spans_types_and_reports_each_ones_kind() -> None:
    from workitem_agent.core import search

    dup = DupResult(
        strong_matches=[_candidate(1, "Bug", 0.9)],
        weak_matches=[_candidate(2, "Feature", 0.5)],
    )
    captured: dict[str, Any] = {}

    def fake(title: str, description: str, **kwargs: Any) -> DupResult:
        captured.update(kwargs)
        return dup

    with (
        patch("workitem_agent.core.find_duplicates", side_effect=fake),
        patch("workitem_agent.core.AdoClient"),
        patch("workitem_agent.core.make_embedding_provider"),
    ):
        result = search("splash screen", config=make_config(), recorder=MagicMock())

    assert set(captured["work_item_types"]) == {"Bug", "Feature", "Product Backlog Item"}
    assert [c.work_item_type for c in result.candidates] == ["Bug", "Feature"]
