"""Increment the PATCH version of each changed prompt file.

Scans git status for modified/untracked .md files under src/workitem_agent/prompts/.
For each changed file, bumps its 'version:' PATCH component and updates
'last_modified:' to today's date (YYYY-MM-DD).

Usage:
    python scripts/bump_prompts.py        # normal pre-commit usage
    python scripts/bump_prompts.py --init # one-time: stamp all prompts with 1.0.0
"""

import re
import subprocess
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).parent.parent
PROMPTS_DIR = ROOT / "src" / "workitem_agent" / "prompts"

SEMVER = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
VERSION_RE = re.compile(r"^(\s*version:\s*)(\d+\.\d+\.\d+)([ \t]*)$", re.MULTILINE)
LASTMOD_RE = re.compile(r"^(\s*last_modified:\s*)(\d{4}-\d{2}-\d{2})([ \t]*)$", re.MULTILINE)
CLOSE_RE = re.compile(r"([ \t]*-->)")

TODAY = date.today().isoformat()


def bump(v: str) -> str:
    m = SEMVER.match(v.strip())
    if not m:
        print(f"ERROR: '{v}' is not valid MAJOR.MINOR.PATCH", file=sys.stderr)
        sys.exit(1)
    return f"{m.group(1)}.{m.group(2)}.{int(m.group(3)) + 1}"


def insert_fields(text: str) -> str:
    """Insert version 1.0.0 + last_modified before the first --> in the file."""
    return CLOSE_RE.sub(
        lambda mo: f"version: 1.0.0\nlast_modified: {TODAY}\n{mo.group(1)}",
        text,
        count=1,
    )


def update_fields(text: str) -> tuple[str, str, str]:
    """Bump existing version PATCH and refresh last_modified."""
    mv = VERSION_RE.search(text)
    if not mv:
        raise ValueError("version: field missing")
    old = mv.group(2)
    new = bump(old)
    text = VERSION_RE.sub(lambda m: f"{m.group(1)}{new}", text, count=1)
    text = LASTMOD_RE.sub(lambda m: f"{m.group(1)}{TODAY}", text, count=1)
    return text, old, new


def process(path: Path) -> tuple[str, str]:
    text = path.read_text(encoding="utf-8")
    if VERSION_RE.search(text) and LASTMOD_RE.search(text):
        new_text, old_v, new_v = update_fields(text)
    else:
        new_text = insert_fields(text)
        old_v, new_v = "(none)", "1.0.0"
    path.write_text(new_text, encoding="utf-8")
    return old_v, new_v


def changed_prompts() -> list[Path]:
    """Return .md prompt paths that git status shows as modified or untracked."""
    out = subprocess.run(
        ["git", "status", "--porcelain"],
        capture_output=True,
        text=True,
        check=True,
        cwd=str(ROOT),
    )
    result = []
    for line in out.stdout.splitlines():
        rel = line[3:].strip().split(" -> ")[-1].strip('"')
        p = (ROOT / rel).resolve()
        try:
            p.relative_to(PROMPTS_DIR)
        except ValueError:
            continue
        if p.suffix == ".md":
            result.append(p)
    return sorted(result)


def main() -> None:
    if not PROMPTS_DIR.exists():
        print(f"ERROR: {PROMPTS_DIR} not found", file=sys.stderr)
        sys.exit(1)

    init_mode = "--init" in sys.argv
    targets = sorted(PROMPTS_DIR.glob("*.md")) if init_mode else changed_prompts()

    if not targets:
        print("No changed prompt files found.")
        return

    for path in targets:
        old_v, new_v = process(path)
        rel = path.relative_to(ROOT)
        print(f"{old_v} -> {new_v}")
        print(f"  updated: {rel}")


if __name__ == "__main__":
    main()
