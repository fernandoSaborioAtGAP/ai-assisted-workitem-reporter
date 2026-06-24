# PBI Agent

AI-assisted reporter for Azure DevOps Product Backlog Items. Takes a freeform description (chat, markdown file, or directory of files), drafts a well-formed PBI, checks for semantic duplicates, and submits it to Azure DevOps. If a duplicate is found and the new report adds information, it appends to the existing PBI's Discussion section instead of creating a new one.

## Documentation

- [docs/DESIGN.md](docs/DESIGN.md) — what the agent does, the schema, the conversation protocol, the ADO integration
- [docs/IMPLEMENTATION.md](docs/IMPLEMENTATION.md) — how the project is structured, the build phases, testing strategy

## Quick start

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```bash
git clone <repo>
cd pbi-agent
uv sync
cp .env.example .env       # fill in ADO_PAT and ANTHROPIC_API_KEY
```

Edit `pbi-agent.toml` to match your Azure DevOps project (org URL, project name, default area and iteration paths).

Verify setup:

```bash
uv run pbi-report --check
```

This confirms the config parses, the PAT authenticates, the configured area and iteration paths exist in ADO, and the embedding model is available.

## Usage

**CLI**:

```bash
uv run pbi-report ./issue.md                # one markdown file → one PBI
uv run pbi-report ./issue-folder/           # one folder → one PBI
uv run pbi-report --batch ./issues/         # folder of folders → many PBIs
uv run pbi-report --dry-run ./issue.md      # preview without submitting
```

**MCP server** (for Claude Desktop, Claude Code, or Claude.ai):

```bash
uv run pbi-agent-mcp --transport stdio                  # local, default
uv run pbi-agent-mcp --transport http --port 3000       # remote
```

## Configuration

`pbi-agent.toml` controls the Azure DevOps target, default field values, title conventions, duplicate detection thresholds, and embedding provider. See `pbi-agent.toml.example` for a fully commented template, and `docs/DESIGN.md` §4 for the lookup order and override precedence.

## Status

All build phases (0–9) are complete. The tool is production-ready. See `docs/IMPLEMENTATION.md` §6 for the full phase breakdown and `docs/BACKLOG.md` for planned future enhancements.
