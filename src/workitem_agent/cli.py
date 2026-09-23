"""CLI entry point for workitem-report."""

from __future__ import annotations

import argparse
import asyncio
import json as _json
import logging
import os
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from dotenv import find_dotenv, load_dotenv

import workitem_agent
import workitem_agent.core as core
import workitem_agent.evidence_dir as evidence_dir
from workitem_agent.ado.client import AdoClient
from workitem_agent.ado.workitems import (
    fetch_type_fields,
    validate_area_path,
    validate_iteration_path,
)
from workitem_agent.config import load_config, resolve_type, tool_root
from workitem_agent.errors import (
    AdoAuthError,
    AdoNotFoundError,
    ConfigError,
    WorkItemAgentError,
)
from workitem_agent.input_parser import parse_input
from workitem_agent.models import (
    AgentConfig,
    Attachment,
    Draft,
    Relation,
    ResolvedTypeConfig,
)
from workitem_agent.relations import parse_relations_spec
from workitem_agent.telemetry import TelemetryRecorder, resolve_telemetry_path
from workitem_agent.witypes import available_types, canonical_type, type_aliases
from workitem_agent.witypes.spec import WorkItemTypeSpec


def _env_with_legacy(name: str, legacy: str, default: str) -> str:
    """Read WORKITEM_AGENT_* with a PBI_AGENT_* fallback for pre-rename setups."""
    return os.environ.get(name) or os.environ.get(legacy) or default


def _setup_logging(debug: bool = False) -> None:
    if debug:
        level_name = _env_with_legacy(
            "WORKITEM_AGENT_LOG_LEVEL", "PBI_AGENT_LOG_LEVEL", "DEBUG"
        ).upper()
        level = getattr(logging, level_name, logging.DEBUG)
        logging.basicConfig(
            stream=sys.stderr,
            level=level,
            format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        )
        logging.root.setLevel(level)
        logging.getLogger("workitem_agent").setLevel(level)
    else:
        level_name = _env_with_legacy(
            "WORKITEM_AGENT_LOG_LEVEL", "PBI_AGENT_LOG_LEVEL", "WARNING"
        ).upper()
        level = getattr(logging, level_name, logging.WARNING)
        logging.basicConfig(
            stream=sys.stderr,
            level=level,
            format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        )
        logging.root.setLevel(level)
        # Route workitem_agent.* to a NullHandler and cut off propagation so that
        # any subsequent setLevel(INFO) calls by third-party libraries cannot
        # resurrect suppressed records.
        _agent_log = logging.getLogger("workitem_agent")
        _agent_log.addHandler(logging.NullHandler())
        _agent_log.propagate = False
        for noisy in (
            "httpx",
            "sentence_transformers",
            "transformers",
            "huggingface_hub",
            "huggingface_hub.utils._http",
        ):
            logging.getLogger(noisy).setLevel(logging.ERROR)
        os.environ.setdefault("TQDM_DISABLE", "1")


def _relations_arg(value: str) -> list[Relation]:
    """argparse ``type`` adapter for ``--relations``.

    Delegates parsing to workitem_agent.relations.parse_relations_spec and re-raises
    its ValueError as an ArgumentTypeError so argparse reports a clean message.
    """
    try:
        return parse_relations_spec(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _type_help() -> str:
    """Help text for ``--type``, naming the short forms the registry accepts."""
    text = f"Work item type to create for this run. One of: {', '.join(available_types())}. "
    aliases = type_aliases()
    if aliases:
        short = ", ".join(f"{alias} = {slug}" for alias, slug in sorted(aliases.items()))
        text += f"Matching is case-insensitive, and short forms work: {short}. "
    return text + "Defaults to [defaults].work_item_type in the config."


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="workitem-report",
        description="AI-powered Azure DevOps work item reporter.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"workitem-report {workitem_agent.__version__}",
    )
    parser.add_argument(
        "--config",
        metavar="PATH",
        type=Path,
        default=None,
        help="Path to config file (default: auto-discover workitem-agent.toml).",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Validate configuration and ADO connectivity, then exit.",
    )
    parser.add_argument(
        "--non-interactive",
        action="store_true",
        help="Exit non-zero with structured error JSON instead of prompting for missing fields.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show draft preview; do not submit to ADO.",
    )
    parser.add_argument(
        "--json",
        dest="json_output",
        action="store_true",
        help="Emit raw JSON result to stdout for scripting.",
    )
    parser.add_argument(
        "--batch",
        action="store_true",
        help="Treat INPUT as a folder of folders; create one work item per subfolder.",
    )
    parser.add_argument(
        "--no-report",
        dest="no_report",
        action="store_true",
        help="Do not write a Markdown report file to the results directory for this run.",
    )
    parser.add_argument(
        "--no-rename",
        dest="no_rename",
        action="store_true",
        help=(
            "Do not rename the evidence directory to '<work item ID> - <name>' "
            "after a work item is created or appended to."
        ),
    )
    parser.add_argument(
        "--search",
        action="store_true",
        help=(
            "Search for existing related work items, across every configured type, "
            "without creating one. "
            "INPUT may be a file, directory, or inline text query."
        ),
    )
    parser.add_argument(
        "--type",
        dest="work_item_type",
        metavar="TYPE",
        # argparse applies `type` before checking `choices`, so a short form is
        # already a canonical slug by the time it is validated.
        type=canonical_type,
        choices=available_types(),
        default=None,
        help=_type_help(),
    )
    parser.add_argument(
        "--relations",
        metavar="SPEC",
        type=_relations_arg,
        default=None,
        help=(
            "Override the configured work-item links for this run. Comma-separated "
            "<relation>:<id> pairs, e.g. --relations 'parent:760879,affects:772322' "
            "(a bare <id> defaults to 'related'). Replaces [defaults].relations "
            "entirely; pass an empty string to create the work item with no links."
        ),
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Enable verbose logging (HTTP calls, model traces, etc.).",
    )
    parser.add_argument(
        "input",
        nargs="?",
        type=Path,
        default=None,
        metavar="INPUT",
        help="Path to a markdown file or directory to report as a work item.",
    )
    return parser


