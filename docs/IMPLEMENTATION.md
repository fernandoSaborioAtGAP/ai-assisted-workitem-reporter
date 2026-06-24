# PBI Agent — Implementation Plan

**Status**: Draft for implementation
**Target consumer**: Claude Code
**Companion document**: `DESIGN.md` (in the same directory)

This document specifies *how* the PBI Agent is built. Concerns like business logic, conversation protocol, and ADO API contracts live in `DESIGN.md` and are not duplicated here. When this document says "from §X of DESIGN", it means the section to consult for *what* to build; this document covers *how the code is organised, tested, and shipped*.

---

## Current Status

| Phase | Status | Notes |
|---|---|---|
| Phase 0 — Skeleton | ✅ Complete | All DoD checks pass |
| Phase 1 — ADO read-only | ✅ Complete | All DoD checks pass |
| Phase 2 — Minimal create | ✅ Complete | All DoD checks pass |
| Phase 3 — Output linter + validation | ✅ Complete | All DoD checks pass |
| Phase 4 — Freeform dir + attachments | ✅ Complete | All DoD checks pass |
| Phase 5 — Duplicate detection | ✅ Complete | All DoD checks pass |
| Phase 6 — Novelty judge + append | ✅ Complete | Core flow done; cloud embeddings (voyage, openai) are stubs — see §14 |
| Phase 7 — MCP server | ✅ Complete | All DoD checks pass |
| Phase 8 — Polish | ✅ Complete | All DoD checks pass |
| Phase 9 — Search flag | ✅ Complete | All DoD checks pass |

---

## 1. How to use this document

The build is sliced into ten phases, 0–9 (§6). Each phase produces a runnable agent that does *something* end-to-end, so progress is verifiable at every step rather than after weeks of plumbing.

For each phase, work in this order:

1. Read the relevant DESIGN.md sections referenced in the phase.
2. Implement the code in the modules listed.
3. Add tests at the tier specified (§7).
4. Verify the "definition of done" checklist passes.
5. Update the decision log (§13) if any non-obvious choices were made.

---

## 2. Project layout

Standard `src/` layout. Single Python package. Two entry points both delegating to a shared core.

```
pbi-agent/
├── pyproject.toml
├── uv.lock
├── README.md
├── pbi-agent.toml.example
├── .env.example
├── docs/
│   ├── DESIGN.md
│   ├── IMPLEMENTATION.md
│   ├── BACKLOG.md                  # future enhancement ideas and deferred work
│   └── adr/                        # future architectural decision records
├── src/
│   └── pbi_agent/
│       ├── __init__.py
│       ├── config.py               # TOML loader, precedence chain (DESIGN §4)
│       ├── models.py               # pydantic schemas: Draft, Relation, FieldError, LinterFinding, etc.
│       ├── relations.py            # work-item link-type aliases → ADO reference names (DESIGN §4.2)
│       ├── errors.py               # exception hierarchy (§9)
│       ├── core.py                 # public functions: draft(), submit(), search()
│       ├── input_parser.py         # freeform dir → text + attachments (DESIGN §5.3)
│       ├── extractor.py            # LLM-based field extraction
│       ├── linter.py               # deterministic deny-list (DESIGN §7.1)
│       ├── validator.py            # field rules (DESIGN §7.2–7.4)
│       ├── dup_detector.py         # lexical + semantic stages (DESIGN §9.1)
│       ├── novelty_judge.py        # LLM call deciding new-info (DESIGN §9.3)
│       ├── telemetry.py            # per-invocation JSONL recorder (DESIGN §11.2)
│       ├── prompts/                # versioned LLM prompts (DESIGN §3.4)
│       │   ├── __init__.py         # loader: load_prompt(name) -> str
│       │   ├── extract.md
│       │   ├── extract_retry.md    # variant injected with linter/validator feedback
│       │   ├── description_quality.md
│       │   └── novelty_judge.md
│       ├── embeddings/
│       │   ├── base.py             # EmbeddingProvider Protocol
│       │   ├── local.py            # sentence-transformers
│       │   ├── voyage.py
│       │   └── openai.py
│       ├── ado/
│       │   ├── client.py           # auth, requests, retry
│       │   ├── wiql.py             # query builder
│       │   ├── attachments.py
│       │   └── workitems.py        # create, patch, fetch
│       ├── mcp_server.py           # MCP entry point (stdio + HTTP)
│       └── cli.py                  # CLI entry point (argparse)
├── tests/
│   ├── unit/
│   ├── integration/                # mocked ADO via respx
│   └── fixtures/
└── .github/workflows/              # CI (optional, see §11)
```

