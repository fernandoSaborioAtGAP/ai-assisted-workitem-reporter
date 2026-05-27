# pbi-agent

Authoritative specs live in `docs/`:
- `DESIGN.md` — what to build
- `IMPLEMENTATION.md` — how to build it (project layout, phases, testing)

Work strictly phase-by-phase per `IMPLEMENTATION.md` §6.
Do not skip ahead. Stop at each phase's definition-of-done and surface
results for review before starting the next phase.

When IMPLEMENTATION.md says "from §X of DESIGN", read DESIGN §X
before writing code for that piece.

## Version management

The project version is stored in `VERSION` (repo root).
Until `pyproject.toml` exists, `VERSION` is the sole source of truth.
Once `pyproject.toml` exists, it is the source of truth; `VERSION` mirrors it.

### Before every git commit

1. Run: `python scripts/bump_patch.py`
2. Stage every file it reports as updated (printed to stdout).
3. Include those files in the commit.

Minor and major bumps are manual only — never bump MINOR or MAJOR automatically.

### When pyproject.toml is first created (Phase 0)

Set its `version` field to the current value in `VERSION` (not a hardcoded
string — `VERSION` may have been bumped multiple times by then).
After that, `bump_patch.py` keeps both files in sync automatically.