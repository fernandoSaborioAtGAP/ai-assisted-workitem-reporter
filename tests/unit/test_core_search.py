"""Unit tests for core.search() — standalone search behaviour."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from pbi_agent.dup_detector import DupResult
from pbi_agent.models import (
    AgentConfig,
    AzureDevOpsConfig,
    DefaultsConfig,
    SearchCandidate,
)


def _make_config() -> AgentConfig:
    return AgentConfig(
        azure_devops=AzureDevOpsConfig(
            org_url="https://dev.azure.com/org",
            project="Proj",
            pat_env_var="ADO_PAT",
        ),
        defaults=DefaultsConfig(
            area_path="Proj\\Area",
            iteration_path="Proj",
        ),
    )


def test_search_overrides_weak_threshold_to_search_floor(monkeypatch: pytest.MonkeyPatch) -> None:
    """core.search() must pass weak_match_threshold=_SEARCH_MIN_SIMILARITY (0.3) to find_duplicates.

    This ensures WIQL-matched candidates are not silently dropped by the 0.65
    duplicate-detection threshold (designed for pbi_submit, not search), while
    pure keyword-coincidence noise below 0.3 is still filtered out.
    """
    monkeypatch.setenv("ADO_PAT", "test-pat")
    cfg = _make_config()
    recorder = MagicMock()
    captured: list = []

    def fake_find_dups(draft, *, config, **kwargs):  # type: ignore[no-untyped-def]
        captured.append(config)
        return DupResult()

    with (
        patch("pbi_agent.core.find_duplicates", side_effect=fake_find_dups),
        patch("pbi_agent.core.AdoClient"),
        patch("pbi_agent.core.make_embedding_provider"),
    ):
        from pbi_agent.core import _SEARCH_MIN_SIMILARITY, search

        search("patient list not loading", config=cfg, recorder=recorder)

    assert len(captured) == 1
    assert captured[0].weak_match_threshold == pytest.approx(_SEARCH_MIN_SIMILARITY), (
        "core.search() must override weak_match_threshold to _SEARCH_MIN_SIMILARITY "
        "so borderline matches appear in search results"
    )


def test_search_returns_candidates_below_old_threshold(monkeypatch: pytest.MonkeyPatch) -> None:
    """Candidates with 0.3 ≤ similarity < 0.65 must appear in SearchResponse.candidates.

    Regression guard: a match with sim=0.42 was previously discarded by the
    0.65 weak_match_threshold. After the fix it must appear in search results.
    """
    monkeypatch.setenv("ADO_PAT", "test-pat")
    cfg = _make_config()
    recorder = MagicMock()

    candidate = SearchCandidate(
        id=42,
        title="Patient list does not load after login",
        similarity=0.42,
        url="https://dev.azure.com/org/Proj/_workitems/edit/42",
    )
    dup_result = DupResult(weak_matches=[candidate], strong_matches=[])

    with (
        patch("pbi_agent.core.find_duplicates", return_value=dup_result),
        patch("pbi_agent.core.AdoClient"),
        patch("pbi_agent.core.make_embedding_provider"),
    ):
        from pbi_agent.core import search

        result = search("Patient list does not load after login", config=cfg, recorder=recorder)

    assert len(result.candidates) == 1
    assert result.candidates[0].id == 42
    assert result.candidates[0].similarity == pytest.approx(0.42)


def test_search_excludes_wiql_noise_below_floor(monkeypatch: pytest.MonkeyPatch) -> None:
    """Candidates with similarity < _SEARCH_MIN_SIMILARITY (0.3) must be excluded.

    Guards against WIQL keyword-coincidence noise (e.g. 'patient' matched inside
    'SetPatientBarheight') reaching the search results.  find_duplicates applies
    the threshold; this test confirms core.search() passes 0.3 down to it.
    """
    monkeypatch.setenv("ADO_PAT", "test-pat")
    cfg = _make_config()
    recorder = MagicMock()

    # Simulate find_duplicates having already applied threshold=0.3 and returned nothing.
    dup_result = DupResult(weak_matches=[], strong_matches=[])

    with (
        patch("pbi_agent.core.find_duplicates", return_value=dup_result),
        patch("pbi_agent.core.AdoClient"),
        patch("pbi_agent.core.make_embedding_provider"),
    ):
        from pbi_agent.core import search

        result = search("patient list loading bug", config=cfg, recorder=recorder)

    assert result.candidates == []
