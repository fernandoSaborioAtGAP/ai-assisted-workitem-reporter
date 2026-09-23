# Work Item Agent

AI-assisted reporter for Azure DevOps **Product Backlog Items, Bugs and Features**. Takes a freeform description (chat, markdown file, or directory of files), drafts a well-formed work item of the type you ask for, checks for semantic duplicates, and submits it to Azure DevOps. If a duplicate of the same type is found and the new report adds information, it appends to that item's Discussion instead of creating a new one.

This supersedes `ai-assisted-pbi-reporter`, which created only Product Backlog Items. It is a strict superset: the same input produces the same PBI, verified against that repo at commit `48f28050` (see [tests/unit/test_parity_baseline.py](tests/unit/test_parity_baseline.py)).

The work item type is always an **explicit choice** — `--type bug` — never inferred from the evidence.

## Documentation

- [docs/DESIGN.md](docs/DESIGN.md) — what the agent does, the type-spec model, the conversation protocol, the ADO integration
- [docs/IMPLEMENTATION.md](docs/IMPLEMENTATION.md) — how the project is structured, the build phases, testing strategy
- [docs/BACKLOG.md](docs/BACKLOG.md) — deferred work and ideas
- [docs/archive/DESIGN-pbi-v1.md](docs/archive/DESIGN-pbi-v1.md) — the superseded PBI-only design

## Quick start

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```bash
git clone <repo>
cd 'AI Assisted Work Item Reporter'
uv sync
cp .env.example .env       # fill in ADO_PAT and ANTHROPIC_API_KEY
```

Edit `workitem-agent.toml` to match your Azure DevOps project (org URL, project name, default area and iteration paths).

You don't have to run the tool from this directory. When the current directory has no `workitem-agent.toml` and `~/.config/workitem-agent/config.toml` doesn't exist, it falls back to the `workitem-agent.toml` and `.env` in this checkout. That works for source and editable installs, e.g. `uv tool install --editable .`. Reports still go to `[report].dir` under the directory you run from; set an absolute path there to keep them in one place.

Verify setup — once per type you intend to create:

```bash
uv run workitem-report --check --type product_backlog_item
uv run workitem-report --check --type bug
```

This confirms the config parses, the PAT authenticates, the configured area and iteration paths exist in ADO, the embedding model is available, and **every field the type's spec writes actually exists on that work item type in your project**. The last one matters because ADO process templates are customisable: a spec that is right for one project can be wrong for another, and `--check` turns that into a startup error instead of an HTTP 400 halfway through a create.

## Usage

```bash
# Draft and create, asking for anything missing
uv run workitem-report ./issues/splash-screen/

# A Bug instead of the configured default type
uv run workitem-report --type bug ./issues/splash-screen/

# See what would be created, write nothing
uv run workitem-report --type feature --dry-run ./requests/notes-carry-forward/

# One item per subfolder
uv run workitem-report --batch --type bug ./issues/

# Look for existing work items, across every configured type. Read-only.
uv run workitem-report --search "splash screen missing on startup"

# Keep the evidence folder's name as-is (default: rename it to "<ID> - <name>")
uv run workitem-report --no-rename ./issues/splash-screen/
```

`--json` emits machine-readable output on stdout for scripting; all logs and prompts go to stderr.

## Adding a work item type

Adding a type is a **data change**, not a code change. Create `src/workitem_agent/witypes/<slug>/spec.toml` naming its ADO type, its fields and their rules, plus the prompt partials it does not inherit from `witypes/common/`. The CLI's `--type` choices, the extractor's tool schema, the validator's rules, the linter's field set and the ADO patch document all follow from the spec. The spec's `label` becomes a short form for `--type`, which matches case-insensitively — so `--type PBI` is `--type product_backlog_item`.

Three invariants keep it that way, each enforced by a test in [tests/unit/test_architecture_invariants.py](tests/unit/test_architecture_invariants.py):

1. `src/workitem_agent/engine/` must never name a work item type.
2. `src/workitem_agent/witypes/` contains no behaviour — only `*.toml`, `*.md` and the two loader modules.
3. Adding a type touches `witypes/<slug>/` and fixtures only. If you are editing `engine/` or `ado/workitems.py` to add a type, the seam is wrong.

See DESIGN §6 for the spec model, the rule vocabulary and a worked example.

## Compatibility with the PBI-only tool

The old names still work and are not scheduled for removal:

| Old | New |
|---|---|
| `pbi-report` | `workitem-report` |
| `pbi-agent-mcp` | `workitem-agent-mcp` |
| MCP `pbi_draft` / `pbi_submit` / `pbi_search` | `workitem_draft` / `workitem_submit` / `workitem_search` |
| `pbi_id` in responses | `work_item_id` + `work_item_type` (`pbi_id` still present) |
| `pbi-agent.toml`, `~/.config/pbi-agent/config.toml` | `workitem-agent.toml`, `~/.config/workitem-agent/config.toml` |
| `PBI_AGENT_LOG_LEVEL`, `PBI_AGENT_TELEMETRY_PATH` | `WORKITEM_AGENT_*` |
