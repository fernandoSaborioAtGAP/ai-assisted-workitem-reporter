# workitem-agent

Reports Azure DevOps work items — Product Backlog Items, Bugs, and Features —
from freeform evidence. Forked from `ai-assisted-pbi-reporter` at `48f28050`,
which supported only Product Backlog Items.

Authoritative specs live in `docs/`:
- `DESIGN.md` — what to build
- `IMPLEMENTATION.md` — how to build it (project layout, phases, testing)
- `archive/DESIGN-pbi-v1.md` — the superseded PBI-only design, for reference only

Work strictly phase-by-phase per `IMPLEMENTATION.md` §6.
Do not skip ahead. Stop at each phase's definition-of-done and surface
results for review before starting the next phase.

When IMPLEMENTATION.md says "from §X of DESIGN", read DESIGN §X
before writing code for that piece.

## Architecture invariants

These keep per-type behaviour from leaking into the pipeline. Each is enforced
by a test; if you are fighting one, the seam is wrong — stop and reconsider.

1. **`src/workitem_agent/engine/` must never name a work item type.** No `Bug`,
   no `Feature`, no `Product Backlog Item`, no `pbi`. Per-type behaviour arrives
   as a spec argument.
2. **`src/workitem_agent/witypes/` contains no behaviour** — only `*.toml`,
   `*.md`, and the loader modules (`spec.py`, `__init__.py`). It must not import
   `anthropic` or `httpx`; rule primitives needing an LLM receive a callable via
   the `RuleContext` the validator passes in.
3. **Adding a work item type touches `witypes/<slug>/` and fixtures only.** If
   you are editing `engine/` or `ado/workitems.py` to add a type, stop.

## Version management

`pyproject.toml` is the source of truth for the project version; `VERSION`
(repo root) mirrors it. `bump_patch.py` keeps the two in sync.

### Before every git commit

1. Run: `python scripts/bump_patch.py`
2. Run: `python scripts/bump_prompts.py`
3. Stage every file reported as updated by either script (each prints `  updated: <path>`).
4. Include those files in the commit.

Minor and major bumps are manual only — never bump MINOR or MAJOR automatically.
This applies to both the app version (VERSION / pyproject.toml) and prompt versions.

### When a new prompt file is first created

New untracked `.md` files anywhere under `src/workitem_agent/witypes/`
(including nested `common/prompts/` and `<slug>/prompts/` directories) are
picked up automatically by `bump_prompts.py` on the next pre-commit run — no
manual `--init` needed.