The module boundaries follow the layered architecture from DESIGN §3.1. `core.py` is the only thing `mcp_server.py` and `cli.py` know about. Everything else is implementation detail behind `core.py`.

---

## 3. Language & runtime

- **Language**: Python
- **Minimum version**: 3.12
- **Tested versions**: 3.12, 3.13
- **Stdlib choice**: `tomllib` for TOML parsing (3.11+); no third-party TOML library

Python 3.12+ is required for stable `tomllib`, better type system features, and the dependency ecosystem we're using.

---

## 4. Dependency management

`uv` is the package manager. `pyproject.toml` is the source of truth; `uv.lock` is committed for reproducibility.

### 4.1 pyproject.toml

```toml
[project]
name = "pbi-agent"
version = "0.1.0"
requires-python = ">=3.12"
dependencies = [
    "mcp>=1.0",
    "httpx>=0.27",
    "pydantic>=2.7",
    "anthropic>=0.40",
    "sentence-transformers>=3.0",
    "numpy>=2.0",
]

[project.optional-dependencies]
voyage = ["voyageai>=0.3"]
openai = ["openai>=1.50"]

[dependency-groups]
dev = [
    "pytest>=8.0",
    "pytest-asyncio>=0.24",
    "pytest-cov>=5.0",
    "respx>=0.21",
    "ruff>=0.7",
    "mypy>=1.13",
    "pre-commit>=3.8",
    "python-dotenv>=1.0",
]

[project.scripts]
pbi-report = "pbi_agent.cli:main"
pbi-agent-mcp = "pbi_agent.mcp_server:main"

[tool.ruff]
line-length = 100
target-version = "py312"

[tool.ruff.lint]
select = ["E", "F", "I", "N", "UP", "B", "C4", "SIM", "RUF"]

[tool.mypy]
python_version = "3.12"
strict = true
```

### 4.2 Install workflow

Onboarding is three commands:

```bash
git clone <repo>
cd pbi-agent
uv sync
```

For development with cloud embedding providers:

```bash
uv sync --extra voyage     # adds voyageai
uv sync --all-extras       # adds everything
```

### 4.3 Adding dependencies

Always via `uv add`, never by hand-editing `pyproject.toml`:

```bash
uv add httpx                      # runtime dependency
uv add --group dev pytest         # dev dependency
uv add --optional voyage voyageai # optional extra
```

---

## 5. Development environment

### 5.1 Editor & tooling

- `.editorconfig` at repo root with consistent indentation, line endings, trailing whitespace rules.
- Ruff config lives in `pyproject.toml`. No IDE-specific files committed.

### 5.2 Pre-commit hooks

Installed once via `pre-commit install` after `uv sync`. Runs on staged files:

- `ruff format` (auto-fix)
- `ruff check --fix` (auto-fix)
- `mypy src/`

If any hook fails, the commit is blocked.

### 5.3 Secrets management

`.env.example` is checked in with placeholder values:

```
ADO_PAT=
ANTHROPIC_API_KEY=
VOYAGE_API_KEY=
OPENAI_API_KEY=
MCP_AUTH_TOKEN=
PBI_AGENT_LOG_LEVEL=INFO
PBI_AGENT_TELEMETRY_PATH=
```