def _print_preview(
    draft_obj: Draft,
    spec: WorkItemTypeSpec,
    attachment_paths: list[Path] | None = None,
) -> None:
    """Print a human-readable preview of the draft to stderr. Required per DESIGN §8.5.

    The enumerated section is spec-driven: each list field that declares a
    ``preview_label`` prints as ``AC1:``, ``Repro 1:`` and so on, so a new type
    gets a correct preview without touching this function.
    """
    print("\n--- Draft Preview ---", file=sys.stderr)
    print(f"  Type:   {spec.label} ({spec.ado_name})", file=sys.stderr)
    print(f"  Title:  {draft_obj.title}", file=sys.stderr)
    print(f"  Area:   {draft_obj.area_path}", file=sys.stderr)
    print(f"  Sprint: {draft_obj.iteration_path}", file=sys.stderr)
    if draft_obj.relations:
        links = ", ".join(f"{r.relation} #{r.id}" for r in draft_obj.relations)
        print(f"  Links:  {links}", file=sys.stderr)
    if draft_obj.tags:
        print(f"  Tags:   {', '.join(draft_obj.tags)}", file=sys.stderr)
    for spec_field in spec.fields:
        if not spec_field.is_list() or not spec_field.preview_label:
            continue
        value = draft_obj.get(spec_field.name)
        if not isinstance(value, list):
            continue
        for i, item in enumerate(value, 1):
            print(f"  {spec_field.preview_label}{i}: {item}", file=sys.stderr)
    if attachment_paths:
        print("  Attachments:", file=sys.stderr)
        for p in attachment_paths:
            print(f"    {p.name}", file=sys.stderr)
    print("--- End Preview ---\n", file=sys.stderr)


def _print_submit_result(item: dict[str, Any]) -> None:
    """Print human-readable submit outcome to stdout."""
    outcome = item["outcome"]
    resp = item["response"] or {}
    label = item.get("type_label") or "work item"
    if outcome == "created":
        print(f"✓ Created {label} #{item['work_item_id']}")
        print(f"  {item['url']}")
        print(f"  Title: {resp.get('title', '')}")
        _print_renamed_evidence_folder(item)
        cross = resp.get("cross_type_matches", [])
        if cross:
            print("  Strong match(es) of a different type — reported, never appended to:")
            for m in cross:
                linked = " (linked)" if m.get("linked") else ""
                kind = m.get("work_item_type") or "work item"
                print(f"    {kind} #{m['id']} (score {m['similarity']:.2f}){linked}: {m['title']}")
                print(f"    {m['url']}")
        weak = resp.get("weak_matches", [])
        if weak:
            print("  Similar existing work items found:")
            for m in weak:
                kind = m.get("work_item_type") or "work item"
                print(f"    {kind} #{m['id']} (score {m['similarity']:.2f}): {m['title']}")
                print(f"    {m['url']}")
    elif outcome == "appended":
        print(f"✓ Appended to existing {label} #{item['work_item_id']}")
        print(f"  {item['url']}")
        _print_renamed_evidence_folder(item)
        print(f"  New info added: {resp.get('comment_added', '')}")
        n_attached = resp.get("attachments_added", 0)
        if n_attached:
            print(f"  Evidence attached: {n_attached} file(s)")
    else:  # no-op
        print(f"— No action taken (duplicate of {label} #{item['work_item_id']})")
        print(f"  {item['url']}")
        print(f"  Reason: {resp.get('reason', '')}")


