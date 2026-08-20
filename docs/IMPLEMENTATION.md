# Work Item Agent — Implementation Plan

**Target consumer**: Claude Code
**Companion document**: `DESIGN.md` (in the same directory)
**Inherited baseline**: forked from `ai-assisted-pbi-reporter` at `48f28050`, which
shipped a PBI-only reporter through its own phases 0-9. That build log is not
reproduced here; consult that repo's history if you need it. The v1 design
document is archived at `docs/archive/DESIGN-pbi-v1.md`.

This document specifies *how* the Work Item Agent is built. Business logic, conversation protocol, and ADO API contracts live in `DESIGN.md` and are not duplicated here. When this document says "from §X of DESIGN", it means the section to consult for *what* to build; this document covers *how the code is organised, tested, and shipped*.

---

## Current Status

| Phase | Status | Notes |
|---|---|---|
| Phase 0 — Fork, rename, restructure, clean up | ✅ Done | Behaviour-preserving |
| Phase 1 — Type-spec layer | ✅ Done | Loadable but unwired |
| Phase 2 — Config resolution + `--type` | ✅ Done | |
| Phase 3A — Spec-drive the draft side | ✅ Done | Composed PBI prompt is byte-identical to the frozen `extract.md` |
| Phase 3B — Spec-drive validate/lint/create/WIQL | ✅ Done | **Parity gate** — goldens captured from `48f28050` in `tests/fixtures/golden/` |
| Phase 4 — Bug | ✅ Done¹ | Zero lines changed in `engine/` or `ado/` — the seam proof |
| Phase 5 — Feature | ✅ Done¹ | First type to override a judged prompt; again zero `engine/` changes |
| Phase 6 — Cross-type duplicate awareness | ✅ Done | Searches across types; appends only within one |
| Phase 7 — Surfaces and docs | ✅ Done | DESIGN §6 rewritten as the type-spec reference |

¹ Verified everywhere except the final live write. `--check --type bug` and
`--check --type feature` both pass against the real project, and `--dry-run`
produces correct drafts end to end, but no Bug or Feature has been created in
Azure DevOps by this build — that step was deliberately left to a human, since
it puts real items in a shared backlog. To close it, point `[defaults].area_path`
at a throwaway area and run:

```bash
uv run workitem-report --type bug     tests/fixtures/bug
uv run workitem-report --type feature tests/fixtures/feature
```

Then confirm in ADO that the Bug shows **Repro Steps**, **System Info**, **Value
Area** and **Severity**, and the Feature shows **Priority**.

### Post-phase work

The phase plan in §6 is closed. Work delivered after it has its own work order,
so this table stops being the only record of what shipped:

| Work order | Status |
|---|---|
| `docs/PORT-attachment-append-fix.md` — attach evidence when appending to a duplicate | ✅ Done |
| `docs/WORK-rename-evidence-dir.md` — tag the evidence directory with the work item ID | ✅ Done |

---

## 1. How to use this document

