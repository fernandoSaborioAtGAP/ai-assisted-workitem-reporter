"""Increment the PATCH component of the project version.

Reads VERSION at the repo root, bumps PATCH by 1, writes it back.
If pyproject.toml exists, updates its version field too.
Prints: old_version -> new_version
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
VERSION_FILE = ROOT / "VERSION"
PYPROJECT_FILE = ROOT / "pyproject.toml"

SEMVER = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")


def bump(version: str) -> str:
    m = SEMVER.match(version.strip())
    if not m:
        print(
            f"ERROR: '{version.strip()}' is not a valid MAJOR.MINOR.PATCH version", file=sys.stderr
        )
        sys.exit(1)
    major, minor, patch = m.group(1), m.group(2), int(m.group(3))
    return f"{major}.{minor}.{patch + 1}"


def main() -> None:
    if not VERSION_FILE.exists():
        print(f"ERROR: {VERSION_FILE} not found", file=sys.stderr)
        sys.exit(1)

    old = VERSION_FILE.read_text().strip()
    new = bump(old)

    VERSION_FILE.write_text(new + "\n")
    print(f"{old} -> {new}")
    print("  updated: VERSION")

    if PYPROJECT_FILE.exists():
        text = PYPROJECT_FILE.read_text()
        # Only replace version under [project] section
        updated = re.sub(
            r'(?m)(^\[project\].*?^\s*version\s*=\s*")[^"]+(")',
            lambda mo: mo.group(0).replace(old, new),
            text,
            flags=re.DOTALL,
        )
        if updated == text:
            # Fallback: simple replacement of the version line anywhere
            updated = re.sub(r'(?m)^(version\s*=\s*")[^"]+(")', rf"\g<1>{new}\2", text)
        if updated != text:
            PYPROJECT_FILE.write_text(updated)
            print("  updated: pyproject.toml")


if __name__ == "__main__":
    main()
