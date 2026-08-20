"""Unit tests for CLI flags: --dry-run, --json, --batch, --search."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from tests.conftest import make_config, make_draft
from workitem_agent.cli import (
    _build_parser,
    _cmd_batch,
    _cmd_report,
    _cmd_search,
    _overrides_from_args,
    _print_preview,
    _print_submit_result,
    _process_one,
    _row_fields,
)
from workitem_agent.errors import PbiAgentError
from workitem_agent.models import (
    Attachment,
    Draft,
    DraftResponse,
    MissingField,
    Relation,
    SearchCandidate,
    SearchResponse,
    SubmitResponseAppended,
    SubmitResponseCreated,
    SubmitResponseNoAction,
)
from workitem_agent.witypes import load_spec

# ── Fixtures ──────────────────────────────────────────────────────────────────

_CONFIG_TOML = """\
[azure_devops]
org_url     = "https://dev.azure.com/testorg"
project     = "TestProject"
pat_env_var = "ADO_PAT"

[defaults]
area_path      = "TestProject\\\\MyArea"
iteration_path = "TestProject"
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
        description="<p>Login crashes. Expected: validation error. Actual: 500.</p>",
        acceptance_criteria=["Error shown for empty password"],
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
        work_item_id=12345,
        url="https://dev.azure.com/testorg/TestProject/_workitems/edit/12345",
        title=ready_draft.title,
    )


def _make_args(config_file: Path, input_path: Path, **kwargs: object) -> argparse.Namespace:
    defaults = {
        "config": config_file,
        "input": input_path,
        "non_interactive": False,
        "dry_run": False,
        "json_output": False,
        "batch": False,
        "relations": None,
        # Off by default in tests so command runs don't write results/ into the cwd.
        "no_report": True,
        # On by default in tests so a command run does not rename the dirs a
        # test built; the rename tests opt in explicitly with no_rename=False.
        "no_rename": True,
    }
    defaults.update(kwargs)
    return argparse.Namespace(**defaults)


def _make_parsed_input(text: str = "Some bug description.") -> MagicMock:
    mock = MagicMock()
    mock.text_content = [text]
    mock.attachment_paths = []
    return mock


# ── _process_one: dry-run ─────────────────────────────────────────────────────


def test_process_one_dry_run_skips_submit(
    config_file: Path,
    tmp_path: Path,
    ready_response: DraftResponse,
) -> None:
    input_file = tmp_path / "issue.md"
    input_file.write_text("bug description")

    cfg = make_config()
    recorder = MagicMock()

    with (
        patch("workitem_agent.cli.parse_input", return_value=_make_parsed_input()),
        patch("workitem_agent.cli.core.draft", return_value=ready_response) as mock_draft,
        patch("workitem_agent.cli.core.submit") as mock_submit,
    ):
        result = _process_one(
            input_file,
            cfg,
            recorder,
            non_interactive=True,
            dry_run=True,
            show_preview=False,
        )

    assert result["outcome"] == "dry-run"
    assert result["draft"] is not None
    mock_draft.assert_called_once()
    mock_submit.assert_not_called()


def test_process_one_dry_run_returns_draft_data(
    tmp_path: Path,
    ready_response: DraftResponse,
) -> None:
    input_file = tmp_path / "issue.md"
    input_file.write_text("bug description")

    cfg = make_config()
    recorder = MagicMock()

    with (
        patch("workitem_agent.cli.parse_input", return_value=_make_parsed_input()),
        patch("workitem_agent.cli.core.draft", return_value=ready_response),
    ):
        result = _process_one(
            input_file,
            cfg,
            recorder,
            non_interactive=True,
            dry_run=True,
            show_preview=False,
        )

    assert result["draft"]["status"] == "ready"
    assert result["draft"]["draft"]["title"] is not None


def test_process_one_dry_run_preview_lists_attachments(
    tmp_path: Path,
    ready_response: DraftResponse,
    capsys: pytest.CaptureFixture,
) -> None:
    input_dir = tmp_path / "dir-input"
    input_dir.mkdir()
    fake_img = input_dir / "screenshot.png"
    fake_img.write_bytes(b"\x89PNG")

    parsed = _make_parsed_input()
    parsed.attachment_paths = [fake_img]

    # A real config, not a MagicMock: the preview resolves the draft's type to
    # pick its labels, so this exercises the spec lookup too.
    cfg = make_config()
    recorder = MagicMock()

    with (
        patch("workitem_agent.cli.parse_input", return_value=parsed),
        patch("workitem_agent.cli.core.draft", return_value=ready_response),
    ):
        result = _process_one(
            input_dir,
            cfg,
            recorder,
            non_interactive=True,
            dry_run=True,
            show_preview=True,
        )

    assert result["outcome"] == "dry-run"
    err = capsys.readouterr().err
    assert "Attachments:" in err
    assert "screenshot.png" in err


# ── _process_one: attachments survive a needs_info round-trip ─────────────────