Developers copy this to `.env` (gitignored) and fill in real values. The `.env` file is loaded automatically in dev via `python-dotenv` *only when the file exists*. Production code paths never auto-load `.env`.

### 5.4 First-run check

`pbi-report --check` validates:

- Config file exists and parses
- `ADO_PAT` is set and authenticates against the configured project
- `ANTHROPIC_API_KEY` is set (or whatever env var `[llm].api_key_env_var` names)
- Configured `area_path` and `iteration_path` resolve in ADO
- Embedding model is available (downloads on first run if local)
- Telemetry path (if enabled) is writable; the check appends a single `stage: "check"` record and confirms the file grew

A new contributor's onboarding is complete when this command exits zero.

---

## 6. Build phases

Eight vertical slices. Each produces a runnable agent.

### Phase 0 — Skeleton

**Modules touched**: `pyproject.toml`, `config.py`, `models.py`, `cli.py`

**Deliverable**: project structure in place, hello-world CLI, config loader functional.

**Definition of done**:
- `uv sync` completes cleanly
- `uv run pbi-report --version` prints version
- `uv run pbi-report --check` reports config-not-found gracefully (no traceback)
- Pre-commit hooks installed and passing

### Phase 1 — ADO read-only

**Modules touched**: `ado/client.py`, `ado/wiql.py`, `ado/workitems.py`, `errors.py`, `telemetry.py`

**Deliverable**: authenticated ADO client capable of running WIQL queries, fetching work items, and validating area/iteration paths. Telemetry recorder writes a JSONL record for every ADO call.

**Reference**: DESIGN §10.1–10.4, §11.2

**Definition of done**:
- `uv run pbi-report --check` confirms ADO connectivity and that the area/iteration paths exist (relation targets are not pre-validated — ADO rejects invalid links at create time)
- 401/403/404 surface as typed exceptions, not raw HTTP errors
- Every ADO call appears as a `stage: "check"` or similar record in the per-invocation telemetry JSONL (see §8.5)
- Integration tests pass against mocked ADO (`respx`)

### Phase 2 — Minimal create

**Modules touched**: `input_parser.py` (single-file path only), `extractor.py`, `prompts/extract.md`, `prompts/__init__.py` (loader), `validator.py` (existence-only), `core.py` (`submit` skeleton), `ado/workitems.py` (create)

**Deliverable**: a single-file markdown input becomes a real PBI in ADO when all fields are extractable.

**Reference**: DESIGN §3.4 (prompt management), §5.3 (single-file case), §10.5

