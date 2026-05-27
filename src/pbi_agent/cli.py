"""CLI entry point for pbi-report.

Phase 0 implements --version, --check, and --config only.
Full flag set (--batch, --dry-run, etc.) is added in Phase 8.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

import pbi_agent
from pbi_agent.config import load_config
from pbi_agent.errors import ConfigError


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
        help="Validate configuration and exit.",
    )
    return parser


def _cmd_check(config_path: Path | None) -> int:
    """Validate config, report result, return exit code."""
    try:
        cfg = load_config(config_path)
    except ConfigError as exc:
        print(f"pbi-report: configuration error\n  {exc}", file=sys.stderr)
        return 1

    org = cfg.azure_devops.org_url
    project = cfg.azure_devops.project
    print(f"Config OK  ({org} / {project})", file=sys.stderr)
    print(
        "Note: Phase 0 only. ADO connectivity, area/iteration path resolution,\n"
        "      and embedding model checks are added in Phase 1.",
        file=sys.stderr,
    )
    return 0


def main() -> None:
    _setup_logging()
    parser = _build_parser()
    args = parser.parse_args()

    if args.check:
        sys.exit(_cmd_check(args.config))

    parser.print_help(sys.stderr)
    sys.exit(0)


if __name__ == "__main__":
    main()
