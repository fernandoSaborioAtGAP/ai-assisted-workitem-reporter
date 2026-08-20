"""Unit tests for evidence_dir: the '<ID> - <name>' naming policy and the rename itself."""

from __future__ import annotations

from pathlib import Path

import pytest

from workitem_agent import evidence_dir
from workitem_agent.evidence_dir import prefixed_dir_name, rename_for_work_item

# ---------------------------------------------------------------------------
# prefixed_dir_name — pure, no filesystem
# ---------------------------------------------------------------------------


class TestPrefixedDirName:
    def test_prefixes_a_plain_name(self) -> None:
        assert prefixed_dir_name("splash-screen", 800001) == "800001 - splash-screen"

    def test_leaves_a_matching_prefix_alone(self) -> None:
        """The re-run case: a folder already tagged with this ID is returned unchanged."""
        assert prefixed_dir_name("800001 - splash-screen", 800001) == "800001 - splash-screen"

    def test_replaces_a_different_id(self) -> None:
        assert prefixed_dir_name("799000 - splash-screen", 800001) == "800001 - splash-screen"

    def test_never_stacks_prefixes(self) -> None:
        once = prefixed_dir_name("splash", 800001)
        twice = prefixed_dir_name(once, 800001)
        thrice = prefixed_dir_name(twice, 799000)
        assert twice == once
        assert thrice == "799000 - splash"
        assert thrice.count(" - ") == 1

    def test_zero_padded_id_counts_as_a_match(self) -> None:
        """Compared by value, not by string — '0800001 - foo' is already tagged 800001."""
        assert prefixed_dir_name("0800001 - foo", 800001) == "0800001 - foo"

    def test_a_hyphen_in_the_body_is_not_a_prefix(self) -> None:
        assert prefixed_dir_name("splash - screen", 800001) == "800001 - splash - screen"

    @pytest.mark.parametrize(
        "name",
        [
            "800001- foo",
            "800001 -foo",
            "800001  -  foo",
            "800001 \N{EN DASH} foo",
            "800001 -",
        ],
    )
    def test_a_near_miss_separator_is_not_a_prefix(self, name: str) -> None:
        """Only our own byte-exact format is treated as a prefix to replace."""
        assert prefixed_dir_name(name, 799000) == f"799000 - {name}"

    def test_trailing_dots_and_spaces_are_stripped(self) -> None:
        """Windows would strip them from the target silently, breaking idempotence."""
        assert prefixed_dir_name("foo. ", 800001) == "800001 - foo"

    def test_a_name_of_only_dots_falls_back_to_the_bare_id(self) -> None:
        assert prefixed_dir_name("...", 800001) == "800001"

    def test_a_leading_dot_is_preserved(self) -> None:
        assert prefixed_dir_name(".hidden", 800001) == "800001 - .hidden"

    def test_a_year_prefixed_name_is_a_known_false_positive(self) -> None:
        r"""Accepted trade: '2024 - x' is indistinguishable from our own output.

        Pinned here so narrowing the regex to \d{5,} later is a deliberate,
        visible decision rather than an accident.
        """
        assert prefixed_dir_name("2024 - Q1 findings", 800001) == "800001 - Q1 findings"


# ---------------------------------------------------------------------------
# rename_for_work_item — filesystem
# ---------------------------------------------------------------------------


class TestRenameForWorkItem:
    def test_renames_a_directory(self, tmp_path: Path) -> None:
        evidence = tmp_path / "evidence"
        evidence.mkdir()
        (evidence / "notes.md").write_text("hello", encoding="utf-8")

        outcome = rename_for_work_item(evidence, 800001)

        assert outcome.renamed is True
        assert outcome.note is None
        assert outcome.path.name == "800001 - evidence"
        assert not evidence.exists()
        assert (outcome.path / "notes.md").read_text(encoding="utf-8") == "hello"

    def test_a_file_input_is_a_silent_no_op(self, tmp_path: Path) -> None:
        report = tmp_path / "report.md"
        report.write_text("hello", encoding="utf-8")

        outcome = rename_for_work_item(report, 800001)

        assert outcome.renamed is False
        assert outcome.note is None
        assert report.exists()

    def test_a_missing_path_is_a_silent_no_op(self, tmp_path: Path) -> None:
        outcome = rename_for_work_item(tmp_path / "nope", 800001)

        assert outcome.renamed is False
        assert outcome.note is None

    def test_an_already_prefixed_directory_is_untouched(self, tmp_path: Path) -> None:
        evidence = tmp_path / "800001 - evidence"
        evidence.mkdir()

        outcome = rename_for_work_item(evidence, 800001)

        assert outcome.renamed is False
        assert outcome.note is None
        assert outcome.path == evidence.resolve()
        assert evidence.is_dir()

    def test_a_stale_prefix_is_replaced(self, tmp_path: Path) -> None:
        evidence = tmp_path / "799000 - evidence"
        evidence.mkdir()

        outcome = rename_for_work_item(evidence, 800001)

        assert outcome.renamed is True
        assert outcome.path.name == "800001 - evidence"
        assert not evidence.exists()

    def test_a_colliding_target_is_left_alone(self, tmp_path: Path) -> None:
        """Never clobber: both directories survive with their contents."""
        evidence = tmp_path / "evidence"
        evidence.mkdir()
        (evidence / "new.md").write_text("new", encoding="utf-8")
        existing = tmp_path / "800001 - evidence"
        existing.mkdir()
        (existing / "old.md").write_text("old", encoding="utf-8")

        outcome = rename_for_work_item(evidence, 800001)

        assert outcome.renamed is False
        assert outcome.note is not None
        assert "already exists" in outcome.note
        assert (evidence / "new.md").read_text(encoding="utf-8") == "new"
        assert (existing / "old.md").read_text(encoding="utf-8") == "old"

    def test_an_oserror_is_swallowed(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        evidence = tmp_path / "evidence"
        evidence.mkdir()

        def _boom(self: Path, target: object) -> None:
            raise PermissionError(32, "The process cannot access the file")

        monkeypatch.setattr(Path, "rename", _boom)

        outcome = rename_for_work_item(evidence, 800001)

        assert outcome.renamed is False
        assert outcome.note is not None
        assert "cannot access" in outcome.note
        assert evidence.is_dir()

    def test_an_overlong_descendant_blocks_the_rename(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        evidence = tmp_path / "evidence"
        evidence.mkdir()
        (evidence / "screenshot.png").write_bytes(b"x")
        monkeypatch.setattr(evidence_dir, "_MAX_PATH_CHARS", len(str(evidence / "screenshot.png")))

        outcome = rename_for_work_item(evidence, 800001)

        assert outcome.renamed is False
        assert outcome.note is not None
        assert "path limit" in outcome.note
        assert evidence.is_dir()

    def test_an_empty_directory_is_measured_by_its_own_path(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """No descendants to measure — the guard falls back to the directory itself."""
        evidence = tmp_path / "evidence"
        evidence.mkdir()
        monkeypatch.setattr(evidence_dir, "_MAX_PATH_CHARS", len(str(evidence)))

        outcome = rename_for_work_item(evidence, 800001)

        assert outcome.renamed is False
        assert outcome.note is not None
        assert "path limit" in outcome.note

    def test_a_relative_path_returns_an_absolute_one(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (tmp_path / "evidence").mkdir()
        monkeypatch.chdir(tmp_path)

        outcome = rename_for_work_item(Path("evidence"), 800001)

        assert outcome.renamed is True
        assert outcome.path.is_absolute()
        assert outcome.path.name == "800001 - evidence"