**Definition of done**:
- `uv run pbi-report ./tests/fixtures/sample.md` creates a real PBI in a test project (the test project is the one configured in `pbi-agent.toml` — pointing at a non-production ADO project is the developer's responsibility, not a code switch)
- The created PBI has correct title (with prepend applied), description, area, iteration, parent link
- No validation or duplicate detection yet — failing extraction errors loudly
- Extractor prompt lives in `prompts/extract.md`, not as an inline string in `extractor.py`; loader (`load_prompt("extract")`) returns the file contents
- Extractor reads the model from `[llm].extractor_model` in config (DESIGN default: `claude-opus-4-7`)
- Telemetry records a `stage: "extract"` entry with `llm_model`, `tokens_in`, `tokens_out`, `usd_cost`

### Phase 3 — Output linter + strict validation loop

**Modules touched**: `linter.py` (new — deterministic deny-list), `validator.py` (full field rules), `extractor.py` (description quality check, re-extraction with feedback), `prompts/extract_retry.md`, `prompts/description_quality.md`, `cli.py` (interactive prompt loop), `core.py` (`draft` returning DraftResponse)

**Deliverable**: extractor output passes through the linter before the validator runs; missing or low-quality fields trigger user prompts; LLM judges description quality.

**Reference**: DESIGN §7.1 (linter), §7.2–7.4 (validator), §8.2

**Definition of done**:
- Linter rejects extractor output containing literal placeholders (`[Prepend]`), model apologies, bare `TODO`/`FIXME`, empty required fields, prompt-leakage markers, duplicated criteria, or replacement glyphs
- On linter or validator rejection, extractor re-runs with findings injected via `prompts/extract_retry.md`; capped at `[retry].extraction_max_attempts = 2` total attempts (1 initial + 1 retry), shared across linter and validator. On exhaustion, findings surface to the user and the agent stops without contacting ADO
- CLI loops on missing fields until ready, then submits
- Warnings surface but don't block
- LLM description-quality check is a single call returning the structured judgment from DESIGN §7.3, using `claude-sonnet-4-6` (from `[llm].description_quality_model`)
- `--non-interactive` exits non-zero with the structured error JSON
- Strict mode is always on — there is no `--non-strict` flag and no config toggle to disable validation
- Telemetry records `stage: "lint"`, `stage: "validate"`, and `stage: "description_quality"` entries, each with `outcome` and `attempt`

### Phase 4 — Freeform dir + attachments

**Modules touched**: `input_parser.py` (full directory walking), `ado/attachments.py`, `extractor.py` (multi-file context)

**Deliverable**: a directory of mixed files becomes a PBI with embedded images and code blocks.

**Reference**: DESIGN §5.3 (full table), §10.7

**Definition of done**:
- `uv run pbi-report ./tests/fixtures/sample-dir/` handles `.md` + `.png` + `.log` + `.cs` correctly
- Image attachments upload and are referenced in description HTML
- Code files appear as fenced code blocks with language hints
- Attachment upload retries once on failure, then degrades gracefully (DESIGN §12)

### Phase 5 — Duplicate detection

**Modules touched**: `embeddings/base.py`, `embeddings/local.py`, `dup_detector.py`, `core.py` (`submit` calls dup_detector before create)

**Deliverable**: three-tier match behavior with local embeddings.

**Reference**: DESIGN §9.1, §9.2

**Definition of done**:
- WIQL pre-filter returns top N candidates by lexical match
- Local sentence-transformers model embeds candidates + new draft
- Cosine similarity computed; results bucketed by 0.65 / 0.85 thresholds
- Weak matches reported in `SubmitResponse.weak_matches` alongside the created PBI
- Strong matches go through to Phase 6 (placeholder: log and create new for now)

### Phase 6 — Novelty judge + append flow

**Modules touched**: `novelty_judge.py`, `prompts/novelty_judge.md`, `ado/workitems.py` (PATCH for System.History), `core.py` (full submit flow)

**Deliverable**: strong matches result in either appending to Discussion or no-op, per the novelty judge.

**Reference**: DESIGN §9.3, §10.6

**Definition of done**:
- Re-submitting an existing issue with new info results in `duplicate_appended`
- Re-submitting with no new info results in `duplicate_no_new_info`
- Novelty judge prompt lives in `prompts/novelty_judge.md`
- Novelty judge uses `claude-sonnet-4-6` (from `[llm].novelty_judge_model`) — small structured judgment, no need for Opus
- Novelty judge failure (LLM error) defaults to *create new* and logs the failure (DESIGN §12)
- Cloud embedding providers (voyage, openai) implemented and selectable via config
- Telemetry records `stage: "novelty_judge"`, `stage: "append"`, and `stage: "create"` with full token/cost accounting

### Phase 7 — MCP server

**Modules touched**: `mcp_server.py`, `core.py` (no new logic, just exposure)

**Deliverable**: same functionality exposed as MCP tools over stdio and HTTP.

**Reference**: DESIGN §8.1, this doc §12

**Definition of done**:
- `pbi-agent-mcp --transport stdio` launchable from Claude Desktop
- `pbi-agent-mcp --transport http --port 3000` runs a long-lived server with bearer-token auth
- All three tools (`pbi_draft`, `pbi_submit`, `pbi_search`) callable end-to-end
- DraftResponse / SubmitResponse / SearchResponse shapes match DESIGN §8 exactly

### Phase 8 — Polish

**Modules touched**: `cli.py` (flags), `core.py` (batch mode), all error paths

**Deliverable**: production-ready CLI with all flags from DESIGN §5.2, complete error handling matrix from DESIGN §10.8.

**Definition of done**:
- `--batch`, `--dry-run`, `--non-interactive`, `--json` all work
- Batch mode reports per-item results (DESIGN §11.1)
- 429 backoff respects `Retry-After`
- 5xx retries twice with exponential backoff
- Coverage targets met (see §7)
- Smoke tests pass against real ADO

### Phase 9 — Search flag

**Modules touched**: `cli.py` only

**Deliverable**: `--search` mode switch exposing the existing `core.search()` function via the CLI. No new core logic — this is a thin shim over the WIQL + semantic pipeline already used by the MCP `pbi_search` tool (DESIGN §5.2).

**Definition of done**:
- `pbi-report --search ./notes.md` returns ranked candidates from ADO
- `pbi-report --search ./issue-dir/` reads directory content and searches
- `pbi-report --search "inline query"` treats the string as the query directly
- `pbi-report --search ./notes.md --json` emits `{"status": "search_results", "query": "...", "candidates": [...]}`
- No matches → exits 0 with a clear "no matches" message
- `--search --dry-run` rejected with non-zero exit and descriptive error
- 7 new unit tests in `tests/unit/test_cli_flags.py` pass

---

## 7. Testing strategy

Three tiers, each with its own gate.

| Tier | Scope | Tooling | Gate |
|---|---|---|---|
| **Unit** | Pure functions: config loader, validator, input parser, WIQL builder, embedding cosine math | `pytest`, no network | Every commit |
| **Integration** | Full flows with ADO and LLM mocked: `pbi_draft` → `pbi_submit` end-to-end | `pytest` + `respx` for httpx mocks, mocked Anthropic client | Every commit |
| **Smoke (end-to-end)** | Hits a real ADO test project | Gated behind `RUN_SMOKE_TESTS=1` env var | Manual / nightly only |

### 7.1 Coverage targets

| Module | Target |
|---|---|
| `core.py`, `validator.py`, `dup_detector.py`, `ado/` | 80% |
| `cli.py`, `mcp_server.py` (entry points, mostly glue) | 60% |
| `embeddings/local.py` (third-party-heavy) | 50% |

### 7.2 Fixtures

Live in `tests/fixtures/`:

- `sample_inputs/` — directories representing the freeform input shapes (single `.md`, mixed types, batch)
- `ado_responses/` — JSON snapshots of WIQL results, work item bodies, attachment upload responses
- `llm_responses/` — recorded extractor and novelty-judge outputs for deterministic replay

### 7.3 Smoke test project

A dedicated ADO project (separate from production) is used for smoke tests. Created PBIs are tagged `smoke-test` and a cleanup script deletes them after each run.

---

## 8. Logging & observability

Stdlib `logging`. No extra dependency.

### 8.1 Output channel

**All logs go to stderr.** This is non-negotiable because:

- CLI `--json` mode reserves stdout for the JSON output
- MCP stdio mode reserves stdout for the JSON-RPC protocol

Stderr is the only safe channel that works in both modes.

### 8.2 Level control

`PBI_AGENT_LOG_LEVEL` env var (default `WARNING`). Recognised values: `DEBUG`, `INFO`, `WARNING`, `ERROR`. When `--debug` is passed, the effective level is `DEBUG` (or whatever `PBI_AGENT_LOG_LEVEL` is set to, if that is more restrictive).

### 8.3 What to log

| Category | Log? |
|---|---|
| ADO request method + path + status | ✓ |
| Work item IDs touched | ✓ |
| Embedding count, model name, duration | ✓ |
| LLM call latencies | ✓ |
| Retry attempts with reason | ✓ |
| Configuration file path loaded | ✓ |
| PAT or any auth tokens | ✗ never |
| Full extracted descriptions | ✗ never (may contain sensitive product info) |
| Full extracted drafts | ✗ never (same reason) |

### 8.4 Format

`%(asctime)s %(levelname)s %(name)s: %(message)s`. Plain text. If structured logs are needed later, swap to `structlog`. Not in v1.

### 8.5 Per-invocation telemetry

Distinct from human-readable logging (§8.1–8.4), the agent writes a structured per-invocation telemetry trace to a JSONL file. Logs are for humans tailing a console; telemetry is for `jq`, dashboards, and answering "how much did this cost / why was it slow" after the fact.

**Module**: `pbi_agent/telemetry.py`. Single class `TelemetryRecorder` instantiated once per invocation. Records via `recorder.record(stage, ...)` which appends one JSON object per line to the configured file. Atomic-append safe via stdlib `open(path, "a")` with the file flushed after each write.

**File location**: `~/.local/state/pbi-agent/telemetry/<YYYY-MM>.jsonl` by default (one file per month, simple rotation). Overridable via `PBI_AGENT_TELEMETRY_PATH` env var or `[telemetry].path` in config. Priority: env var > config path > default. An empty value at any level falls through to the next — it does not disable recording. Telemetry is disabled only by setting `[telemetry].enabled = false` in config.

**Record schema** (one JSON object per line, matching DESIGN §11.2):

```json
{
  "invocation_id": "0193f4a2-3c8e-7b21-9a55-0c5d4f8e3b21",
  "stage": "extract",
  "ts_start": "2026-05-27T14:23:01.123Z",
  "ts_end":   "2026-05-27T14:23:03.481Z",
  "duration_ms": 2358,
  "outcome": "ok",
  "attempt": 1,
  "llm_model": "claude-opus-4-7",
  "tokens_in": 1842,
  "tokens_out": 391,
  "usd_cost": 0.0432,
  "embedding_count": null,
  "embedding_model": null,
  "ado_status": null,
  "error_class": null
}
```

Fields not applicable to a stage are explicitly `null` rather than omitted, so downstream tooling can rely on the schema.

**Privacy invariant**: telemetry never contains extracted text, draft contents, attachment names, PBI titles, descriptions, work-item field values, or any string that could carry product or customer information. The recorder API enforces this by *not accepting* such fields — there is no `record(text=...)` overload. A leaked telemetry file must not be a confidentiality incident.

**Cost computation**: a small per-model cost table lives in `telemetry.py` (input price / output price per million tokens). The table must be seeded on day one with `claude-opus-4-7` and `claude-sonnet-4-6` (the two models the agent uses by default per DESIGN §4.2's `[llm]` block). Look up current pricing at the Anthropic pricing page at implementation time; the table is reviewed on each pricing change. If a model isn't in the table, `usd_cost` is recorded as `null` and a warning is logged once per invocation.

**Coverage**: every stage listed in DESIGN §11.2 emits exactly one record per attempt, plus two additional stages not in the DESIGN list: `"check"` (emitted by `--check` for each connectivity validation step) and `"no_action"` (emitted when a strong duplicate has no new information to append). Retries produce additional records with incrementing `attempt`. A `failed` outcome still emits a record (this is precisely when telemetry is most useful).

---

## 9. Error handling

### 9.1 Exception hierarchy

Defined in `pbi_agent/errors.py`:

```python
class PbiAgentError(Exception): ...

class ConfigError(PbiAgentError): ...

class ValidationError(PbiAgentError):
    def __init__(self, errors: list[FieldError]):
        self.errors = errors

class AdoApiError(PbiAgentError):
    def __init__(self, status: int, response_body: str | None = None):
        self.status = status
        self.response_body = response_body

class AdoAuthError(AdoApiError): ...        # 401, 403
class AdoNotFoundError(AdoApiError): ...    # 404
class AdoRateLimitError(AdoApiError): ...   # 429
class AdoServerError(AdoApiError): ...      # 5xx

class EmbeddingError(PbiAgentError): ...
class LLMError(PbiAgentError): ...
```

### 9.2 Retry policy

Centralised in `ado/client.py`. Implements the matrix from DESIGN §10.8:

- **429**: respect `Retry-After` header; exponential backoff if header absent; max 3 attempts
- **5xx**: exponential backoff (1s, 2s, 4s); max 2 retries; then raise `AdoServerError`
- **All other errors**: no retry; raise immediately

### 9.3 Surface behaviour

**CLI**: catch `PbiAgentError` at the top of `cli.main()`, print a coloured error block to stderr, exit non-zero. Tracebacks shown only with `--debug`.

**MCP**: catch and convert to a structured error response payload. Never crash the server. Never propagate a Python traceback to the client.

---

## 10. Distribution

Source-only for v1. No PyPI publish, no internal package registry.

### 10.1 Install

```bash
git clone <repo>
cd pbi-agent
uv sync
```

Then `uv run pbi-report` or `uv run pbi-agent-mcp`. Alternatively `uv pip install -e .` inside an activated venv.

### 10.2 Versioning

Semantic versioning. Version bumps in `pyproject.toml` only at release boundaries, not during phase work.

### 10.3 Future

PyPI publish is deferred until the agent is stable and there's demand for installation outside the source repo.

---

## 11. CI workflow (optional)

CI is optional for v1. If the project stays solo and local, skip this section and rely on pre-commit hooks + manual `uv run pytest` before commits.

When CI is wanted (multi-contributor, shared repo, gated merges), the workflow is:

### 11.1 GitHub Actions

Single workflow at `.github/workflows/ci.yml`. Runs on PR and on pushes to `main`.

```yaml
name: CI
on:
  pull_request:
  push:
    branches: [main]

jobs:
  check:
    runs-on: ubuntu-latest
    strategy:
      matrix:
        python: ["3.12", "3.13"]
    steps:
      - uses: actions/checkout@v4
      - uses: astral-sh/setup-uv@v3
      - run: uv sync --all-extras
      - run: uv run ruff check .
      - run: uv run ruff format --check .
      - run: uv run mypy src/
      - run: uv run pytest --cov=pbi_agent --cov-report=term-missing
```

Cache the uv venv keyed on `uv.lock` for faster builds.

### 11.2 Smoke tests

Smoke tests run on a nightly schedule, not on PRs (because they hit a real ADO project and would slow down PR feedback). Triggered by a separate workflow with a cron schedule.

### 11.3 Azure Pipelines alternative

If the repo lives in ADO rather than GitHub, the same four checks translate trivially to an `azure-pipelines.yml`. The YAML is different; the checks are the same.

---

## 12. MCP deployment topology

Two transport modes, selected by flag. Same tool implementations.

### 12.1 stdio mode (default)

```bash
pbi-agent-mcp --transport stdio
```

Subprocess managed by the MCP client (Claude Desktop, Claude Code). Reads JSON-RPC on stdin, writes on stdout, logs to stderr. Single user, single session. This is the local-use mode.

### 12.2 HTTP mode

```bash
pbi-agent-mcp --transport http --port 3000 --auth-token-env-var MCP_AUTH_TOKEN
```

Long-running server on the given port. Bearer-token auth via the env var named in `--auth-token-env-var`. No CORS in v1 (assumed single-user / trusted-network). Use this when calling the agent from Claude.ai or from a remote machine.

### 12.3 Shared core

Both modes back onto the same `core.py` functions. The transport adapter is the only difference — `mcp_server.py` selects between `mcp.server.stdio` and `mcp.server.http` based on the flag, but the tool implementations are identical.

---

## 13. Decision log

| Decision | Rationale |
|---|---|
| Python 3.12+ minimum | Stable `tomllib` in stdlib; modern type system; current LTS-equivalent |
| `uv` over poetry / pip-tools | Significantly faster; modern lockfile format; gaining ecosystem momentum |
| `src/` layout | Forces installed-package testing; catches "works on my machine because relative import" bugs |
| Single package, no monorepo | Two entry points share one core; splitting would add packaging overhead with no benefit |
| Stdlib `logging` over structlog | One less dependency; sufficient for v1; swap path is documented |
| All logs to stderr | Both CLI `--json` and MCP stdio reserve stdout; stderr is the only safe channel for both |
| Custom exception hierarchy | CLI and MCP need to translate errors differently; typed exceptions make that mechanical |
| Source-only distribution for v1 | No demand for installable package outside source repo yet; defer until needed |
| CI marked optional | Solo project doesn't need it; the workflow is documented for when it does |
| Both stdio and HTTP MCP transports | stdio for local Claude Desktop/Code; HTTP for remote access from Claude.ai; same code |
| Smoke tests gated behind env var | Real ADO calls are slow and have side effects; never run by default |
| Coverage targets vary by module | Pure logic gets 80%; glue code gets 60%; embedded third-party libs get 50%. Strict uniform targets create incentive to test the wrong things |
| Eight vertical phases | Each produces a runnable agent; alternative (horizontal layers) would mean weeks before first useful run |
| Prompts as `.md` files under `src/pbi_agent/prompts/` | Matches DESIGN §3.4; reviewable in PRs; loader is a one-function module; no template engine needed in v1 (plain string read) |
| Telemetry JSONL via stdlib only (`json` + `open`) | Same logic as keeping `logging` stdlib — one less dependency. JSONL is grep-/jq-friendly. Append-mode writes are atomic for short records on POSIX and Windows |
| Monthly-rolled telemetry file rather than per-invocation | Per-invocation files create thousands of tiny files; monthly is cheap to grep and easy to archive |
| Cost table maintained in `telemetry.py` | One place to update on Anthropic pricing changes; missing models degrade gracefully to `usd_cost: null` rather than failing the run |
| Linter in `linter.py` separate from `validator.py` | Different concerns (deterministic deny-list vs. field-rule validation including LLM judgment); different failure handling (linter triggers re-extraction, validator triggers user prompt); separating keeps both modules small |
| `[llm]` block in TOML rather than hard-coded model names | Models change faster than the rest of the design; per-stage config lets the heavy extractor stay on Opus while small judgments run on Sonnet, and the whole table moves together when Anthropic ships a new generation |
| Retry budget exposed as `[retry].extraction_max_attempts` | Default of 2 matches the design decision but having it in config means a deployment can dial it up briefly while tuning a new prompt without a code change |
| Phase 2 points at a user-provided test ADO project (not a mock) | The user has a real test project available; using it earns confidence in the ADO integration before Phase 3's validator complexity lands on top. Mocks still cover regression in integration tests |

---

## 14. Out of scope

The following are intentionally not covered in v1 and would require a follow-up plan:

- Persistent embedding cache (designed-in extension point in DESIGN §9.4, but no implementation work)
- Multi-tenant / multi-project support
- Web UI
- PyPI distribution
- OpenTelemetry / structured logging
- Auto-classification of PBI sub-types beyond what the LLM extractor produces
- Bidirectional sync (reading updates back from ADO into local state)
- Full cloud embedding provider implementations — `embeddings/voyage.py` and `embeddings/openai.py` exist as stubs (classes present, `embed()` raises `NotImplementedError`). Selecting `provider = "voyage"` or `provider = "openai"` in config will fail at runtime until these are implemented.
