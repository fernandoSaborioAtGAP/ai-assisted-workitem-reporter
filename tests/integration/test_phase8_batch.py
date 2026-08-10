"""Integration tests for Phase 8 batch mode and CLI flags.

Uses real config files and real file system. Only core.draft and core.submit
are mocked (those depend on LLM/ADO network calls).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from tests.conftest import make_draft
from workitem_agent.cli import _cmd_batch, _cmd_report
from workitem_agent.errors import PbiAgentError
from workitem_agent.models import (
    Draft,
    DraftResponse,
    MissingField,
    SubmitResponseCreated,
)

# ── Shared config ─────────────────────────────────────────────────────────────

_CONFIG_TOML = """\
[azure_devops]
org_url     = "https://dev.azure.com/testorg"
project     = "TestProject"
pat_env_var = "ADO_PAT"

[defaults]
area_path      = "TestProject\\\\MyArea"
iteration_path = "TestProject"

[telemetry]
enabled = false
"""


@pytest.fixture()
def config_file(tmp_path: Path) -> Path:
    p = tmp_path / "pbi-agent.toml"
    p.write_text(_CONFIG_TOML, encoding="utf-8")
    return p


@pytest.fixture()
def ready_draft() -> Draft:
    return make_draft(
        title="[TestProject] [BugFix] Login crashes on empty password",
        description=(
            "<p>The login page crashes when submitting an empty password field. "
            "Expected: validation error. Actual: 500 error.</p>"
        ),
        acceptance_criteria=["The user sees a validation error when submitting an empty password"],
        area_path=r"TestProject\MyArea",
        iteration_path="TestProject",
    )


@pytest.fixture()
def ready_response(ready_draft: Draft) -> DraftResponse:
    return DraftResponse(status="ready", draft=ready_draft)


@pytest.fixture()
def submit_created(ready_draft: Draft) -> SubmitResponseCreated:
    return SubmitResponseCreated(
        status="created",
        work_item_type="product_backlog_item",
        work_item_id=800001,
        url="https://dev.azure.com/testorg/TestProject/_workitems/edit/800001",
        title=ready_draft.title,
    )


def _make_args(config: Path, input_path: Path, **kwargs: object) -> argparse.Namespace:
    defaults = {
        "config": config,
        "input": input_path,
        "non_interactive": False,
        "dry_run": False,
        "json_output": False,
        "batch": False,
        # Default off in tests so runs don't litter the cwd with results/; report-file
        # tests opt in explicitly (no_report=False) and chdir into tmp_path.
        "no_report": True,
    }
    defaults.update(kwargs)
    return argparse.Namespace(**defaults)


# ── Batch: all items succeed ──────────────────────────────────────────────────


def test_batch_all_succeed(
    config_file: Path,
    tmp_path: Path,
    ready_response: DraftResponse,
    submit_created: SubmitResponseCreated,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """All subdirectories processed successfully; exit code 0."""
    batch_dir = tmp_path / "issues"
    batch_dir.mkdir()

    for name in ("issue-a", "issue-b", "issue-c"):
        d = batch_dir / name
        d.mkdir()
        (d / "description.md").write_text(
            f"# Bug Report\n\nThe {name} feature is broken.",
            encoding="utf-8",
        )

    args = _make_args(config_file, batch_dir, batch=True)

    call_count = 0

    def fake_draft(*a: object, **kw: object) -> DraftResponse:
        nonlocal call_count
        call_count += 1
        return ready_response

    with (
        patch("workitem_agent.cli.core.draft", side_effect=fake_draft),
        patch("workitem_agent.cli.core.submit", return_value=submit_created),
    ):
        rc = _cmd_batch(args)

    assert rc == 0
    assert call_count == 3

    captured = capsys.readouterr()
    assert "3 processed" in captured.out
    assert "3 created" in captured.out


# ── Batch: partial failure ────────────────────────────────────────────────────


def test_batch_partial_failure_exit_1(
    config_file: Path,
    tmp_path: Path,
    ready_response: DraftResponse,
    submit_created: SubmitResponseCreated,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """One item fails; the others still run. Exit code 1."""
    batch_dir = tmp_path / "issues"
    batch_dir.mkdir()

    (batch_dir / "good-1").mkdir()
    (batch_dir / "good-1" / "description.md").write_text("Good bug report.", encoding="utf-8")

    (batch_dir / "bad-item").mkdir()
    (batch_dir / "bad-item" / "description.md").write_text("Problematic report.", encoding="utf-8")

    (batch_dir / "good-2").mkdir()
    (batch_dir / "good-2" / "description.md").write_text("Another good report.", encoding="utf-8")

    args = _make_args(config_file, batch_dir, batch=True)

    dirs_processed: list[str] = []

    def selective_draft(*a: object, **kw: object) -> DraftResponse:
        # We can't easily inspect which path is being processed here, so we track calls
        dirs_processed.append("called")
        if len(dirs_processed) == 2:
            raise PbiAgentError("LLM extraction failed for bad-item")
        return ready_response

    with (
        patch("workitem_agent.cli.core.draft", side_effect=selective_draft),
        patch("workitem_agent.cli.core.submit", return_value=submit_created),
    ):
        rc = _cmd_batch(args)

    assert rc == 1
    assert len(dirs_processed) == 3  # all three were attempted

    captured = capsys.readouterr()
    assert "failed" in captured.out
    assert "3 processed" in captured.out


# ── Batch: JSON output ────────────────────────────────────────────────────────


def test_batch_json_output_is_valid_array(
    config_file: Path,
    tmp_path: Path,
    ready_response: DraftResponse,
    submit_created: SubmitResponseCreated,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """--json produces a JSON array of per-item result dicts on stdout."""
    batch_dir = tmp_path / "issues"
    batch_dir.mkdir()

    for name in ("item-1", "item-2"):
        d = batch_dir / name
        d.mkdir()
        (d / "description.md").write_text("A bug.", encoding="utf-8")

    args = _make_args(config_file, batch_dir, batch=True, json_output=True)

    with (
        patch("workitem_agent.cli.core.draft", return_value=ready_response),
        patch("workitem_agent.cli.core.submit", return_value=submit_created),
    ):
        rc = _cmd_batch(args)

    assert rc == 0

    captured = capsys.readouterr()
    data = json.loads(captured.out)
    assert isinstance(data, list)
    assert len(data) == 2
    for item in data:
        assert item["outcome"] == "created"
        assert item["work_item_id"] == 800001


def test_batch_json_output_includes_failed_items(
    config_file: Path,
    tmp_path: Path,
    ready_response: DraftResponse,
    submit_created: SubmitResponseCreated,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Failed items appear in JSON output with outcome=failed."""
    batch_dir = tmp_path / "issues"
    batch_dir.mkdir()

    (batch_dir / "ok").mkdir()
    (batch_dir / "ok" / "description.md").write_text("Good bug.", encoding="utf-8")
    (batch_dir / "bad").mkdir()
    (batch_dir / "bad" / "description.md").write_text("Broken.", encoding="utf-8")

    args = _make_args(config_file, batch_dir, batch=True, json_output=True)

    calls = [0]

    def flaky(*a: object, **kw: object) -> DraftResponse:
        calls[0] += 1
        if calls[0] == 2:
            raise PbiAgentError("network error")
        return ready_response

    with (
        patch("workitem_agent.cli.core.draft", side_effect=flaky),
        patch("workitem_agent.cli.core.submit", return_value=submit_created),
    ):
        rc = _cmd_batch(args)

    assert rc == 1

    captured = capsys.readouterr()
    data = json.loads(captured.out)
    outcomes = {item["outcome"] for item in data}
    assert "created" in outcomes
    assert "failed" in outcomes


