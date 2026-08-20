"""Rename an evidence directory in place to '<work item ID> - <original name>'.

A post-submit courtesy that makes a folder on disk findable from the work item it
produced, and marks it as already reported. See DESIGN §5.3.

**Best effort, always.** By the time any of this runs the work item already exists
in Azure DevOps and cannot be un-created, so no failure here may change the
outcome of the run: `rename_for_work_item` returns a `RenameOutcome` on every
path and never raises. It also never logs — `cli._setup_logging` attaches a
`NullHandler` outside `--debug`, so anything logged would be swallowed. The
reason for a non-rename is *returned*, and the CLI prints it to stderr.

Deliberately not part of `core.draft`/`submit`: MCP is stateless and has no
evidence directory at submit time. Deliberately not part of `input_parser`
either — that module is a pure reader, and its read-only guarantee is what makes
the ordering safe (nothing reads the evidence directory after `core.submit()`
returns, so the rename cannot invalidate a path something else still needs).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

# Byte-exact to what we write: digits, one ASCII space, U+002D, one ASCII space,
# a non-empty remainder. Deliberately not tolerant of `\s*` or an en-dash — a
# loose pattern would treat a hand-made folder like "2024 - Q1 findings" as a
# stale prefix and rewrite it. `\d+` rather than `\d{5,}` because recognising
# *any* width of ID is what guarantees an already-tagged folder is left alone;
# narrowing it to spare 4-digit years would let prefixes stack on a project
# whose work item IDs are short.
_ID_PREFIX_RE = re.compile(r"(?P<id>\d+) - (?P<rest>.+)")

# Windows allows 259 usable characters in a path (MAX_PATH 260, including the
# NUL). Prefixing a directory lengthens every path beneath it, and MoveFileEx
# validates only the directory's own path — so an over-long rename "succeeds"
# and strands the files inside from every tool that is not long-path aware.
# Module-level so a test can lower it instead of building a 260-char tree.
_MAX_PATH_CHARS = 259


@dataclass(frozen=True)
class RenameOutcome:
    """What the directory looks like now, and why it is not what was asked for.

    path    — the directory after the attempt (the input path when nothing happened)
    renamed — True only when this call moved it
    note    — user-facing reason, set only for non-renames worth reporting
    """

    path: Path
    renamed: bool
    note: str | None


def prefixed_dir_name(current_name: str, work_item_id: int) -> str:
    """'<work_item_id> - <name>', never stacking onto an existing '<digits> - ' prefix.

    Returns `current_name` unchanged when it already carries this exact ID, which
    is what makes a re-run idempotent. A *different* leading ID is replaced, not
    prepended to.

    Pure: no filesystem access, no logging.
    """
    match = _ID_PREFIX_RE.fullmatch(current_name)
    if match is not None and int(match["id"]) == work_item_id:
        return current_name

    base = match["rest"] if match is not None else current_name
    # Windows silently strips trailing dots and spaces from a rename target, so
    # strip them ourselves — otherwise we land on a name we did not compute and
    # fail to recognise it as ours on the next run.
    base = base.strip().rstrip(" .")
    if not base:
        return str(work_item_id)
    return f"{work_item_id} - {base}"


def rename_for_work_item(dir_path: Path, work_item_id: int) -> RenameOutcome:
    """Rename `dir_path` in place to '<work_item_id> - <original name>'.

    Never raises. A rename that cannot happen is reported through the returned
    outcome's `note`; a work item that was created must not be turned into a
    failed run by a cosmetic folder rename.

    Two Windows hazards need no handling here, noted so nobody adds a check for
    them: a reserved device name is unreachable (every name we produce starts
    with a digit, and a directory named CON cannot exist to be renamed in the
    first place), and a cross-device rename is impossible because the target is
    always a sibling of the source.
    """
    try:
        dir_path = dir_path.resolve()
    except OSError as exc:
        return RenameOutcome(dir_path, False, f"evidence folder not renamed: {exc.strerror or exc}")

    # A single-file input is the ordinary case for `workitem-report ./issue.md`,
    # and a missing path is nothing to report either — stay silent for both.
    if not dir_path.is_dir():
        return RenameOutcome(dir_path, False, None)

    current = dir_path.name
    new_name = prefixed_dir_name(current, work_item_id)
    if new_name == current:
        return RenameOutcome(dir_path, False, None)

    target = dir_path.parent / new_name

    growth = len(new_name) - len(current)
    try:
        deepest = max(
            (len(str(child)) for child in dir_path.rglob("*")),
            default=len(str(dir_path)),
        )
    except OSError as exc:
        return RenameOutcome(dir_path, False, f"evidence folder not renamed: {exc.strerror or exc}")
    if deepest + growth > _MAX_PATH_CHARS:
        return RenameOutcome(
            dir_path,
            False,
            f"evidence folder not renamed: '{new_name}' would push a file inside it "
            f"past the {_MAX_PATH_CHARS}-character path limit",
        )

    # Never clobber. Path.exists() is case-insensitive on Windows, so this also
    # catches a target differing only in case. A case-only rename of the folder
    # onto itself cannot reach here — the equality check above short-circuits it.
    if target.exists():
        return RenameOutcome(
            dir_path,
            False,
            f"evidence folder not renamed: '{new_name}' already exists alongside it",
        )

    try:
        # Path.rename, not os.replace: replace clobbers wherever the OS permits,
        # and destroying an unrelated folder to satisfy a cosmetic rename is not
        # a trade worth making. The exists() check above makes both platforms
        # behave alike; this call is the atomic backstop for the race between
        # the two, and that race lands here as an OSError.
        dir_path.rename(target)
    except OSError as exc:
        return RenameOutcome(
            dir_path,
            False,
            f"evidence folder not renamed: {exc.strerror or exc} ('{current}')",
        )

    return RenameOutcome(target, True, None)