The build is sliced into the phases in §6. Each phase produces a runnable agent that does *something* end-to-end, so progress is verifiable at every step rather than after weeks of plumbing.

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
workitem-agent/
├── pyproject.toml
├── uv.lock
├── README.md
├── workitem-agent.toml.example
├── .env.example
├── docs/
│   ├── DESIGN.md
│   ├── IMPLEMENTATION.md
│   ├── BACKLOG.md                  # future enhancement ideas and deferred work
│   └── archive/DESIGN-pbi-v1.md    # the superseded PBI-only design
├── src/
│   └── workitem_agent/
│       ├── __init__.py
│       ├── config.py               # TOML loader + resolve_type() (DESIGN §4)
│       ├── models.py               # pydantic schemas: Draft, Relation, FieldError, config models
│       ├── relations.py            # work-item link-type aliases → ADO reference names (DESIGN §4.2)
│       ├── errors.py               # exception hierarchy (§9)
│       ├── core.py                 # public functions: draft(), submit(), search()
│       ├── input_parser.py         # freeform dir → text + attachments (DESIGN §5.3)
│       ├── evidence_dir.py         # post-submit '<ID> - <name>' rename (DESIGN §5.3.1)
│       ├── telemetry.py            # per-invocation JSONL recorder (DESIGN §11.2)
│       ├── engine/                 # type-blind pipeline. MUST NOT name a work item type.
│       │   ├── extractor.py        # builds the Anthropic tool schema from a spec
│       │   ├── linter.py           # universal deny-list, spec-driven field set (DESIGN §7.1)
│       │   ├── validator.py        # rule loop + LLM quality judge (DESIGN §7.2–7.4)
│       │   ├── rules.py            # closed RULE_FNS registry — the rule primitives
│       │   ├── shapers.py          # closed SHAPERS registry — draft value → ADO field value
│       │   ├── dup_detector.py     # lexical + semantic stages (DESIGN §9.1)
│       │   └── novelty_judge.py    # LLM call deciding new-info (DESIGN §9.3)
│       ├── witypes/                # per-type data + prompts. NO behaviour here.
│       │   ├── __init__.py         # registry: available_types(), load_spec(), resolve_prompt()
│       │   ├── spec.py             # WorkItemTypeSpec, FieldSpec, RuleSpec
│       │   ├── common/             # shared field specs + shared prompt partials
│       │   ├── product_backlog_item/
│       │   ├── bug/
│       │   └── feature/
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
│   ├── conftest.py                 # make_draft() / make_config() factories
│   ├── unit/
│   ├── integration/                # mocked ADO via respx
│   └── fixtures/
└── .github/workflows/              # CI (optional, see §11)
```

The module boundaries follow the layered architecture from DESIGN §3.1. `core.py` is the only thing `mcp_server.py` and `cli.py` know about. Everything else is implementation detail behind `core.py`.

Three invariants govern the `engine/` ↔ `witypes/` split and are enforced by tests:

1. **`engine/` must never name a work item type.** No `Bug`, no `Feature`, no `Product Backlog Item`, no `pbi`. Per-type behaviour arrives as a spec argument.
2. **`witypes/` contains no behaviour** — only `*.toml`, `*.md`, and the two loader modules. It must not import `anthropic` or `httpx`; primitives needing an LLM receive a callable via the `RuleContext` the validator passes in.
3. **Adding a work item type touches `witypes/<slug>/` and fixtures only.** If you are editing `engine/` or `ado/workitems.py` to add a type, the seam is wrong — stop.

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
name = "workitem-agent"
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
workitem-report = "workitem_agent.cli:main"
workitem-agent-mcp = "workitem_agent.mcp_server:main"
# Deprecated aliases kept so existing invocations keep working after the rename.
pbi-report = "workitem_agent.cli:main"
pbi-agent-mcp = "workitem_agent.mcp_server:main"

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
cd workitem-agent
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

`workitem-report --check --type <slug>` validates:

- Config file exists and parses
- `ADO_PAT` is set and authenticates against the configured project
- `ANTHROPIC_API_KEY` is set (or whatever env var `[llm].api_key_env_var` names)
- Configured `area_path` and `iteration_path` resolve in ADO
- Embedding model is available (downloads on first run if local)
- Telemetry path (if enabled) is writable; the check appends a single `stage: "check"` record and confirms the file grew

A new contributor's onboarding is complete when this command exits zero.

---

## 6. Build phases

Each phase leaves a runnable, fully green tool. Stop at each definition of done and surface
results for review before starting the next, per `CLAUDE.md`.

Phases 0–3B are behaviour-preserving refactors that keep the external contract; 4–7 add the new
capability. The full rationale for each design decision lives in DESIGN §6.

| Phase | Deliverable | Definition of done |
|---|---|---|
| 0 — Fork, rename, restructure, clean up | Clone repointed at its own remote; `pbi_agent` → `workitem_agent`; `engine/` created; dist/CLI/MCP/config/env renamed with deprecated aliases; `tests/conftest.py` factories; cleanup of unrelated docs, the completed build log, and dead config | Full suite green with **zero assertion changes**; `workitem-report --version` → `0.2.0`; `pbi-report --version` still works; a legacy `pbi-agent.toml` still loads; `bump_prompts.py` no-ops on a clean tree |
| 1 — Type-spec layer | `witypes/spec.py`, `witypes/__init__.py`, `engine/rules.py`, `engine/shapers.py`, `witypes/common/`, `witypes/product_backlog_item/` encoding today's behaviour exactly | `load_spec("product_backlog_item")` round-trips; **no pipeline module imports `witypes` yet**; the three §2 invariant tests pass |
| 2 — Config resolution + `--type` | `work_item_type` in config, `TypeOverrideConfig`, `ResolvedTypeConfig`, `config.resolve_type()`, `--type` flag, MCP `type` parameter, `--check` field-existence verification against live ADO | `workitem-report --check --type product_backlog_item` passes against real ADO; the 5-level precedence matrix is unit-tested; an unknown `[types.x]` is a startup `ConfigError` |
| 3A — Spec-drive the draft side | `Draft` reshape (`work_item_type`, `extras`), `build_extract_tool(spec)`, prompt partials + `compose_extract_prompt` | Composed PBI prompt contains every field rule of the frozen `extract.md`; `--dry-run` draft equivalent to the baseline's on the same input |
| 3B — Spec-drive validate/lint/create/WIQL — **parity gate** | Rule loop in `validator`, spec-driven `linter`, `create_work_item(client, draft, spec)`, `IN (…)` WIQL, `work_item_id` in responses | Four golden checks against the baseline: JSON-patch byte-identical, WIQL identical modulo `IN`, validator table identical, and an end-to-end draft diff over the sample corpus |
| 4 — Bug | `witypes/bug/` spec + prompts + fixtures | `--check --type bug` passes; a real Bug is created with Repro Steps and Value Area populated; **zero lines changed in `engine/` or `ado/workitems.py`** |
| 5 — Feature | `witypes/feature/` spec + prompts + fixtures | A real Feature is created; again zero `engine/` changes |
| 6 — Cross-type duplicate awareness | `type_scope`, `cross_type_matches`, `link_cross_type_matches`, cross-type `--search` | A Bug matching an existing PBI **creates the Bug** and reports the PBI as a cross-type match, never appending |
| 7 — Surfaces and docs | Spec-driven preview labels, report Type column, `--batch --type`, MCP finalised, DESIGN/IMPLEMENTATION/README rewrite | All three types work through CLI and MCP; `grep -ri "pbi_id\|pbi_agent" src/` returns only the deprecation aliases |

---

## 7. Testing strategy

Three tiers, each with its own gate.

| Tier | Scope | Tooling | Gate |
|---|---|---|---|
| **Unit** | Pure functions: config loader, validator, input parser, WIQL builder, embedding cosine math | `pytest`, no network | Every commit |
| **Integration** | Full flows with ADO and LLM mocked: `workitem_draft` → `workitem_submit` end-to-end | `pytest` + `respx` for httpx mocks, mocked Anthropic client | Every commit |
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

A dedicated ADO project (separate from production) is used for smoke tests. Created work items are tagged `smoke-test` and a cleanup script deletes them after each run.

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

**Module**: `workitem_agent/telemetry.py`. Single class `TelemetryRecorder` instantiated once per invocation. Records via `recorder.record(stage, ...)` which appends one JSON object per line to the configured file. Atomic-append safe via stdlib `open(path, "a")` with the file flushed after each write.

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

Defined in `workitem_agent/errors.py`:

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
cd workitem-agent
uv sync
```

Then `uv run workitem-report` or `uv run workitem-agent-mcp`. Alternatively `uv pip install -e .` inside an activated venv.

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
      - run: uv run pytest --cov=workitem_agent --cov-report=term-missing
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
workitem-agent-mcp --transport stdio
```

Subprocess managed by the MCP client (Claude Desktop, Claude Code). Reads JSON-RPC on stdin, writes on stdout, logs to stderr. Single user, single session. This is the local-use mode.

### 12.2 HTTP mode

```bash
workitem-agent-mcp --transport http --port 3000 --auth-token-env-var MCP_AUTH_TOKEN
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
| Prompts as `.md` files under `src/workitem_agent/witypes/` | Matches DESIGN §3.4; reviewable in PRs; loader is a one-function module; no template engine needed in v1 (plain string read) |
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