# ── Batch: dry-run ────────────────────────────────────────────────────────────


def test_batch_dry_run_does_not_submit(
    config_file: Path,
    tmp_path: Path,
    ready_response: DraftResponse,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """--batch --dry-run processes drafts but never submits."""
    batch_dir = tmp_path / "issues"
    batch_dir.mkdir()

    for name in ("issue-1", "issue-2"):
        d = batch_dir / name
        d.mkdir()
        (d / "description.md").write_text("Bug.", encoding="utf-8")

    args = _make_args(config_file, batch_dir, batch=True, dry_run=True, json_output=True)

    with (
        patch("workitem_agent.cli.core.draft", return_value=ready_response),
        patch("workitem_agent.cli.core.submit") as mock_submit,
    ):
        rc = _cmd_batch(args)

    assert rc == 0
    mock_submit.assert_not_called()

    captured = capsys.readouterr()
    data = json.loads(captured.out)
    for item in data:
        assert item["outcome"] == "dry-run"
        assert item["draft"] is not None


# ── Single-item: --dry-run + --json integration ───────────────────────────────


def test_single_item_dry_run_json(
    config_file: Path,
    tmp_path: Path,
    ready_response: DraftResponse,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """pbi-report --dry-run --json: stdout is DraftResponse JSON, submit not called."""
    issue_dir = tmp_path / "issue"
    issue_dir.mkdir()
    (issue_dir / "description.md").write_text(
        "Login crashes on empty password field.", encoding="utf-8"
    )

    args = _make_args(config_file, issue_dir, dry_run=True, json_output=True)

    with (
        patch("workitem_agent.cli.core.draft", return_value=ready_response),
        patch("workitem_agent.cli.core.submit") as mock_submit,
    ):
        rc = _cmd_report(args)

    assert rc == 0
    mock_submit.assert_not_called()

    captured = capsys.readouterr()
    data = json.loads(captured.out)
    assert data["status"] == "ready"
    assert data["draft"]["title"] is not None


def test_single_item_json_success(
    config_file: Path,
    tmp_path: Path,
    ready_response: DraftResponse,
    submit_created: SubmitResponseCreated,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """pbi-report --json: stdout is SubmitResponse JSON."""
    issue_dir = tmp_path / "issue"
    issue_dir.mkdir()
    (issue_dir / "description.md").write_text("Login crashes.", encoding="utf-8")

    args = _make_args(config_file, issue_dir, json_output=True)

    with (
        patch("workitem_agent.cli.core.draft", return_value=ready_response),
        patch("workitem_agent.cli.core.submit", return_value=submit_created),
    ):
        rc = _cmd_report(args)

    assert rc == 0

    captured = capsys.readouterr()
    data = json.loads(captured.out)
    assert data["status"] == "created"
    assert data["work_item_id"] == 800001


def test_single_item_non_interactive_needs_info_json(
    config_file: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """--non-interactive with needs_info: structured JSON on stdout, exit 1."""
    issue_dir = tmp_path / "issue"
    issue_dir.mkdir()
    (issue_dir / "description.md").write_text("Vague report.", encoding="utf-8")

    needs_info = DraftResponse(
        status="needs_info",
        missing=[MissingField(field="title", reason="unclear", prompt="What is the bug title?")],
    )

    args = _make_args(config_file, issue_dir, non_interactive=True)

    with patch("workitem_agent.cli.core.draft", return_value=needs_info):
        rc = _cmd_report(args)

    assert rc == 1

    captured = capsys.readouterr()
    data = json.loads(captured.out)
    assert data["status"] == "needs_info"
    assert any(m["field"] == "title" for m in data["missing"])


# ── Report: terminal Source column ────────────────────────────────────────────


def test_batch_table_shows_source_column(
    config_file: Path,
    tmp_path: Path,
    ready_response: DraftResponse,
    submit_created: SubmitResponseCreated,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The terminal table has a Source column listing each subdirectory name."""
    batch_dir = tmp_path / "issues"
    batch_dir.mkdir()
    for name in ("issue-a", "issue-b"):
        d = batch_dir / name
        d.mkdir()
        (d / "description.md").write_text("A bug.", encoding="utf-8")

    args = _make_args(config_file, batch_dir, batch=True)

    with (
        patch("workitem_agent.cli.core.draft", return_value=ready_response),
        patch("workitem_agent.cli.core.submit", return_value=submit_created),
    ):
        _cmd_batch(args)

    out = capsys.readouterr().out
    assert "Source" in out
    assert "issue-a" in out
    assert "issue-b" in out


# ── Report: persisted Markdown file ───────────────────────────────────────────


def test_batch_writes_markdown_report(
    config_file: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    ready_response: DraftResponse,
    submit_created: SubmitResponseCreated,
) -> None:
    """A batch run writes results/<source>-<ts>.md with a row per subdir and PBI links."""
    work_dir = tmp_path / "cwd"
    work_dir.mkdir()
    monkeypatch.chdir(work_dir)

    batch_dir = tmp_path / "issues"
    batch_dir.mkdir()
    for name in ("issue-a", "issue-b"):
        d = batch_dir / name
        d.mkdir()
        (d / "description.md").write_text("A bug.", encoding="utf-8")

    args = _make_args(config_file, batch_dir, batch=True, no_report=False)

    with (
        patch("workitem_agent.cli.core.draft", return_value=ready_response),
        patch("workitem_agent.cli.core.submit", return_value=submit_created),
    ):
        rc = _cmd_batch(args)

    assert rc == 0
    reports = list((work_dir / "results").glob("issues-*.md"))
    assert len(reports) == 1
    text = reports[0].read_text(encoding="utf-8")
    assert "| Source | Outcome | ID | Type | Title | Details |" in text
    # The Type column is what makes a mixed-type batch report readable.
    assert "| PBI |" in text
    assert "issue-a" in text and "issue-b" in text
    # PBI ID rendered as a clickable link to the ADO work item.
    assert "[#800001](https://dev.azure.com/testorg/TestProject/_workitems/edit/800001)" in text
    assert "2 processed — 2 created" in text


def test_no_report_flag_suppresses_file(
    config_file: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    ready_response: DraftResponse,
    submit_created: SubmitResponseCreated,
) -> None:
    """--no-report writes no file even though reporting is enabled in config."""
    work_dir = tmp_path / "cwd"
    work_dir.mkdir()
    monkeypatch.chdir(work_dir)

    batch_dir = tmp_path / "issues"
    batch_dir.mkdir()
    (batch_dir / "issue-a").mkdir()
    (batch_dir / "issue-a" / "description.md").write_text("A bug.", encoding="utf-8")

    args = _make_args(config_file, batch_dir, batch=True, no_report=True)

    with (
        patch("workitem_agent.cli.core.draft", return_value=ready_response),
        patch("workitem_agent.cli.core.submit", return_value=submit_created),
    ):
        _cmd_batch(args)

    assert not (work_dir / "results").exists()


def test_report_disabled_in_config(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    ready_response: DraftResponse,
    submit_created: SubmitResponseCreated,
) -> None:
    """[report].enabled = false suppresses the report file globally."""
    config_path = tmp_path / "pbi-agent.toml"
    config_path.write_text(_CONFIG_TOML + "\n[report]\nenabled = false\n", encoding="utf-8")

    work_dir = tmp_path / "cwd"
    work_dir.mkdir()
    monkeypatch.chdir(work_dir)

    batch_dir = tmp_path / "issues"
    batch_dir.mkdir()
    (batch_dir / "issue-a").mkdir()
    (batch_dir / "issue-a" / "description.md").write_text("A bug.", encoding="utf-8")

    args = _make_args(config_path, batch_dir, batch=True, no_report=False)

    with (
        patch("workitem_agent.cli.core.draft", return_value=ready_response),
        patch("workitem_agent.cli.core.submit", return_value=submit_created),
    ):
        _cmd_batch(args)

    assert not (work_dir / "results").exists()


def test_single_run_writes_report(
    config_file: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    ready_response: DraftResponse,
    submit_created: SubmitResponseCreated,
) -> None:
    """A single (non-batch) run also writes a one-row report file."""
    work_dir = tmp_path / "cwd"
    work_dir.mkdir()
    monkeypatch.chdir(work_dir)

    issue_dir = tmp_path / "issue"
    issue_dir.mkdir()
    (issue_dir / "description.md").write_text("Login crashes.", encoding="utf-8")

    args = _make_args(config_file, issue_dir, no_report=False)

    with (
        patch("workitem_agent.cli.core.draft", return_value=ready_response),
        patch("workitem_agent.cli.core.submit", return_value=submit_created),
    ):
        rc = _cmd_report(args)

    assert rc == 0
    reports = list((work_dir / "results").glob("issue-*.md"))
    assert len(reports) == 1
    text = reports[0].read_text(encoding="utf-8")
    assert "1 processed — 1 created" in text
