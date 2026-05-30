"""CLI entry point for pbi-report.

Phase 0: --version, --check (config only), --config.
Phase 1: --check extended with ADO connectivity and path validation.
Phase 2: positional file input (pbi-report ./issue.md).
Phase 3: interactive loop, --non-interactive flag, preview step.
Full flag set (--batch, --dry-run, etc.) added in Phase 8.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pbi_agent
import pbi_agent.core as core
from pbi_agent.ado.client import AdoClient
from pbi_agent.ado.workitems import (
    validate_area_path,
    validate_iteration_path,
    validate_parent_type,
)
from pbi_agent.config import load_config
from pbi_agent.errors import AdoAuthError, AdoNotFoundError, ConfigError, PbiAgentError
from pbi_agent.input_parser import parse_input
from pbi_agent.models import AgentConfig, Draft
from pbi_agent.telemetry import TelemetryRecorder, resolve_telemetry_path


def _setup_logging() -> None:
    level_name = os.environ.get("PBI_AGENT_LOG_LEVEL", "INFO").upper()
    level = getattr(logging, level_name, logging.INFO)
    logging.basicConfig(
        stream=sys.stderr,
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pbi-report",
        description="AI-powered Azure DevOps PBI reporter.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"pbi-report {pbi_agent.__version__}",
    )
    parser.add_argument(
        "--config",
        metavar="PATH",
        type=Path,
        default=None,
        help="Path to config file (default: auto-discover pbi-agent.toml).",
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
        "input",
        nargs="?",
        type=Path,
        default=None,
        metavar="INPUT",
        help="Path to a markdown file to report as a PBI.",
    )
    return parser


def _print_preview(draft_obj: Draft) -> None:
    """Print a human-readable preview of the draft to stderr. Required per DESIGN §8.5."""
    print("\n--- Draft Preview ---", file=sys.stderr)
    print(f"  Title:  {draft_obj.title}", file=sys.stderr)
    print(f"  Area:   {draft_obj.area_path}", file=sys.stderr)
    print(f"  Sprint: {draft_obj.iteration_path}", file=sys.stderr)
    if draft_obj.parent_id:
        print(f"  Parent: #{draft_obj.parent_id}", file=sys.stderr)
    if draft_obj.tags:
        print(f"  Tags:   {', '.join(draft_obj.tags)}", file=sys.stderr)
    for i, criterion in enumerate(draft_obj.acceptance_criteria, 1):
        print(f"  AC{i}: {criterion}", file=sys.stderr)
    print("--- End Preview ---\n", file=sys.stderr)


async def _run_ado_checks(cfg: AgentConfig, recorder: TelemetryRecorder) -> list[str]:
    """Run all ADO connectivity and path validation checks.

    Returns a list of error messages (empty = all good).
    """
    errors: list[str] = []
    ts_start = datetime.now(tz=UTC).isoformat(timespec="milliseconds")

    # Check LLM API key (non-blocking in Phase 1 — LLM not used yet)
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
    area_path = cfg.defaults.area_path
    try:
        await validate_area_path(client, area_path)
        print(f"  ✓ area_path '{area_path}' exists", file=sys.stderr)
        recorder.record(
            "check",
            outcome="ok",
            ado_status=200,
            ts_start=ts_start,
            ts_end=datetime.now(tz=UTC).isoformat(timespec="milliseconds"),
        )
    except AdoAuthError as exc:
        errors.append(
            f"ADO authentication failed ({exc.status}). "
            f"Check '{cfg.azure_devops.pat_env_var}' has 'Work Items (read & write)' scope."
        )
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
    iteration_path = cfg.defaults.iteration_path
    iter_start = datetime.now(tz=UTC).isoformat(timespec="milliseconds")
    try:
        await validate_iteration_path(client, iteration_path)
        print(f"  ✓ iteration_path '{iteration_path}' exists", file=sys.stderr)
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

    # Validate parent work item type (if configured)
    if cfg.defaults.parent_id is not None:
        parent_id = cfg.defaults.parent_id
        parent_start = datetime.now(tz=UTC).isoformat(timespec="milliseconds")
        try:
            work_item_type = await validate_parent_type(client, parent_id)
            if work_item_type != "Feature":
                errors.append(
                    f"parent_id {parent_id} is type '{work_item_type}', not 'Feature'. "
                    "Provide a Feature work item ID or omit parent_id."
                )
                recorder.record(
                    "check",
                    outcome="failed",
                    ado_status=200,
                    ts_start=parent_start,
                    ts_end=datetime.now(tz=UTC).isoformat(timespec="milliseconds"),
                    error_class="WrongParentType",
                )
            else:
                print(f"  ✓ parent_id {parent_id} is a Feature", file=sys.stderr)
                recorder.record(
                    "check",
                    outcome="ok",
                    ado_status=200,
                    ts_start=parent_start,
                    ts_end=datetime.now(tz=UTC).isoformat(timespec="milliseconds"),
                )
        except AdoNotFoundError as exc:
            errors.append(f"parent_id {parent_id} does not exist in ADO ({exc.status}).")
            recorder.record(
                "check",
                outcome="failed",
                ado_status=exc.status,
                ts_start=parent_start,
                ts_end=datetime.now(tz=UTC).isoformat(timespec="milliseconds"),
                error_class="AdoNotFoundError",
            )

    return errors


def _cmd_check(config_path: Path | None) -> int:
    """Validate config and ADO connectivity, return exit code."""
    try:
        cfg = load_config(config_path)
    except ConfigError as exc:
        print(f"pbi-report: configuration error\n  {exc}", file=sys.stderr)
        return 1

    org = cfg.azure_devops.org_url
    project = cfg.azure_devops.project
    print(f"Config OK  ({org} / {project})", file=sys.stderr)

    invocation_id = str(uuid.uuid4())
    tel_path = resolve_telemetry_path(cfg.telemetry.path, cfg.telemetry.enabled)
    recorder = TelemetryRecorder(invocation_id, tel_path)

    errors = asyncio.run(_run_ado_checks(cfg, recorder))

    if errors:
        for err in errors:
            print(f"  ✗ {err}", file=sys.stderr)
        return 1

    print("All checks passed.", file=sys.stderr)
    return 0


def _cmd_report(
    input_path: Path,
    config_path: Path | None,
    non_interactive: bool = False,
) -> int:
    """Parse a file, extract and validate fields, then create a PBI. Return exit code."""
    import json as _json

    try:
        cfg = load_config(config_path)
    except ConfigError as exc:
        print(f"pbi-report: configuration error\n  {exc}", file=sys.stderr)
        return 1

    invocation_id = str(uuid.uuid4())
    tel_path = resolve_telemetry_path(cfg.telemetry.path, cfg.telemetry.enabled)
    recorder = TelemetryRecorder(invocation_id, tel_path)

    try:
        parsed = parse_input(input_path)
    except FileNotFoundError as exc:
        print(f"pbi-report: {exc}", file=sys.stderr)
        return 1

    if not parsed.text_content and not parsed.attachment_paths:
        print("pbi-report: input is empty", file=sys.stderr)
        return 1

    # accumulated_text grows if the user provides additional context interactively
    accumulated_text: list[str] = parsed.text_content
    # Attachments are uploaded only on the first draft() call; URLs get injected into
    # accumulated_text so subsequent calls reuse them without re-uploading.
    pending_attachments: list[Path] | None = parsed.attachment_paths or None
    first_pass = True

    while True:
        try:
            draft_response = core.draft(
                accumulated_text,
                attachment_paths=pending_attachments if first_pass else None,
                config=cfg,
                recorder=recorder,
            )
        except PbiAgentError as exc:
            print(f"pbi-report: {exc}", file=sys.stderr)
            print("pbi-report: PBI was NOT created.", file=sys.stderr)
            return 1
        finally:
            first_pass = False

        # Surface non-blocking warnings regardless of status
        for warning in draft_response.warnings:
            print(f"  Warning ({warning.field}): {warning.message}", file=sys.stderr)

        if draft_response.status == "ready":
            break

        # status == "needs_info"
        if non_interactive:
            error_payload = {
                "status": "needs_info",
                "missing": [m.model_dump() for m in draft_response.missing],
                "warnings": [w.model_dump() for w in draft_response.warnings],
            }
            print(_json.dumps(error_payload, indent=2))
            return 1

        # Interactive: prompt the user for each missing field
        print("\nSome fields need clarification:", file=sys.stderr)
        user_answers: list[str] = []
        for missing in draft_response.missing:
            print(f"\n  {missing.prompt}", file=sys.stderr)
            try:
                answer = input("> ").strip()
            except (EOFError, KeyboardInterrupt):
                print("\npbi-report: cancelled", file=sys.stderr)
                return 1
            if answer:
                user_answers.append(f"Additional information for {missing.field}: {answer}")

        if not user_answers:
            print("pbi-report: no answers provided, aborting.", file=sys.stderr)
            return 1

        accumulated_text = [*accumulated_text, "\n\n".join(user_answers)]

    # Draft is ready — show preview (required per DESIGN §8.5) then submit
    assert draft_response.draft is not None
    _print_preview(draft_response.draft)

    try:
        result = core.submit(draft_response.draft, config=cfg, recorder=recorder)
    except PbiAgentError as exc:
        print(f"pbi-report: {exc}", file=sys.stderr)
        print("pbi-report: PBI was NOT created.", file=sys.stderr)
        return 1

    if result.status == "created":
        print(f"✓ Created PBI #{result.pbi_id}", file=sys.stderr)
        print(f"  {result.url}", file=sys.stderr)
        print(f"  Title: {result.title}", file=sys.stderr)
    elif result.status == "appended_to_existing":
        print(f"✓ Appended to existing PBI #{result.pbi_id}", file=sys.stderr)
        print(f"  {result.url}", file=sys.stderr)
        print(f"  New info added: {result.comment_added}", file=sys.stderr)
    else:
        print(f"— No action taken (duplicate of PBI #{result.pbi_id})", file=sys.stderr)
        print(f"  {result.url}", file=sys.stderr)
        print(f"  Reason: {result.reason}", file=sys.stderr)
    return 0


def main() -> None:
    _setup_logging()
    parser = _build_parser()
    args = parser.parse_args()

    if args.check:
        sys.exit(_cmd_check(args.config))

    if args.input:
        sys.exit(_cmd_report(args.input, args.config, non_interactive=args.non_interactive))

    parser.print_help(sys.stderr)
    sys.exit(0)


if __name__ == "__main__":
    main()