def _print_renamed_evidence_folder(item: dict[str, Any]) -> None:
    """Name the evidence folder's new name, when this run renamed it.

    ``.get`` rather than ``[]``: callers elsewhere (and two existing tests) build
    result dicts by hand without this key.
    """
    renamed = item.get("renamed_to")
    if renamed:
        print(f"  Evidence folder: {Path(renamed).name}")


def _row_fields(item: dict[str, Any]) -> dict[str, Any]:
    """Derive display fields for one result, shared by the terminal table and report file.

    Returns: source, outcome, work_item_id (int|None), url (str|None),
             id_display ("#123" | "—"), type_label, title, details.
    """
    outcome = item["outcome"]
    # The post-rename name when there is one: it is the only version of the name
    # that still exists on disk, so it is the one that lets a reader go find the
    # folder this row is about.
    source = Path(item.get("renamed_to") or item["path"]).name
    work_item_id = item["work_item_id"]
    resp = item["response"] or {}

    if outcome == "failed":
        title = source
    elif outcome == "dry-run":
        draft = item.get("draft") or {}
        title = draft.get("title", source) if isinstance(draft, dict) else source
    else:
        title = resp.get("title", source)

    if outcome == "failed":
        details = item.get("error") or ""
    elif outcome == "no-op":
        details = resp.get("reason", "")
    elif outcome == "appended":
        details = resp.get("comment_added", "")
    else:
        details = ""

    return {
        "source": source,
        "outcome": outcome,
        "work_item_id": work_item_id,
        "type_label": item.get("type_label") or "—",
        "url": item.get("url"),
        "id_display": f"#{work_item_id}" if work_item_id is not None else "—",
        "title": title,
        "details": details,
    }


def _summary_line(results: list[dict[str, Any]]) -> str:
    """Build the '<N> processed — …' summary line shared by terminal and report file."""
    counts: dict[str, int] = {}
    for item in results:
        counts[item["outcome"]] = counts.get(item["outcome"], 0) + 1
    parts = [
        f"{counts[label]} {label}"
        for label in ("created", "appended", "no-op", "dry-run", "failed")
        if counts.get(label)
    ]
    return f"{len(results)} processed — {', '.join(parts) if parts else 'none'}"


def _print_batch_report(results: list[dict[str, Any]]) -> None:
    """Print batch summary table to stdout."""
    col_source = 28
    col_outcome = 11
    col_id = 10
    col_type = 8
    col_title = 50

    def _trunc(text: str, width: int) -> str:
        return text if len(text) <= width else text[: width - 1] + "…"

    header = (
        f"{'Source':<{col_source}}  {'Outcome':<{col_outcome}}  "
        f"{'ID':<{col_id}}  {'Type':<{col_type}}  Title"
    )
    sep = (
        f"{'-' * col_source}  {'-' * col_outcome}  {'-' * col_id}  "
        f"{'-' * col_type}  {'-' * col_title}"
    )
    print()
    print(header)
    print(sep)

    for item in results:
        f = _row_fields(item)
        # Failed rows have no real title; surface the error in the Title column instead.
        title = f["details"] if f["outcome"] == "failed" and f["details"] else f["title"]
        source = _trunc(f["source"], col_source)
        title = _trunc(title, col_title)
        print(
            f"{source:<{col_source}}  {f['outcome']:<{col_outcome}}  "
            f"{f['id_display']:<{col_id}}  {_trunc(f['type_label'], col_type):<{col_type}}  {title}"
        )

    print(sep)
    print(_summary_line(results))


def _slug(text: str) -> str:
    """Filesystem-safe slug for a report filename component."""
    safe = "".join(c if c.isalnum() or c in " -_." else "_" for c in text).strip()
    return safe.replace(" ", "_") or "report"


def _md_cell(text: str) -> str:
    """Escape a value for use inside a Markdown table cell."""
    return text.replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ").replace("\r", " ")