def test_process_one_carries_attachments_across_needs_info(
    tmp_path: Path,
    ready_draft: Draft,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Uploads happen on the first pass only, so pass 2 must get them handed back.

    Without the hand-back the second draft comes out with an empty attachment
    list and the evidence is lost on both the create and the append path.
    """
    input_dir = tmp_path / "dir-input"
    input_dir.mkdir()
    fake_img = input_dir / "screenshot.png"
    fake_img.write_bytes(b"\x89PNG")

    uploaded = Attachment(
        name="screenshot.png",
        url="https://dev.azure.com/testorg/_apis/wit/attachments/abc?fileName=screenshot.png",
        is_image=True,
    )

    parsed = _make_parsed_input()
    parsed.attachment_paths = [fake_img]

    # Pass 1 asks for clarification but already carries the uploaded evidence.
    needs_info = DraftResponse(
        status="needs_info",
        draft=make_draft(attachments=[uploaded]),
        missing=[MissingField(field="description", reason="too thin", prompt="Say more?")],
    )
    second = DraftResponse(status="ready", draft=ready_draft)

    monkeypatch.setattr("builtins.input", lambda _="": "It also happens on the dashboard.")

    with (
        patch("workitem_agent.cli.parse_input", return_value=parsed),
        patch("workitem_agent.cli.core.draft", side_effect=[needs_info, second]) as mock_draft,
        patch("workitem_agent.cli.core.submit") as mock_submit,
    ):
        result = _process_one(
            input_dir,
            make_config(),
            MagicMock(),
            non_interactive=False,
            dry_run=True,
            show_preview=False,
        )

    assert result["outcome"] == "dry-run"
    mock_submit.assert_not_called()
    assert mock_draft.call_count == 2

    first_kwargs = mock_draft.call_args_list[0].kwargs
    assert first_kwargs["attachment_paths"] == [fake_img]
    assert first_kwargs["preuploaded"] is None

    second_kwargs = mock_draft.call_args_list[1].kwargs
    # No re-upload: paths are withheld and the already-uploaded objects come back.
    assert second_kwargs["attachment_paths"] is None
    assert second_kwargs["preuploaded"] == [uploaded]


def test_print_submit_result_reports_attached_evidence(
    capsys: pytest.CaptureFixture,
) -> None:
    """The appended line tells the user the evidence went with the comment."""
    _print_submit_result(
        {
            "outcome": "appended",
            "work_item_id": 999,
            "url": "https://dev.azure.com/x",
            "type_label": "PBI",
            "response": {"comment_added": "Extra context added.", "attachments_added": 2},
        }
    )
    out = capsys.readouterr().out
    assert "Evidence attached: 2 file(s)" in out


def test_print_submit_result_omits_the_line_without_attachments(
    capsys: pytest.CaptureFixture,
) -> None:
    _print_submit_result(
        {
            "outcome": "appended",
            "work_item_id": 999,
            "url": "https://dev.azure.com/x",
            "type_label": "PBI",
            "response": {"comment_added": "Extra context added.", "attachments_added": 0},
        }
    )
    assert "Evidence attached" not in capsys.readouterr().out


def test_preview_labels_come_from_the_spec(capsys: pytest.CaptureFixture) -> None:
    """List fields print under their spec ``preview_label`` — "AC1:" for a PBI —
    so a new type gets a correct preview without touching the CLI."""
    spec = load_spec("product_backlog_item")
    draft_obj = make_draft(
        title="A title", acceptance_criteria=["first criterion", "second criterion"]
    )

    _print_preview(draft_obj, spec)

    err = capsys.readouterr().err
    assert "Type:   PBI (Product Backlog Item)" in err
    assert "  AC1: first criterion" in err
    assert "  AC2: second criterion" in err


# ── _process_one: needs_info + non_interactive ────────────────────────────────


def test_process_one_needs_info_non_interactive_returns_failed(
    tmp_path: Path,
) -> None:
    input_file = tmp_path / "issue.md"
    input_file.write_text("vague report")

    needs_info_response = DraftResponse(
        status="needs_info",
        missing=[MissingField(field="title", reason="unclear", prompt="What is the title?")],
    )

    cfg = make_config()
    recorder = MagicMock()

    with (
        patch("workitem_agent.cli.parse_input", return_value=_make_parsed_input()),
        patch("workitem_agent.cli.core.draft", return_value=needs_info_response),
    ):
        result = _process_one(
            input_file,
            cfg,
            recorder,
            non_interactive=True,
            dry_run=False,
            show_preview=False,
        )

    assert result["outcome"] == "failed"
    assert result["needs_info"] is not None
    assert result["needs_info"]["status"] == "needs_info"
    assert len(result["needs_info"]["missing"]) == 1


def test_process_one_needs_info_interactive_loops_and_recovers(
    tmp_path: Path,
    ready_response: DraftResponse,
    submit_created: SubmitResponseCreated,
) -> None:
    """An extraction-originated needs_info drives the interactive prompt loop,
    folds the user's answer back into the input, and recovers on the re-draft."""
    input_file = tmp_path / "issue.md"
    input_file.write_text("vague report")

    needs_info = DraftResponse(
        status="needs_info",
        missing=[
            MissingField(
                field="input",
                reason="extraction incomplete",
                prompt="Automatic extraction couldn't complete this PBI. Paste a short summary.",
            )
        ],
    )

    cfg = make_config()
    recorder = MagicMock()

    with (
        patch("workitem_agent.cli.parse_input", return_value=_make_parsed_input()),
        patch(
            "workitem_agent.cli.core.draft", side_effect=[needs_info, ready_response]
        ) as mock_draft,
        patch("workitem_agent.cli.core.submit", return_value=submit_created),
        patch("builtins.input", return_value="Here are the missing acceptance criteria."),
    ):
        result = _process_one(
            input_file,
            cfg,
            recorder,
            non_interactive=False,
            dry_run=False,
            show_preview=False,
        )

    assert result["outcome"] == "created"
    assert mock_draft.call_count == 2
    # The user's answer was folded into the accumulated input on the second draft.
    second_text = mock_draft.call_args_list[1].args[0]
    assert any("missing acceptance criteria" in chunk for chunk in second_text)


# ── _process_one: successful submit ──────────────────────────────────────────


def test_process_one_submit_created(
    tmp_path: Path,
    ready_response: DraftResponse,
    submit_created: SubmitResponseCreated,
) -> None:
    input_file = tmp_path / "issue.md"
    input_file.write_text("bug description")

    cfg = make_config()
    recorder = MagicMock()

    with (
        patch("workitem_agent.cli.parse_input", return_value=_make_parsed_input()),
        patch("workitem_agent.cli.core.draft", return_value=ready_response),
        patch("workitem_agent.cli.core.submit", return_value=submit_created),
    ):
        result = _process_one(
            input_file,
            cfg,
            recorder,
            non_interactive=True,
            dry_run=False,
            show_preview=False,
        )

    assert result["outcome"] == "created"
    assert result["work_item_id"] == 12345
    assert result["url"] is not None
    assert result["response"]["status"] == "created"


def test_process_one_submit_appended(
    tmp_path: Path,
    ready_response: DraftResponse,
) -> None:
    input_file = tmp_path / "issue.md"
    input_file.write_text("bug description")

    appended = SubmitResponseAppended(
        status="duplicate_appended",
        work_item_type="product_backlog_item",
        work_item_id=999,
        url="https://dev.azure.com/x",
        similarity=0.9,
        comment_added="Extra context added.",
    )

    cfg = make_config()
    recorder = MagicMock()

    with (
        patch("workitem_agent.cli.parse_input", return_value=_make_parsed_input()),
        patch("workitem_agent.cli.core.draft", return_value=ready_response),
        patch("workitem_agent.cli.core.submit", return_value=appended),
    ):
        result = _process_one(
            input_file,
            cfg,
            recorder,
            non_interactive=True,
            dry_run=False,
            show_preview=False,
        )

    assert result["outcome"] == "appended"
    assert result["work_item_id"] == 999


def test_process_one_submit_no_op(
    tmp_path: Path,
    ready_response: DraftResponse,
) -> None:
    input_file = tmp_path / "issue.md"
    input_file.write_text("bug description")

    no_op = SubmitResponseNoAction(
        status="duplicate_no_new_info",
        work_item_type="product_backlog_item",
        work_item_id=777,
        url="https://dev.azure.com/x",
        similarity=0.95,
        reason="Existing PBI covers this exactly.",
    )

    cfg = make_config()
    recorder = MagicMock()

    with (
        patch("workitem_agent.cli.parse_input", return_value=_make_parsed_input()),
        patch("workitem_agent.cli.core.draft", return_value=ready_response),
        patch("workitem_agent.cli.core.submit", return_value=no_op),
    ):
        result = _process_one(
            input_file,
            cfg,
            recorder,
            non_interactive=True,
            dry_run=False,
            show_preview=False,
        )

    assert result["outcome"] == "no-op"
    assert result["work_item_id"] == 777


# ── _process_one: error paths ────────────────────────────────────────────────


def test_process_one_empty_input_fails(tmp_path: Path) -> None:
    input_file = tmp_path / "issue.md"
    input_file.write_text("")

    empty_parsed = MagicMock()
    empty_parsed.text_content = []
    empty_parsed.attachment_paths = []

    cfg = make_config()
    recorder = MagicMock()

    with patch("workitem_agent.cli.parse_input", return_value=empty_parsed):
        result = _process_one(
            input_file,
            cfg,
            recorder,
            non_interactive=True,
            dry_run=False,
            show_preview=False,
        )

    assert result["outcome"] == "failed"
    assert "empty" in (result["error"] or "")


def test_process_one_empty_dir_reports_directory_error(tmp_path: Path) -> None:
    empty_parsed = MagicMock()
    empty_parsed.text_content = []
    empty_parsed.attachment_paths = []

    cfg = make_config()
    recorder = MagicMock()

    with patch("workitem_agent.cli.parse_input", return_value=empty_parsed):
        result = _process_one(
            tmp_path,
            cfg,
            recorder,
            non_interactive=True,
            dry_run=False,
            show_preview=False,
        )

    assert result["outcome"] == "failed"
    assert "directory" in (result["error"] or "")


def test_process_one_workitem_agent_error_fails(
    tmp_path: Path,
) -> None:
    input_file = tmp_path / "issue.md"
    input_file.write_text("bug")

    cfg = make_config()
    recorder = MagicMock()

    with (
        patch("workitem_agent.cli.parse_input", return_value=_make_parsed_input()),
        patch("workitem_agent.cli.core.draft", side_effect=PbiAgentError("LLM timeout")),
    ):
        result = _process_one(
            input_file,
            cfg,
            recorder,
            non_interactive=True,
            dry_run=False,
            show_preview=False,
        )

    assert result["outcome"] == "failed"
    assert "LLM timeout" in (result["error"] or "")


# ── --relations flag ──────────────────────────────────────────────────────────


def test_relations_flag_parses_to_relation_list() -> None:
    args = _build_parser().parse_args(["--relations", "parent:1,affects:2", "issue.md"])
    assert args.relations == [
        Relation(id=1, relation="parent"),
        Relation(id=2, relation="affects"),
    ]


def test_relations_flag_empty_string_clears_links() -> None:
    args = _build_parser().parse_args(["--relations", "", "issue.md"])
    assert args.relations == []


def test_relations_flag_omitted_is_none() -> None:
    args = _build_parser().parse_args(["issue.md"])
    assert args.relations is None


def test_relations_flag_invalid_id_exits_with_error(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as exc_info:
        _build_parser().parse_args(["--relations", "parent:abc", "issue.md"])
    assert exc_info.value.code == 2
    assert "id must be an integer" in capsys.readouterr().err


def test_overrides_from_args_maps_relations() -> None:
    rels = [Relation(id=1, relation="parent")]
    ns = argparse.Namespace
    assert _overrides_from_args(ns(relations=rels, work_item_type=None)) == {"relations": rels}
    assert _overrides_from_args(ns(relations=[], work_item_type=None)) == {"relations": []}
    assert _overrides_from_args(ns(relations=None, work_item_type=None)) is None


def test_overrides_from_args_maps_work_item_type() -> None:
    ns = argparse.Namespace
    assert _overrides_from_args(ns(relations=None, work_item_type="product_backlog_item")) == {
        "work_item_type": "product_backlog_item"
    }


def test_overrides_from_args_carries_type_and_relations_together() -> None:
    rels = [Relation(id=1, relation="parent")]
    overrides = _overrides_from_args(
        argparse.Namespace(relations=rels, work_item_type="product_backlog_item")
    )
    assert overrides == {"relations": rels, "work_item_type": "product_backlog_item"}


def test_type_flag_offers_the_registry_as_choices() -> None:
    """Choices come from the shipped specs, so a new type is selectable with no CLI edit."""
    from workitem_agent.cli import _build_parser
    from workitem_agent.witypes import available_types

    action = next(a for a in _build_parser()._actions if a.dest == "work_item_type")
    assert list(action.choices or []) == available_types()
    assert action.default is None


def test_unknown_type_is_rejected_by_argparse(capsys: pytest.CaptureFixture[str]) -> None:
    from workitem_agent.cli import _build_parser

    with pytest.raises(SystemExit) as exc:
        _build_parser().parse_args(["--type", "no_such_type", "issue.md"])
    assert exc.value.code == 2
    assert "invalid choice: 'no_such_type'" in capsys.readouterr().err


def test_type_flag_accepts_a_short_label() -> None:
    """argparse applies `type` before `choices`, so PBI is a slug by validation time."""
    args = _build_parser().parse_args(["--type", "PBI", "issue.md"])
    assert args.work_item_type == "product_backlog_item"


def test_type_flag_is_case_insensitive() -> None:
    parser = _build_parser()
    assert parser.parse_args(["--type", "Bug", "issue.md"]).work_item_type == "bug"
    assert (
        parser.parse_args(["--type", "PRODUCT_BACKLOG_ITEM", "issue.md"]).work_item_type
        == "product_backlog_item"
    )


def test_type_help_advertises_the_short_forms() -> None:
    from workitem_agent.witypes import type_aliases

    action = next(a for a in _build_parser()._actions if a.dest == "work_item_type")
    for alias, slug in type_aliases().items():
        assert alias in (action.help or "")
        assert slug in (action.help or "")


def test_process_one_forwards_overrides_to_draft(
    tmp_path: Path,
    ready_response: DraftResponse,
    submit_created: SubmitResponseCreated,
) -> None:
    input_file = tmp_path / "issue.md"
    input_file.write_text("bug description")

    overrides = {"relations": [Relation(id=760879, relation="parent")]}
    cfg = make_config()
    recorder = MagicMock()

    with (
        patch("workitem_agent.cli.parse_input", return_value=_make_parsed_input()),
        patch("workitem_agent.cli.core.draft", return_value=ready_response) as mock_draft,
        patch("workitem_agent.cli.core.submit", return_value=submit_created),
    ):
        _process_one(
            input_file,
            cfg,
            recorder,
            non_interactive=True,
            dry_run=False,
            show_preview=False,
            overrides=overrides,
        )

    assert mock_draft.call_args.kwargs["overrides"] == overrides


# ── _cmd_report: --dry-run + --json ──────────────────────────────────────────


def test_cmd_report_dry_run_json(
    config_file: Path,
    tmp_path: Path,
    ready_response: DraftResponse,
    capsys: pytest.CaptureFixture[str],
) -> None:
    input_file = tmp_path / "issue.md"
    input_file.write_text("bug description")

    args = _make_args(config_file, input_file, dry_run=True, json_output=True)

    with (
        patch("workitem_agent.cli.parse_input", return_value=_make_parsed_input()),
        patch("workitem_agent.cli.core.draft", return_value=ready_response),
        patch("workitem_agent.cli.core.submit") as mock_submit,
        patch("workitem_agent.cli.TelemetryRecorder"),
    ):
        rc = _cmd_report(args)

    assert rc == 0
    mock_submit.assert_not_called()

    captured = capsys.readouterr()
    data = json.loads(captured.out)
    assert data["status"] == "ready"


def test_cmd_report_json_success(
    config_file: Path,
    tmp_path: Path,
    ready_response: DraftResponse,
    submit_created: SubmitResponseCreated,
    capsys: pytest.CaptureFixture[str],
) -> None:
    input_file = tmp_path / "issue.md"
    input_file.write_text("bug description")

    args = _make_args(config_file, input_file, json_output=True)

    with (
        patch("workitem_agent.cli.parse_input", return_value=_make_parsed_input()),
        patch("workitem_agent.cli.core.draft", return_value=ready_response),
        patch("workitem_agent.cli.core.submit", return_value=submit_created),
        patch("workitem_agent.cli.TelemetryRecorder"),
    ):
        rc = _cmd_report(args)

    assert rc == 0

    captured = capsys.readouterr()
    data = json.loads(captured.out)
    assert data["status"] == "created"
    assert data["work_item_id"] == 12345


def test_cmd_report_json_processing_message_goes_to_stderr(
    config_file: Path,
    tmp_path: Path,
    ready_response: DraftResponse,
    submit_created: SubmitResponseCreated,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """TC-JSON-03: --json must not silence the progress message on stderr."""
    input_file = tmp_path / "issue.md"
    input_file.write_text("bug description")

    args = _make_args(config_file, input_file, json_output=True)

    with (
        patch("workitem_agent.cli.parse_input", return_value=_make_parsed_input()),
        patch("workitem_agent.cli.core.draft", return_value=ready_response),
        patch("workitem_agent.cli.core.submit", return_value=submit_created),
        patch("workitem_agent.cli.TelemetryRecorder"),
    ):
        rc = _cmd_report(args)

    assert rc == 0
    captured = capsys.readouterr()
    assert "Processing" in captured.err
    json.loads(captured.out)


def test_cmd_report_non_interactive_json_needs_info_prints_json(
    config_file: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    input_file = tmp_path / "issue.md"
    input_file.write_text("vague")

    needs_info = DraftResponse(
        status="needs_info",
        missing=[MissingField(field="title", reason="unclear", prompt="What's the title?")],
    )

    args = _make_args(config_file, input_file, non_interactive=True, json_output=True)

    with (
        patch("workitem_agent.cli.parse_input", return_value=_make_parsed_input("vague")),
        patch("workitem_agent.cli.core.draft", return_value=needs_info),
        patch("workitem_agent.cli.TelemetryRecorder"),
    ):
        rc = _cmd_report(args)

    assert rc == 1

    captured = capsys.readouterr()
    data = json.loads(captured.out)
    assert data["status"] == "needs_info"
    assert len(data["missing"]) == 1


def test_cmd_report_non_interactive_needs_info_emits_json_without_json_flag(
    config_file: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """--non-interactive alone (no --json) still emits structured JSON to stdout (DESIGN §11)."""
    input_file = tmp_path / "issue.md"
    input_file.write_text("vague")

    needs_info = DraftResponse(
        status="needs_info",
        missing=[MissingField(field="title", reason="unclear", prompt="What's the title?")],
    )

    args = _make_args(config_file, input_file, non_interactive=True)

    with (
        patch("workitem_agent.cli.parse_input", return_value=_make_parsed_input("vague")),
        patch("workitem_agent.cli.core.draft", return_value=needs_info),
        patch("workitem_agent.cli.TelemetryRecorder"),
    ):
        rc = _cmd_report(args)

    assert rc == 1

    captured = capsys.readouterr()
    data = json.loads(captured.out)
    assert data["status"] == "needs_info"
    assert any(m["field"] == "title" for m in data["missing"])


def test_cmd_report_failure_json_mode(
    config_file: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    input_file = tmp_path / "issue.md"
    input_file.write_text("bug")

    args = _make_args(config_file, input_file, json_output=True)

    with (
        patch("workitem_agent.cli.parse_input", return_value=_make_parsed_input()),
        patch("workitem_agent.cli.core.draft", side_effect=PbiAgentError("LLM error")),
        patch("workitem_agent.cli.TelemetryRecorder"),
    ):
        rc = _cmd_report(args)

    assert rc == 1

    captured = capsys.readouterr()
    data = json.loads(captured.out)
    assert data["status"] == "failed"
    assert "LLM error" in data["error"]


# ── _cmd_batch ────────────────────────────────────────────────────────────────


def test_cmd_batch_processes_each_subdir(
    config_file: Path,
    tmp_path: Path,
    ready_response: DraftResponse,
    submit_created: SubmitResponseCreated,
) -> None:
    batch_dir = tmp_path / "batch"
    batch_dir.mkdir()
    (batch_dir / "issue-1").mkdir()
    (batch_dir / "issue-1" / "description.md").write_text("Bug one")
    (batch_dir / "issue-2").mkdir()
    (batch_dir / "issue-2" / "description.md").write_text("Bug two")

    args = _make_args(config_file, batch_dir, batch=True)

    call_count = 0

    def fake_draft(*a: object, **kw: object) -> DraftResponse:
        nonlocal call_count
        call_count += 1
        return ready_response

    with (
        patch("workitem_agent.cli.parse_input", return_value=_make_parsed_input()),
        patch("workitem_agent.cli.core.draft", side_effect=fake_draft),
        patch("workitem_agent.cli.core.submit", return_value=submit_created),
        patch("workitem_agent.cli.TelemetryRecorder"),
    ):
        rc = _cmd_batch(args)

    assert rc == 0
    assert call_count == 2


def test_cmd_batch_partial_failure_returns_1(
    config_file: Path,
    tmp_path: Path,
    ready_response: DraftResponse,
    submit_created: SubmitResponseCreated,
) -> None:
    batch_dir = tmp_path / "batch"
    batch_dir.mkdir()
    (batch_dir / "ok-item").mkdir()
    (batch_dir / "ok-item" / "description.md").write_text("Good bug")
    (batch_dir / "bad-item").mkdir()
    (batch_dir / "bad-item" / "description.md").write_text("Problem")

    args = _make_args(config_file, batch_dir, batch=True)

    call_count = 0

    def flaky_draft(*a: object, **kw: object) -> DraftResponse:
        nonlocal call_count
        call_count += 1
        if call_count == 2:
            raise PbiAgentError("extraction failed")
        return ready_response

    with (
        patch("workitem_agent.cli.parse_input", return_value=_make_parsed_input()),
        patch("workitem_agent.cli.core.draft", side_effect=flaky_draft),
        patch("workitem_agent.cli.core.submit", return_value=submit_created),
        patch("workitem_agent.cli.TelemetryRecorder"),
    ):
        rc = _cmd_batch(args)

    assert rc == 1
    assert call_count == 2  # both items were attempted


def test_cmd_batch_json_output(
    config_file: Path,
    tmp_path: Path,
    ready_response: DraftResponse,
    submit_created: SubmitResponseCreated,
    capsys: pytest.CaptureFixture[str],
) -> None:
    batch_dir = tmp_path / "batch"
    batch_dir.mkdir()
    (batch_dir / "issue-1").mkdir()
    (batch_dir / "issue-1" / "description.md").write_text("Bug one")

    args = _make_args(config_file, batch_dir, batch=True, json_output=True)

    with (
        patch("workitem_agent.cli.parse_input", return_value=_make_parsed_input()),
        patch("workitem_agent.cli.core.draft", return_value=ready_response),
        patch("workitem_agent.cli.core.submit", return_value=submit_created),
        patch("workitem_agent.cli.TelemetryRecorder"),
    ):
        rc = _cmd_batch(args)

    assert rc == 0

    captured = capsys.readouterr()
    data = json.loads(captured.out)
    assert isinstance(data, list)
    assert len(data) == 1
    assert data[0]["outcome"] == "created"


def test_cmd_batch_dry_run(
    config_file: Path,
    tmp_path: Path,
    ready_response: DraftResponse,
    capsys: pytest.CaptureFixture[str],
) -> None:
    batch_dir = tmp_path / "batch"
    batch_dir.mkdir()
    (batch_dir / "issue-1").mkdir()
    (batch_dir / "issue-1" / "description.md").write_text("Bug one")

    args = _make_args(config_file, batch_dir, batch=True, dry_run=True, json_output=True)

    with (
        patch("workitem_agent.cli.parse_input", return_value=_make_parsed_input()),
        patch("workitem_agent.cli.core.draft", return_value=ready_response),
        patch("workitem_agent.cli.core.submit") as mock_submit,
        patch("workitem_agent.cli.TelemetryRecorder"),
    ):
        rc = _cmd_batch(args)

    assert rc == 0
    mock_submit.assert_not_called()

    captured = capsys.readouterr()
    data = json.loads(captured.out)
    assert data[0]["outcome"] == "dry-run"


def test_cmd_batch_not_a_directory(
    config_file: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    not_a_dir = tmp_path / "issue.md"
    not_a_dir.write_text("bug")

    args = _make_args(config_file, not_a_dir, batch=True)

    with patch("workitem_agent.cli.TelemetryRecorder"):
        rc = _cmd_batch(args)

    assert rc == 1


def test_cmd_batch_empty_directory(
    config_file: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    batch_dir = tmp_path / "batch"
    batch_dir.mkdir()
    # No subdirectories

    args = _make_args(config_file, batch_dir, batch=True)

    with patch("workitem_agent.cli.TelemetryRecorder"):
        rc = _cmd_batch(args)

    assert rc == 1


# ── _cmd_search ───────────────────────────────────────────────────────────────


def _make_search_args(config_file: Path, input_path: Path, **kwargs: object) -> argparse.Namespace:
    defaults = {
        "config": config_file,
        "input": input_path,
        "json_output": False,
        "search": True,
        "dry_run": False,
        "non_interactive": False,
        "batch": False,
    }
    defaults.update(kwargs)
    return argparse.Namespace(**defaults)


def _make_search_result(candidates: list[SearchCandidate] | None = None) -> SearchResponse:
    return SearchResponse(
        query="test query",
        candidates=candidates or [],
    )


def test_search_file_input(
    config_file: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """File path → content read via parse_input → core.search() called with file text."""
    monkeypatch.setenv("ADO_PAT", "fake-pat")

    notes_file = tmp_path / "notes.md"
    notes_file.write_text("login page crashes on logout")

    parsed = _make_parsed_input("login page crashes on logout")
    result = _make_search_result()

    args = _make_search_args(config_file, notes_file)

    with (
        patch("workitem_agent.cli.parse_input", return_value=parsed) as mock_parse,
        patch("workitem_agent.cli.core.search", return_value=result) as mock_search,
        patch("workitem_agent.cli.TelemetryRecorder"),
    ):
        rc = _cmd_search(args)

    assert rc == 0
    mock_parse.assert_called_once_with(notes_file)
    mock_search.assert_called_once()
    call_query = mock_search.call_args[0][0]
    assert "login page crashes on logout" in call_query


def test_search_dir_input(
    config_file: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Directory path → parse_input called → core.search() called."""
    monkeypatch.setenv("ADO_PAT", "fake-pat")

    issue_dir = tmp_path / "issue"
    issue_dir.mkdir()
    (issue_dir / "notes.md").write_text("some bug notes")

    parsed = _make_parsed_input("some bug notes")
    result = _make_search_result()

    args = _make_search_args(config_file, issue_dir)

    with (
        patch("workitem_agent.cli.parse_input", return_value=parsed) as mock_parse,
        patch("workitem_agent.cli.core.search", return_value=result) as mock_search,
        patch("workitem_agent.cli.TelemetryRecorder"),
    ):
        rc = _cmd_search(args)

    assert rc == 0
    mock_parse.assert_called_once_with(issue_dir)
    mock_search.assert_called_once()


def test_search_inline_text(
    config_file: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Non-existent path → treated as inline text, passed directly to core.search()."""
    monkeypatch.setenv("ADO_PAT", "fake-pat")

    inline_query = tmp_path / "session timeout 500 error"  # won't exist on disk
    result = _make_search_result()

    args = _make_search_args(config_file, inline_query)

    with (
        patch("workitem_agent.cli.core.search", return_value=result) as mock_search,
        patch("workitem_agent.cli.TelemetryRecorder"),
    ):
        rc = _cmd_search(args)

    assert rc == 0
    mock_search.assert_called_once()
    call_query = mock_search.call_args[0][0]
    assert "session timeout 500 error" in call_query


def test_search_json_output(
    config_file: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """--json → stdout is valid JSON with status 'search_results' and candidates list."""
    monkeypatch.setenv("ADO_PAT", "fake-pat")

    candidate = SearchCandidate(
        id=787869,
        title="Login page 500 on expired session",
        similarity=0.91,
        url="https://dev.azure.com/org/Proj/_workitems/edit/787869",
    )
    result = _make_search_result([candidate])

    inline_query = tmp_path / "login 500 on logout"
    args = _make_search_args(config_file, inline_query, json_output=True)

    with (
        patch("workitem_agent.cli.core.search", return_value=result),
        patch("workitem_agent.cli.TelemetryRecorder"),
    ):
        rc = _cmd_search(args)

    assert rc == 0
    captured = capsys.readouterr()
    data = json.loads(captured.out)
    assert data["status"] == "search_results"
    assert isinstance(data["candidates"], list)
    assert len(data["candidates"]) == 1
    assert data["candidates"][0]["id"] == 787869
    assert data["candidates"][0]["similarity"] == pytest.approx(0.91)


def test_search_human_output(
    config_file: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Human-readable output contains ID, title, and score for each candidate."""
    monkeypatch.setenv("ADO_PAT", "fake-pat")

    candidate = SearchCandidate(
        id=787869,
        title="Login page 500 on expired session",
        similarity=0.91,
        url="https://dev.azure.com/org/Proj/_workitems/edit/787869",
    )
    result = _make_search_result([candidate])

    inline_query = tmp_path / "login crashes"
    args = _make_search_args(config_file, inline_query)

    with (
        patch("workitem_agent.cli.core.search", return_value=result),
        patch("workitem_agent.cli.TelemetryRecorder"),
    ):
        rc = _cmd_search(args)

    assert rc == 0
    captured = capsys.readouterr()
    combined = captured.out + captured.err
    assert "787869" in combined
    assert "Login page 500" in combined
    assert "0.91" in combined


def test_search_no_matches(
    config_file: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Empty candidates list → exit 0 with 'no matches' message."""
    monkeypatch.setenv("ADO_PAT", "fake-pat")

    result = _make_search_result([])
    inline_query = tmp_path / "xyzzy irrelevant string"
    args = _make_search_args(config_file, inline_query)

    with (
        patch("workitem_agent.cli.core.search", return_value=result),
        patch("workitem_agent.cli.TelemetryRecorder"),
    ):
        rc = _cmd_search(args)

    assert rc == 0
    captured = capsys.readouterr()
    combined = captured.out + captured.err
    assert "No matching" in combined or "no match" in combined.lower()


def test_search_mutually_exclusive_dry_run(
    config_file: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """--search combined with --dry-run is rejected by _cmd_search itself."""
    inline_query = tmp_path / "login 500"
    args = _make_search_args(config_file, inline_query, dry_run=True)

    with patch("workitem_agent.cli.core.search") as mock_search:
        rc = _cmd_search(args)

    assert rc == 1
    mock_search.assert_not_called()
    captured = capsys.readouterr()
    assert "--search cannot be combined" in captured.err


# ── Evidence directory rename ─────────────────────────────────────────────────


def _make_evidence_dir(tmp_path: Path, name: str = "evidence") -> Path:
    d = tmp_path / name
    d.mkdir()
    (d / "description.md").write_text("The login page crashes.", encoding="utf-8")
    return d


def _run_with_submit(
    input_path: Path,
    draft_response: DraftResponse,
    submit_response: object,
    *,
    rename: bool,
    dry_run: bool = False,
) -> dict:
    cfg = make_config()
    with (
        patch("workitem_agent.cli.parse_input", return_value=_make_parsed_input()),
        patch("workitem_agent.cli.core.draft", return_value=draft_response),
        patch("workitem_agent.cli.core.submit", return_value=submit_response),
    ):
        return _process_one(
            input_path,
            cfg,
            MagicMock(),
            non_interactive=True,
            dry_run=dry_run,
            show_preview=False,
            rename_evidence_dir=rename,
        )


def test_no_rename_flag_defaults_to_false() -> None:
    assert _build_parser().parse_args(["issue.md"]).no_rename is False


def test_no_rename_flag_sets_true() -> None:
    assert _build_parser().parse_args(["--no-rename", "issue.md"]).no_rename is True


def test_process_one_renames_on_created(
    tmp_path: Path,
    ready_response: DraftResponse,
    submit_created: SubmitResponseCreated,
) -> None:
    evidence = _make_evidence_dir(tmp_path)

    result = _run_with_submit(evidence, ready_response, submit_created, rename=True)

    assert result["outcome"] == "created"
    assert result["renamed_to"] is not None
    assert Path(result["renamed_to"]).name == "12345 - evidence"
    assert (tmp_path / "12345 - evidence").is_dir()
    assert not evidence.exists()
    # `path` still answers "what was I asked to process?"
    assert Path(result["path"]).name == "evidence"


def test_process_one_renames_on_appended(
    tmp_path: Path,
    ready_response: DraftResponse,
) -> None:
    evidence = _make_evidence_dir(tmp_path)
    appended = SubmitResponseAppended(
        status="duplicate_appended",
        work_item_type="product_backlog_item",
        work_item_id=999,
        url="https://dev.azure.com/x",
        similarity=0.9,
        comment_added="Extra context added.",
    )

    result = _run_with_submit(evidence, ready_response, appended, rename=True)

    assert result["outcome"] == "appended"
    assert (tmp_path / "999 - evidence").is_dir()


def test_process_one_does_not_rename_on_no_op(
    tmp_path: Path,
    ready_response: DraftResponse,
) -> None:
    """A no-op reports a pre-existing item this run did not write to."""
    evidence = _make_evidence_dir(tmp_path)
    no_op = SubmitResponseNoAction(
        status="duplicate_no_new_info",
        work_item_type="product_backlog_item",
        work_item_id=777,
        url="https://dev.azure.com/x",
        similarity=0.95,
        reason="Existing PBI covers this exactly.",
    )

    result = _run_with_submit(evidence, ready_response, no_op, rename=True)

    assert result["outcome"] == "no-op"
    assert result["renamed_to"] is None
    assert evidence.is_dir()
    assert not (tmp_path / "777 - evidence").exists()


def test_process_one_does_not_rename_on_dry_run(
    tmp_path: Path,
    ready_response: DraftResponse,
    submit_created: SubmitResponseCreated,
) -> None:
    evidence = _make_evidence_dir(tmp_path)

    result = _run_with_submit(evidence, ready_response, submit_created, rename=True, dry_run=True)

    assert result["outcome"] == "dry-run"
    assert result["renamed_to"] is None
    assert evidence.is_dir()


def test_process_one_does_not_rename_on_failure(tmp_path: Path) -> None:
    evidence = _make_evidence_dir(tmp_path)
    cfg = make_config()

    with (
        patch("workitem_agent.cli.parse_input", return_value=_make_parsed_input()),
        patch("workitem_agent.cli.core.draft", side_effect=PbiAgentError("extraction failed")),
    ):
        result = _process_one(
            evidence,
            cfg,
            MagicMock(),
            non_interactive=True,
            dry_run=False,
            show_preview=False,
            rename_evidence_dir=True,
        )

    assert result["outcome"] == "failed"
    assert result["renamed_to"] is None
    assert evidence.is_dir()


def test_process_one_leaves_the_dir_alone_when_disabled(
    tmp_path: Path,
    ready_response: DraftResponse,
    submit_created: SubmitResponseCreated,
) -> None:
    evidence = _make_evidence_dir(tmp_path)

    result = _run_with_submit(evidence, ready_response, submit_created, rename=False)

    assert result["outcome"] == "created"
    assert result["renamed_to"] is None
    assert evidence.is_dir()


def test_process_one_does_not_rename_a_file_input(
    tmp_path: Path,
    ready_response: DraftResponse,
    submit_created: SubmitResponseCreated,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A single-file input is the ordinary case: no rename, and nothing said about it."""
    input_file = tmp_path / "issue.md"
    input_file.write_text("bug description", encoding="utf-8")

    result = _run_with_submit(input_file, ready_response, submit_created, rename=True)

    assert result["renamed_to"] is None
    assert input_file.exists()
    assert "renamed" not in capsys.readouterr().err.lower()


def test_process_one_reports_a_skipped_rename(
    tmp_path: Path,
    ready_response: DraftResponse,
    submit_created: SubmitResponseCreated,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A collision is reported on stderr and leaves both folders intact."""
    evidence = _make_evidence_dir(tmp_path)
    (tmp_path / "12345 - evidence").mkdir()

    result = _run_with_submit(evidence, ready_response, submit_created, rename=True)

    assert result["outcome"] == "created"
    assert result["renamed_to"] is None
    assert evidence.is_dir()
    assert "already exists" in capsys.readouterr().err


def test_process_one_survives_an_unexpected_rename_error(
    tmp_path: Path,
    ready_response: DraftResponse,
    submit_created: SubmitResponseCreated,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Best effort: nothing a rename can do may fail a run that created a work item."""
    evidence = _make_evidence_dir(tmp_path)
    cfg = make_config()

    with (
        patch("workitem_agent.cli.parse_input", return_value=_make_parsed_input()),
        patch("workitem_agent.cli.core.draft", return_value=ready_response),
        patch("workitem_agent.cli.core.submit", return_value=submit_created),
        patch(
            "workitem_agent.cli.evidence_dir.rename_for_work_item",
            side_effect=RuntimeError("boom"),
        ),
    ):
        result = _process_one(
            evidence,
            cfg,
            MagicMock(),
            non_interactive=True,
            dry_run=False,
            show_preview=False,
            rename_evidence_dir=True,
        )

    assert result["outcome"] == "created"
    assert result["work_item_id"] == 12345
    assert result["renamed_to"] is None
    assert "boom" in capsys.readouterr().err


def test_row_fields_prefers_the_renamed_name() -> None:
    fields = _row_fields(
        {
            "path": str(Path("/tmp/issues/evidence")),
            "renamed_to": str(Path("/tmp/issues/800001 - evidence")),
            "outcome": "created",
            "work_item_id": 800001,
            "type_label": "PBI",
            "url": "https://dev.azure.com/x",
            "error": None,
            "response": {"title": "T"},
        }
    )

    assert fields["source"] == "800001 - evidence"


def test_row_fields_falls_back_to_path() -> None:
    fields = _row_fields(
        {
            "path": str(Path("/tmp/issues/evidence")),
            "renamed_to": None,
            "outcome": "created",
            "work_item_id": 800001,
            "type_label": "PBI",
            "url": "https://dev.azure.com/x",
            "error": None,
            "response": {"title": "T"},
        }
    )

    assert fields["source"] == "evidence"


def test_submit_result_names_the_renamed_folder(capsys: pytest.CaptureFixture[str]) -> None:
    _print_submit_result(
        {
            "outcome": "created",
            "work_item_id": 800001,
            "url": "https://dev.azure.com/x",
            "type_label": "PBI",
            "renamed_to": str(Path("/tmp/issues/800001 - evidence")),
            "response": {"title": "T"},
        }
    )

    assert "Evidence folder: 800001 - evidence" in capsys.readouterr().out


def test_submit_result_omits_the_folder_line_without_a_rename(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The key is absent entirely in hand-built dicts elsewhere — must not raise."""
    _print_submit_result(
        {
            "outcome": "created",
            "work_item_id": 800001,
            "url": "https://dev.azure.com/x",
            "type_label": "PBI",
            "response": {"title": "T"},
        }
    )

    assert "Evidence folder" not in capsys.readouterr().out
