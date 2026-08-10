"""Unit tests for dup_detector and related helpers."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from tests.conftest import make_draft
from workitem_agent.ado.wiql import extract_keywords
from workitem_agent.engine.dup_detector import _cosine, _item_text, find_duplicates
from workitem_agent.models import (
    Draft,
    DuplicateDetectionConfig,
)

# ── _cosine ───────────────────────────────────────────────────────────────────


def test_cosine_identical_vectors() -> None:
    v = [1.0, 2.0, 3.0]
    assert _cosine(v, v) == pytest.approx(1.0, abs=1e-6)


def test_cosine_orthogonal_vectors() -> None:
    assert _cosine([1.0, 0.0], [0.0, 1.0]) == pytest.approx(0.0, abs=1e-6)


def test_cosine_zero_vector_returns_zero() -> None:
    assert _cosine([0.0, 0.0], [1.0, 2.0]) == pytest.approx(0.0)


def test_cosine_anti_parallel() -> None:
    assert _cosine([1.0, 0.0], [-1.0, 0.0]) == pytest.approx(-1.0, abs=1e-6)


# ── extract_keywords ──────────────────────────────────────────────────────────


def test_extract_keywords_basic() -> None:
    kw = extract_keywords("login fails on retry", "After a failed login the retry is broken")
    assert "login" in kw
    assert "retry" in kw
    # stopwords excluded
    assert "the" not in kw
    assert "on" not in kw


def test_extract_keywords_strips_html() -> None:
    kw = extract_keywords("crash", "<p>Application crashes on startup</p>")
    assert "crashes" in kw or "crash" in kw
    assert "startup" in kw


def test_extract_keywords_max_limit() -> None:
    title = "alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu"
    kw = extract_keywords(title, "")
    assert len(kw) <= 10


def test_extract_keywords_empty_inputs() -> None:
    kw = extract_keywords("", "")
    assert kw == []


def test_extract_keywords_only_stopwords() -> None:
    kw = extract_keywords("the and or but", "in on at to for")
    assert kw == []


# ── _item_text ────────────────────────────────────────────────────────────────


def test_item_text_strips_html() -> None:
    item: dict[str, object] = {
        "id": 1,
        "fields": {
            "System.Title": "My PBI",
            "System.Description": "<p>Some <b>bold</b> description</p>",
        },
    }
    text = _item_text(item)
    assert "My PBI" in text
    assert "<p>" not in text
    assert "bold" in text


def test_item_text_handles_none_description() -> None:
    item: dict[str, object] = {
        "id": 2,
        "fields": {"System.Title": "Title only", "System.Description": None},
    }
    text = _item_text(item)
    assert "Title only" in text


# ── find_duplicates ───────────────────────────────────────────────────────────


def _probe(**overrides: object) -> tuple[str, str]:
    """find_duplicates takes (title, description) — the only two fields it reads."""
    draft = _make_draft(**overrides)
    return draft.title, draft.description


def _make_draft(**kw: object) -> Draft:
    defaults: dict[str, object] = {
        "title": "Login crashes after timeout",
        "description": "<p>The login screen crashes after a 30-second timeout.</p>",
        "acceptance_criteria": ["Login works after timeout"],
        "area_path": "TestProject\\MyArea",
        "iteration_path": "TestProject",
    }
    return make_draft(**{**defaults, **kw})


def _make_config(**kw: object) -> DuplicateDetectionConfig:
    defaults: dict[str, object] = {
        "strong_match_threshold": 0.85,
        "weak_match_threshold": 0.65,
        "max_candidates": 50,
    }
    defaults.update(kw)
    return DuplicateDetectionConfig(**defaults)  # type: ignore[arg-type]


def _make_work_item(item_id: int, title: str, desc: str = "") -> dict[str, object]:
    return {
        "id": item_id,
        "fields": {
            "System.Title": title,
            "System.Description": desc,
        },
    }


def _patch_fetch(work_items: list[dict[str, object]], ids: list[int]) -> AsyncMock:
    """Return an AsyncMock for _fetch_candidates that yields (work_items, ids)."""
    mock = AsyncMock(return_value=(work_items, ids))
    return mock


def test_find_duplicates_no_candidates(monkeypatch: pytest.MonkeyPatch) -> None:
    """Empty WIQL result → DupResult with no matches."""
    client = MagicMock()
    embedding = MagicMock()
    recorder = MagicMock()

    with patch("workitem_agent.engine.dup_detector._fetch_candidates", new=_patch_fetch([], [])):
        result = find_duplicates(
            *_probe(),
            client=client,
            embedding=embedding,
            config=_make_config(),
            area_path="TestProject\\MyArea",
            org_url="https://dev.azure.com/org",
            project="TestProject",
            recorder=recorder,
        )

    assert result.weak_matches == []
    assert result.strong_matches == []
    recorder.record.assert_called_once()


def test_find_duplicates_buckets_weak(monkeypatch: pytest.MonkeyPatch) -> None:
    """Candidate with sim in [0.65, 0.85) goes to weak_matches."""
    client = MagicMock()
    recorder = MagicMock()

    work_items = [_make_work_item(101, "Login timeout issue")]
    draft_vec = [1.0, 0.0, 0.0]
    cand_vec = [0.75, 0.66, 0.0]  # cosine ≈ 0.75 → weak

    embedding = MagicMock()
    embedding.embed.return_value = [draft_vec, cand_vec]
    embedding.model = "test-model"

    with patch(
        "workitem_agent.engine.dup_detector._fetch_candidates", new=_patch_fetch(work_items, [101])
    ):
        result = find_duplicates(
            *_probe(),
            client=client,
            embedding=embedding,
            config=_make_config(),
            area_path="TestProject\\MyArea",
            org_url="https://dev.azure.com/org",
            project="TestProject",
            recorder=recorder,
        )

    assert len(result.strong_matches) == 0
    assert len(result.weak_matches) == 1
    assert result.weak_matches[0].id == 101


def test_find_duplicates_buckets_strong(monkeypatch: pytest.MonkeyPatch) -> None:
    """Candidate with sim ≥ 0.85 goes to strong_matches."""
    client = MagicMock()
    recorder = MagicMock()

    work_items = [_make_work_item(202, "Login crashes on timeout")]
    identical_vec = [1.0, 0.5, 0.3]

    embedding = MagicMock()
    embedding.embed.return_value = [identical_vec, identical_vec]
    embedding.model = "test-model"

    with patch(
        "workitem_agent.engine.dup_detector._fetch_candidates", new=_patch_fetch(work_items, [202])
    ):
        result = find_duplicates(
            *_probe(),
            client=client,
            embedding=embedding,
            config=_make_config(),
            area_path="TestProject\\MyArea",
            org_url="https://dev.azure.com/org",
            project="TestProject",
            recorder=recorder,
        )

    assert len(result.weak_matches) == 0
    assert len(result.strong_matches) == 1
    assert result.strong_matches[0].similarity == pytest.approx(1.0, abs=1e-6)


def test_find_duplicates_self_match_excluded(monkeypatch: pytest.MonkeyPatch) -> None:
    """A work item with byte-identical title+description is excluded."""
    draft = _make_draft()
    work_items = [
        _make_work_item(
            303,
            "Login crashes after timeout",
            "<p>The login screen crashes after a 30-second timeout.</p>",
        )
    ]
    identical_vec = [1.0, 0.0]

    client = MagicMock()
    recorder = MagicMock()
    embedding = MagicMock()
    embedding.embed.return_value = [identical_vec, identical_vec]
    embedding.model = "test-model"

    with patch(
        "workitem_agent.engine.dup_detector._fetch_candidates", new=_patch_fetch(work_items, [303])
    ):
        result = find_duplicates(
            draft.title,
            draft.description,
            client=client,
            embedding=embedding,
            config=_make_config(),
            area_path="TestProject\\MyArea",
            org_url="https://dev.azure.com/org",
            project="TestProject",
            recorder=recorder,
        )

    assert result.weak_matches == []
    assert result.strong_matches == []


def test_find_duplicates_below_threshold_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    """Candidate with sim < 0.65 is discarded."""
    client = MagicMock()
    recorder = MagicMock()

    work_items = [_make_work_item(404, "Completely unrelated topic")]
    embedding = MagicMock()
    embedding.embed.return_value = [[1.0, 0.0], [0.0, 1.0]]  # orthogonal → sim = 0.0
    embedding.model = "test-model"

    with patch(
        "workitem_agent.engine.dup_detector._fetch_candidates", new=_patch_fetch(work_items, [404])
    ):
        result = find_duplicates(
            *_probe(),
            client=client,
            embedding=embedding,
            config=_make_config(),
            area_path="TestProject\\MyArea",
            org_url="https://dev.azure.com/org",
            project="TestProject",
            recorder=recorder,
        )

    assert result.weak_matches == []
    assert result.strong_matches == []


def test_find_duplicates_sorted_descending(monkeypatch: pytest.MonkeyPatch) -> None:
    """Weak and strong matches are each sorted by descending similarity."""
    client = MagicMock()
    recorder = MagicMock()

    work_items = [
        _make_work_item(1, "Low sim item"),
        _make_work_item(2, "High sim item"),
    ]
    draft_vec = [1.0, 0.0]
    low_vec = [0.7, 0.7]  # cosine ≈ 0.707 → weak
    high_vec = [0.9, 0.44]  # cosine ≈ 0.90 → strong

    embedding = MagicMock()
    embedding.embed.return_value = [draft_vec, low_vec, high_vec]
    embedding.model = "test-model"

    with patch(
        "workitem_agent.engine.dup_detector._fetch_candidates", new=_patch_fetch(work_items, [1, 2])
    ):
        result = find_duplicates(
            *_probe(),
            client=client,
            embedding=embedding,
            config=_make_config(),
            area_path="TestProject\\MyArea",
            org_url="https://dev.azure.com/org",
            project="TestProject",
            recorder=recorder,
        )

    assert len(result.strong_matches) == 1
    assert result.strong_matches[0].id == 2
    assert len(result.weak_matches) == 1
    assert result.weak_matches[0].id == 1