def _write_report_file(
    results: list[dict[str, Any]],
    *,
    source_label: str,
    dry_run: bool,
    cfg: AgentConfig,
    no_report: bool,
) -> Path | None:
    """Write a Markdown report of the run to <cwd>/<report.dir>. Return its path or None.

    Returns None (writing nothing) when suppressed via --no-report or [report].enabled.
    """
    if no_report or not cfg.report.enabled:
        return None

    out_dir = Path.cwd() / cfg.report.dir
    out_dir.mkdir(parents=True, exist_ok=True)
    now = datetime.now()
    out_path = out_dir / f"{_slug(source_label)}-{now.strftime('%Y%m%dT%H%M%S')}.md"

    lines: list[str] = ["# Work item report", ""]
    lines.append(f"- Source: `{source_label}`")
    lines.append(f"- Generated: {now.strftime('%Y-%m-%d %H:%M:%S')}")
    if dry_run:
        lines.append("- Mode: dry run — nothing submitted")
    lines += [
        "",
        "| Source | Outcome | ID | Type | Title | Details |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for item in results:
        f = _row_fields(item)
        if f["url"] and f["work_item_id"] is not None:
            id_md = f"[#{f['work_item_id']}]({f['url']})"
        else:
            id_md = f["id_display"]
        lines.append(
            f"| {_md_cell(f['source'])} | {f['outcome']} | {id_md} "
            f"| {_md_cell(f['type_label'])} | {_md_cell(f['title'])} | {_md_cell(f['details'])} |"
        )
    lines += ["", _summary_line(results), ""]

    out_path.write_text("\n".join(lines), encoding="utf-8")
    return out_path


async def _check_type_fields(client: AdoClient, tcfg: ResolvedTypeConfig) -> list[str]:
    """Confirm every field the spec writes exists on the live ADO type.

    The project's process template is customised, so a spec's ado_field names are
    a claim about *this* project that only the API can settle. Reports two things:
    fields the spec writes that the type does not have (an error — the create
    would 400), and fields ADO marks alwaysRequired that the spec never sets (a
    warning — ADO usually supplies a default, but not always).
    """
    spec = tcfg.spec
    try:
        live = await fetch_type_fields(client, spec.ado_name)
    except AdoNotFoundError:
        return [
            f"work item type '{spec.ado_name}' does not exist in this project "
            f"(required by --type {spec.slug})"
        ]

    errors: list[str] = []
    written = {f.ado_field for f in spec.persisted_fields()} | set(tcfg.constants)
    missing = sorted(name for name in written if name not in live)
    if missing:
        errors.append(
            f"type '{spec.ado_name}' has no field(s) {', '.join(missing)} — "
            f"the spec at witypes/{spec.slug}/spec.toml writes them"
        )
    else:
        print(
            f"  [OK] all {len(written)} spec field(s) exist on '{spec.ado_name}'",
            file=sys.stderr,
        )

    unset_required = sorted(
        name for name, always_required in live.items() if always_required and name not in written
    )
    if unset_required:
        print(
            f"  Note: '{spec.ado_name}' marks these required but the spec does not set them: "
            f"{', '.join(unset_required)}. ADO applies its own defaults; set them under "
            f"[types.{spec.slug}.constants] to be explicit.",
            file=sys.stderr,
        )
    return errors


async def _run_ado_checks(
    cfg: AgentConfig, tcfg: ResolvedTypeConfig, recorder: TelemetryRecorder
) -> list[str]:
    """Run all ADO connectivity, path and work-item-type checks.

    Paths come from the resolved type, so --check verifies the settings the
    run would actually use rather than the global defaults.

    Returns a list of error messages (empty = all good).
    """
    errors: list[str] = []
    ts_start = datetime.now(tz=UTC).isoformat(timespec="milliseconds")

    # Check LLM API key (non-blocking: --check must not require a working LLM)
    llm_key_var = cfg.llm.api_key_env_var
    if not os.environ.get(llm_key_var):
        print(
            f"  Warning: {llm_key_var} not set — LLM features will fail when used.",
            file=sys.stderr,
        )

    # Get ADO PAT
    pat = os.environ.get(cfg.azure_devops.pat_env_var)
    if not pat:
        errors.append(
            f"ADO PAT not set. Set the environment variable "
            f"'{cfg.azure_devops.pat_env_var}' and rerun."
        )
        ts_end = datetime.now(tz=UTC).isoformat(timespec="milliseconds")
        recorder.record(
            "check", outcome="failed", ts_start=ts_start, ts_end=ts_end, error_class="MissingPat"
        )
        return errors

    client = AdoClient(cfg.azure_devops.org_url, cfg.azure_devops.project, pat)

    # Validate area path
    area_path = tcfg.area_path
    try:
        await validate_area_path(client, area_path)
        print(f"  [OK] area_path '{area_path}' exists", file=sys.stderr)
        recorder.record(
            "check",
            outcome="ok",
            ado_status=200,
            ts_start=ts_start,
            ts_end=datetime.now(tz=UTC).isoformat(timespec="milliseconds"),
        )
    except AdoAuthError as exc:
        errors.append(str(exc))
        recorder.record(
            "check",
            outcome="failed",
            ado_status=exc.status,
            ts_start=ts_start,
            ts_end=datetime.now(tz=UTC).isoformat(timespec="milliseconds"),
            error_class="AdoAuthError",
        )
        return errors  # no point continuing if auth is broken
    except AdoNotFoundError as exc:
        errors.append(f"area_path '{area_path}' does not exist in ADO ({exc.status}).")
        recorder.record(
            "check",
            outcome="failed",
            ado_status=exc.status,
            ts_start=ts_start,
            ts_end=datetime.now(tz=UTC).isoformat(timespec="milliseconds"),
            error_class="AdoNotFoundError",
        )

    # Validate iteration path
    iteration_path = tcfg.iteration_path
    iter_start = datetime.now(tz=UTC).isoformat(timespec="milliseconds")
    try:
        await validate_iteration_path(client, iteration_path)
        print(f"  [OK] iteration_path '{iteration_path}' exists", file=sys.stderr)
        recorder.record(
            "check",
            outcome="ok",
            ado_status=200,
            ts_start=iter_start,
            ts_end=datetime.now(tz=UTC).isoformat(timespec="milliseconds"),
        )
    except AdoNotFoundError as exc:
        errors.append(f"iteration_path '{iteration_path}' does not exist in ADO ({exc.status}).")
        recorder.record(
            "check",
            outcome="failed",
            ado_status=exc.status,
            ts_start=iter_start,
            ts_end=datetime.now(tz=UTC).isoformat(timespec="milliseconds"),
            error_class="AdoNotFoundError",
        )

    # Confirm the spec's field map matches this project's process template.
    errors.extend(await _check_type_fields(client, tcfg))

    # Relation targets are not pre-validated; ADO rejects invalid links at create time.

    return errors


def _cmd_check(config_path: Path | None, work_item_type: str | None = None) -> int:
    """Validate config, ADO connectivity and the type's field map. Return exit code."""
    try:
        cfg = load_config(config_path)
        tcfg = resolve_type(cfg, work_item_type)
    except ConfigError as exc:
        print(f"workitem-report: configuration error\n  {exc}", file=sys.stderr)
        return 1

    org = cfg.azure_devops.org_url
    project = cfg.azure_devops.project
    print(f"Config OK  ({org} / {project})", file=sys.stderr)
    print(f"Type       {tcfg.slug}  ->  ADO '{tcfg.ado_name}'", file=sys.stderr)

    invocation_id = str(uuid.uuid4())
    tel_path = resolve_telemetry_path(cfg.telemetry.path, cfg.telemetry.enabled)
    recorder = TelemetryRecorder(invocation_id, tel_path)

    recorder.set_work_item_type(tcfg.slug)
    errors = asyncio.run(_run_ado_checks(cfg, tcfg, recorder))

    if errors:
        for err in errors:
            print(f"  [FAIL] {err}", file=sys.stderr)
        return 1

    print("All checks passed.", file=sys.stderr)
    return 0


def _process_one(
    input_path: Path,
    cfg: AgentConfig,
    recorder: TelemetryRecorder,
    *,
    non_interactive: bool,
    dry_run: bool,
    show_preview: bool = True,
    overrides: dict[str, object] | None = None,
    rename_evidence_dir: bool = False,
) -> dict[str, Any]:
    """Process one input path through draft + optional submit.

    ``rename_evidence_dir`` defaults to False: "on by default" is a CLI default,
    resolved from the flag and config by the caller. A library-ish helper should
    not touch the user's disk unless asked.

    Returns a result dict:
        path       — str of input_path, as given
        renamed_to — str | None (evidence dir's new path when this run renamed it)
        outcome    — "created" | "appended" | "no-op" | "dry-run" | "failed"
        work_item_id — int | None
        type_label   — str | None (short label of the created type, e.g. "PBI")
        url        — str | None
        error      — str | None (human-readable failure reason)
        needs_info — dict | None (structured needs_info payload for non-interactive failures)
        draft      — dict | None (DraftResponse.model_dump() for dry-run)
        response   — dict | None (SubmitResponse.model_dump() for submit outcomes)
    """
    path_str = str(input_path)
    _fail: dict[str, Any] = {
        "path": path_str,
        "renamed_to": None,
        "outcome": "failed",
        "work_item_id": None,
        "type_label": None,
        "url": None,
        "error": None,
        "needs_info": None,
        "draft": None,
        "response": None,
    }

    try:
        parsed = parse_input(input_path)
    except FileNotFoundError as exc:
        return {**_fail, "error": str(exc)}

    if not parsed.text_content and not parsed.attachment_paths:
        if input_path.is_dir():
            return {**_fail, "error": "no valid input files found in directory"}
        return {**_fail, "error": "input is empty"}

    accumulated_text: list[str] = parsed.text_content
    pending_attachments: list[Path] | None = parsed.attachment_paths or None
    # Attachments upload on the first pass only. Every later pass gets them back
    # via `preuploaded` — without that, a draft that needed clarification would
    # come back from extraction with an empty attachment list and lose its
    # evidence on both the create and the append path.
    uploaded: list[Attachment] = []
    first_pass = True

    while True:
        try:
            draft_response = core.draft(
                accumulated_text,
                attachment_paths=pending_attachments if first_pass else None,
                preuploaded=None if first_pass else uploaded,
                config=cfg,
                recorder=recorder,
                overrides=overrides,
            )
        except WorkItemAgentError as exc:
            return {**_fail, "error": str(exc)}
        finally:
            first_pass = False

        if draft_response.draft is not None and draft_response.draft.attachments:
            uploaded = list(draft_response.draft.attachments)

        for warning in draft_response.warnings:
            print(f"  Warning ({warning.field}): {warning.message}", file=sys.stderr)

        if draft_response.status == "ready":
            break

        # status == "needs_info"
        if non_interactive:
            payload = {
                "status": "needs_info",
                "missing": [m.model_dump() for m in draft_response.missing],
                "warnings": [w.model_dump() for w in draft_response.warnings],
            }
            return {**_fail, "error": "draft is incomplete (needs_info)", "needs_info": payload}

        # Interactive: prompt the user for each missing field
        print("\nSome fields need clarification:", file=sys.stderr)
        user_answers: list[str] = []
        for missing in draft_response.missing:
            print(f"\n  {missing.prompt}", file=sys.stderr)
            try:
                answer = input("> ").strip()
            except (EOFError, KeyboardInterrupt):
                return {**_fail, "error": "cancelled"}
            if answer:
                user_answers.append(f"Additional information for {missing.field}: {answer}")

        if not user_answers:
            return {**_fail, "error": "no answers provided, aborting"}

        accumulated_text = [*accumulated_text, "\n\n".join(user_answers)]

    assert draft_response.draft is not None

    # Resolved once and reused: preview labels, the dry-run row, and the submit
    # row all describe the same type, and resolve_type is not free.
    spec = resolve_type(cfg, draft_response.draft.work_item_type).spec

    if show_preview:
        _print_preview(draft_response.draft, spec, attachment_paths=pending_attachments)

    if dry_run:
        return {
            "path": path_str,
            "renamed_to": None,
            "outcome": "dry-run",
            "work_item_id": None,
            "type_label": spec.label,
            "url": None,
            "error": None,
            "needs_info": None,
            "draft": draft_response.model_dump(),
            "response": None,
        }

    try:
        result = core.submit(draft_response.draft, config=cfg, recorder=recorder)
    except WorkItemAgentError as exc:
        return {**_fail, "error": str(exc)}

    outcome_map = {
        "created": "created",
        "duplicate_appended": "appended",
        "duplicate_no_new_info": "no-op",
    }
    outcome = outcome_map.get(result.status, result.status)

    # Only "created" and "appended" consumed the evidence and own an ID worth
    # stamping on the folder. "no-op" reports a pre-existing item this run did
    # not write to; dry-run and every failure returned earlier.
    renamed_to: str | None = None
    if rename_evidence_dir and outcome in ("created", "appended") and result.work_item_id:
        # Best effort, and deliberately swallowing everything: the work item is
        # already in ADO and cannot be un-created, so no folder rename may turn a
        # successful run into a failed one. rename_for_work_item handles every
        # anticipated failure itself; this catch-all is for the unanticipated one.
        try:
            attempt = evidence_dir.rename_for_work_item(input_path, result.work_item_id)
        except Exception as exc:
            print(f"  Evidence folder not renamed: {exc}", file=sys.stderr)
        else:
            if attempt.renamed:
                renamed_to = str(attempt.path)
                print(f"  Renamed evidence folder to {attempt.path.name}", file=sys.stderr)
            elif attempt.note:
                print(f"  {attempt.note}", file=sys.stderr)

    return {
        "path": path_str,
        "renamed_to": renamed_to,
        "outcome": outcome,
        "work_item_id": result.work_item_id,
        "type_label": spec.label,
        "url": result.url,
        "error": None,
        "needs_info": None,
        "draft": None,
        "response": result.model_dump(),
    }


def _overrides_from_args(args: argparse.Namespace) -> dict[str, object] | None:
    """Build the per-invocation overrides dict from parsed CLI args.

    Returns None when no override flag was given (so draft() falls back to the
    configured defaults). An explicit ``--relations ""`` yields
    ``{"relations": []}``, which clears all links for the run.
    """
    overrides: dict[str, object] = {}
    rels = getattr(args, "relations", None)
    if rels is not None:
        overrides["relations"] = rels
    wit = getattr(args, "work_item_type", None)
    if wit is not None:
        overrides["work_item_type"] = wit
    return overrides or None


def _rename_evidence_dirs(args: argparse.Namespace, cfg: AgentConfig) -> bool:
    """Whether to rename evidence directories this run. Flag beats config.

    Mirrors --no-report / [report].enabled: the flag can only ever disable, so
    there is no --rename to re-enable against a config that says false. ``getattr``
    because callers build Namespaces by hand (see _overrides_from_args).
    """
    return cfg.evidence.rename_on_success and not getattr(args, "no_rename", False)


def _cmd_report(args: argparse.Namespace) -> int:
    """Single-item report. Return exit code."""
    try:
        cfg = load_config(args.config)
    except ConfigError as exc:
        print(f"workitem-report: configuration error\n  {exc}", file=sys.stderr)
        return 1

    invocation_id = str(uuid.uuid4())
    tel_path = resolve_telemetry_path(cfg.telemetry.path, cfg.telemetry.enabled)
    recorder = TelemetryRecorder(invocation_id, tel_path)

    print("Processing...", file=sys.stderr)

    item = _process_one(
        args.input,
        cfg,
        recorder,
        non_interactive=args.non_interactive,
        dry_run=args.dry_run,
        show_preview=not args.json_output,
        overrides=_overrides_from_args(args),
        rename_evidence_dir=_rename_evidence_dirs(args, cfg),
    )

    report_path = _write_report_file(
        [item],
        source_label=args.input.name,
        dry_run=args.dry_run,
        cfg=cfg,
        no_report=args.no_report,
    )
    if report_path is not None:
        print(f"Report written to {report_path}", file=sys.stderr)

    if item["outcome"] == "failed":
        if item["needs_info"] is not None:
            # --non-interactive always emits structured error JSON to stdout
            # (DESIGN §11; the needs_info payload is only produced in this mode).
            print(_json.dumps(item["needs_info"], indent=2))
        elif args.json_output:
            print(
                _json.dumps(
                    {"status": "failed", "path": item["path"], "error": item["error"]}, indent=2
                )
            )
        else:
            print(f"workitem-report: {item['error']}", file=sys.stderr)
            print("workitem-report: nothing was created.", file=sys.stderr)
        return 1

    if item["outcome"] == "dry-run":
        if args.json_output:
            print(_json.dumps(item["draft"], indent=2))
        else:
            # Preview was already shown by _process_one (show_preview=True in non-json mode)
            print("Dry run complete. Nothing was submitted.", file=sys.stderr)
        return 0

    # Success: created | appended | no-op
    assert item["response"] is not None
    if args.json_output:
        print(_json.dumps(item["response"], indent=2))
    else:
        _print_submit_result(item)
    return 0


def _cmd_batch(args: argparse.Namespace) -> int:
    """Batch mode: process each subdirectory of INPUT as one work item. Return exit code."""
    batch_dir = args.input
    if not batch_dir.is_dir():
        print(f"workitem-report: --batch requires a directory, got: {batch_dir}", file=sys.stderr)
        return 1

    try:
        cfg = load_config(args.config)
    except ConfigError as exc:
        print(f"workitem-report: configuration error\n  {exc}", file=sys.stderr)
        return 1

    subdirs = sorted(p for p in batch_dir.iterdir() if p.is_dir())
    if not subdirs:
        print(f"workitem-report: no subdirectories found in {batch_dir}", file=sys.stderr)
        return 1

    overrides = _overrides_from_args(args)
    rename_dirs = _rename_evidence_dirs(args, cfg)
    results: list[dict[str, Any]] = []
    for subdir in subdirs:
        invocation_id = str(uuid.uuid4())
        tel_path = resolve_telemetry_path(cfg.telemetry.path, cfg.telemetry.enabled)
        recorder = TelemetryRecorder(invocation_id, tel_path)

        item = _process_one(
            subdir,
            cfg,
            recorder,
            non_interactive=True,
            dry_run=args.dry_run,
            show_preview=False,
            overrides=overrides,
            rename_evidence_dir=rename_dirs,
        )
        results.append(item)

    if args.json_output:
        print(_json.dumps(results, indent=2))
    else:
        _print_batch_report(results)

    report_path = _write_report_file(
        results,
        source_label=batch_dir.name,
        dry_run=args.dry_run,
        cfg=cfg,
        no_report=args.no_report,
    )
    if report_path is not None:
        print(f"Report written to {report_path}", file=sys.stderr)

    failed_count = sum(1 for r in results if r["outcome"] == "failed")
    return 1 if failed_count else 0


def _cmd_search(args: argparse.Namespace) -> int:
    """Search for existing related work items without creating one. Return exit code."""
    if (
        getattr(args, "dry_run", False)
        or getattr(args, "batch", False)
        or getattr(args, "non_interactive", False)
    ):
        print(
            "workitem-report: --search cannot be combined with "
            "--dry-run, --batch, or --non-interactive",
            file=sys.stderr,
        )
        return 1

    if args.input is None:
        print(
            "workitem-report: --search requires an INPUT "
            "(file path, directory, or quoted text query)",
            file=sys.stderr,
        )
        return 1

    try:
        cfg = load_config(args.config)
    except ConfigError as exc:
        print(f"workitem-report: configuration error\n  {exc}", file=sys.stderr)
        return 1

    invocation_id = str(uuid.uuid4())
    tel_path = resolve_telemetry_path(cfg.telemetry.path, cfg.telemetry.enabled)
    recorder = TelemetryRecorder(invocation_id, tel_path)

    # Resolve query: existing file/dir → parse_input; non-existent path → inline text
    input_path: Path = args.input
    if input_path.exists():
        try:
            parsed = parse_input(input_path)
        except FileNotFoundError as exc:
            print(f"workitem-report: {exc}", file=sys.stderr)
            return 1
        if not parsed.text_content:
            print("workitem-report: no text content found in input", file=sys.stderr)
            return 1
        query = "\n\n".join(parsed.text_content)
    else:
        query = str(input_path)

    print("Searching for existing work items...", file=sys.stderr)

    try:
        result = core.search(query, config=cfg, recorder=recorder)
    except WorkItemAgentError as exc:
        if args.json_output:
            print(_json.dumps({"status": "failed", "error": str(exc)}, indent=2))
        else:
            print(f"workitem-report: search failed — {exc}", file=sys.stderr)
        return 1

    if args.json_output:
        print(
            _json.dumps(
                {
                    "status": "search_results",
                    "query": query[:120],
                    "candidates": [c.model_dump() for c in result.candidates],
                },
                indent=2,
            )
        )
        return 0

    if not result.candidates:
        print("No matching work items found.", file=sys.stderr)
        return 0

    # Search spans types, so the Type column is what tells the reader whether a
    # match is the same kind of thing they were about to file.
    col_score = 7
    col_id = 10
    col_type = max(4, *(len(c.work_item_type or "—") for c in result.candidates))
    col_title = 55
    print(f"\n  {'#':<4} {'Score':<{col_score}} {'ID':<{col_id}} {'Type':<{col_type}} Title")
    print(f"  {'-' * 4} {'-' * col_score} {'-' * col_id} {'-' * col_type} {'-' * col_title}")
    for i, c in enumerate(result.candidates, 1):
        title = c.title if len(c.title) <= col_title else c.title[: col_title - 1] + "…"
        item_type = c.work_item_type or "—"
        print(
            f"  {i:<4} {c.similarity:<{col_score}.2f} {c.id:<{col_id}} "
            f"{item_type:<{col_type}} {title}"
        )
    print(f"\n{len(result.candidates)} match(es) found. Nothing was created.")
    return 0


def _warn_if_invoked_by_the_old_name() -> None:
    """One stderr line when run as `pbi-report`, the pre-rename entry point.

    The alias still works and is not going away on a schedule; this exists so
    someone with it in a script finds out the new name without reading a
    changelog.
    """
    invoked = Path(sys.argv[0]).stem.lower()
    if invoked in {"pbi-report", "pbi_report"}:
        print(
            "pbi-report is now workitem-report; the old name still works. "
            "It creates Bugs and Features too — see --type.",
            file=sys.stderr,
        )


def main() -> None:
    load_dotenv(find_dotenv(usecwd=True))  # dev convenience; no-op if no .env found
    # Then the tool checkout's own .env, so it runs from any directory. load_dotenv
    # never overrides a variable already set, so the cwd .env and the shell win.
    load_dotenv(tool_root() / ".env")
    _warn_if_invoked_by_the_old_name()
    parser = _build_parser()
    args = parser.parse_args()
    _setup_logging(debug=args.debug)

    if args.check:
        sys.exit(_cmd_check(args.config, args.work_item_type))

    if args.search:
        sys.exit(_cmd_search(args))

    if args.input is None:
        parser.print_help(sys.stderr)
        sys.exit(0)

    if args.batch:
        sys.exit(_cmd_batch(args))

    sys.exit(_cmd_report(args))


if __name__ == "__main__":
    main()
