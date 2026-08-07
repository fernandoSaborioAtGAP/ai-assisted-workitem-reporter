# Work Item Agent

AI-assisted reporter for Azure DevOps Product Backlog Items. Takes a freeform description (chat, markdown file, or directory of files), drafts a well-formed PBI, checks for semantic duplicates, and submits it to Azure DevOps. If a duplicate is found and the new report adds information, it appends to the existing PBI's Discussion section instead of creating a new one.

## Documentation

- [docs/DESIGN.md](docs/DESIGN.md) — what the agent does, the schema, the conversation protocol, the ADO integration
- [docs/IMPLEMENTATION.md](docs/IMPLEMENTATION.md) — how the project is structured, the build phases, testing strategy

## Quick start

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```bash
git clone <repo>
cd 'AI Assisted Work Item Reporter'
uv sync
cp .env.example .env       # fill in ADO_PAT and ANTHROPIC_API_KEY
```

Edit `workitem-agent.toml` to match your Azure DevOps project (org URL, project name, default area and iteration paths).

Verify setup:

```bash
uv run workitem-report --check
```

This confirms the config parses, the PAT authenticates, the configured area and iteration paths exist in ADO, and the embedding model is available.

### Configuring the Azure DevOps PAT

The agent authenticates to Azure DevOps with a Personal Access Token (PAT). To create one:

1. In Azure DevOps, open **User Settings** (top-right avatar) → **Personal Access Tokens** → **New Token**.
2. Select the **Organization** that matches the `org_url` in your `workitem-agent.toml`.
3. Under **Scopes**, choose **Work Items → Read & Write** — that is the only scope required (see `docs/DESIGN.md` §10.1 for the authoritative statement).
4. Set an **Expiration** per your local policy. When the token expires, regenerate it and update the env var.
5. **Create**, copy the token, and set it as the `ADO_PAT` environment variable (or the matching value in `.env`).
6. Run `uv run workitem-report --check` to confirm it authenticates.

The PAT is never stored in config — only in the environment variable named by `[azure_devops].pat_env_var` (default `ADO_PAT`).

## Usage

**CLI**:

```bash
uv run workitem-report ./issue.md                # one markdown file → one PBI
uv run workitem-report ./issue-folder/           # one folder → one PBI
uv run workitem-report --batch ./issues/         # folder of folders → many PBIs
uv run workitem-report --dry-run ./issue.md      # preview without submitting
uv run workitem-report --relations "parent:760879,affects:772322" ./issue.md  # override links for this run
```

`--relations` takes comma-separated `<relation>:<id>` pairs (a bare `<id>` defaults to `related`) and replaces the configured `[defaults].relations` for that invocation; pass `--relations ""` to create the PBI with no links.

**MCP server** (for Claude Desktop, Claude Code, or Claude.ai):

```bash
uv run workitem-agent-mcp --transport stdio                  # local, default
uv run workitem-agent-mcp --transport http --port 3000       # remote
```

## Configuration

`workitem-agent.toml` controls the Azure DevOps target, default field values, title conventions, duplicate detection thresholds, and embedding provider. See `workitem-agent.toml.example` for a fully commented template, and `docs/DESIGN.md` §4 for the lookup order and override precedence.

## Status

All build phases (0–9) are complete. The tool is production-ready. See `docs/IMPLEMENTATION.md` §6 for the full phase breakdown and `docs/BACKLOG.md` for planned future enhancements.
