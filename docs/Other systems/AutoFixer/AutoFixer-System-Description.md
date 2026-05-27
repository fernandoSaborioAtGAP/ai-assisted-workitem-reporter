# AutoFixer Runtime-Fix Agent — System Description

> **Last updated:** 2026-05-27  
> **Source repo:** `elekta-mosaiq-misc` — branch `lab/clarion/AI/Agents/AutoFixer.wip.21-05-2026`  
> **Path in repo:** `AutoFixer/runtime-fix-agent/`

---

## 1. Purpose & Problem Statement

The AutoFixer Runtime-Fix Agent is an **autonomous error-repair pipeline** for the Elekta MOSAIQ application — a large-scale (.NET 4.8 WinForms) migration from a legacy Clarion 6.2 codebase (5 M+ lines of code). The system was built because:

- The migration introduces hundreds of runtime exceptions that require systematic diagnosis
- Manual debugging at this scale is prohibitively expensive
- Many errors follow repeatable patterns that a well-contextualized LLM can resolve autonomously

**What it does end-to-end:**

1. Drives the MOSAIQ WinForms application through UI automation following a YAML test plan
2. Captures runtime exceptions in real time from crash logs
3. Assembles rich code context from a Neo4j symbol graph (6 layers: crash site, call stack, class metadata, Clarion origin mapping, blast radius)
4. Sends the context to Anthropic Claude to generate a targeted fix proposal
5. Applies the fix atomically on a git branch
6. Validates via MSBuild and runtime re-execution
7. Loops until the test case passes or the session budget is exhausted

**Guiding design principles:**
- Fail loudly, never silently — every change is versioned and reversible
- Context quality beats prompt cleverness — invest in the indexer
- The LLM is a collaborator, not an authority — all proposals pass mechanical validation
- Horizontal over vertical — every component is independently testable

---

## 2. High-Level Architecture

```
detector/ → context/ → llm/ → patcher/ → validator/ → reporter/
     ↑                                         ↑
  graph/  (Neo4j queries, read-only)    test_runner/ (step execution)
  indexer/ (Roslyn symbol extraction)
```

The agent runs as a **state machine** inside an orchestration loop:

```
IDLE → PREFLIGHT → LAUNCHING → RUNNING → DETECTING
     → ASSEMBLING_CONTEXT → FIXING → VALIDATING
     → RUNNING (loop next error) | DONE | BLOCKED
```

`DONE` and `BLOCKED` are terminal. `VALIDATING` loops back to `FIXING` on retries.

---

## 3. Pipeline Stages

### 3.1 Detector (`detector/`)

Prepares the environment and captures errors.

| File | Role |
|------|------|
| `preflight.py` | MSBuild compile check, config validation before the loop starts |
| `program_patcher.py` | Injects a `FirstChanceException` handler into `Program.cs` to capture the original thread stack at throw time |
| `log_monitor.py` | Real-time watchdog on `Logs/` directory — yields `ErrorContext` objects as crash events appear |
| `error_parser.py` | Converts raw JSON log entries into `ErrorContext`; handles async state machines (`MoveNext`), lambda display classes, P/Invoke frames, wrapper exceptions |

**Key invariants:**
- `Program.cs` patching is idempotent (guarded by `// [AGENT_PATCH_START]` / `// [AGENT_PATCH_END]` comments)
- Each error is identified by `error_id = SHA-256(exception_type + crash_file + crash_line)`
- Wrapper exceptions (`TargetInvocationException`, `AggregateException`, `CompositionException`, etc.) are automatically unwrapped to expose the meaningful inner exception

### 3.2 Context Assembler (`context/`)

Assembles a 6-layer `ProjectContext` from Neo4j and local sources.

| Layer | Extractor | Source | What it provides |
|-------|-----------|--------|-----------------|
| 1 | `crash_site_extractor.py` | Neo4j symbol queries | Enclosing method body at crash line; partial-class companions; resource-lookup context for `MissingManifestResourceException` |
| 2 | `callgraph_extractor.py` | Neo4j callgraph queries | Method bodies for each user-code stack frame; caller/callee annotations |
| 3 | *(reserved)* | — | Semantic neighbour search — not yet active |
| 4 | `class_metadata_extractor.py` | Neo4j symbol + inheritance queries | Fields, base class, interfaces, constructor signatures, full ancestor chain |
| 5 | `clarion_origin_enricher.py` | Local YAML/JSON + `clarion_reverse/` subpackage + secondary LLM (Haiku) | Reverse-engineers which Clarion 6.2 CLW module the C# class came from; provides migration hints |
| 6 | `impact_analyzer.py` | Neo4j impact queries | Blast radius — direct and transitive callers, affected projects, entry-point flag |

`context_assembler.py` orchestrates all layers with graceful degradation (each layer in its own try/except). `token_budget.py` trims to ≤ 8,000 input tokens by dropping layers in order: L6 → L5 → L2 trailing frames → L1 partials.

### 3.3 LLM Interaction (`llm/`)

All Anthropic SDK calls go exclusively through `llm/client.py`.

| File | Role |
|------|------|
| `client.py` | Resilient API client: exponential backoff (1 → 16 s, ±20% jitter), 5-attempt max, model fallback to Haiku after 3 consecutive Sonnet failures, 120 s per-call timeout, $5 USD session cost cap |
| `prompt_builder.py` | Renders `ProjectContext` into system + user prompts from template files in `llm/prompts/` |
| `response_parser.py` | Parses JSON response into `LLMFixProposal` dataclass |
| `safety_checker.py` | Post-proposal validation: rejects changes to auto-generated files, external assemblies, oversized proposals (> 10 files) |
| `clarification.py` | When LLM sets `needs_more_context=true`: fetches up to 5 additional snippets via `FileBasedSymbolFetcher`, makes one follow-up call |
| `vision_client.py` | Multimodal support (screenshot-based context) |

**Confidence-retry loop:** When `confidence_retry.enabled=true`, the agent makes up to `max_attempts` LLM calls per error before applying a fix. Attempt 1 uses the standard prompt; attempts 2..N append a retry addendum summarizing previous failed proposals. Exits early on `HIGH` confidence; falls back to highest-confidence attempt seen.

**`LLMFixProposal` contract:**
```python
LLMFixProposal(
    root_cause: str,
    confidence: FixConfidence,        # HIGH | MEDIUM | LOW
    fixes: list[FileFix],             # file, original_code, fixed_code, line_start, line_end, explanation
    reasoning: str,
    needs_more_context: bool,
    additional_context_requests: list[ContextRequest],
    confidence_rationale: str         # required when confidence != HIGH
)
```

### 3.4 Patcher (`patcher/`)

Applies fixes atomically with git isolation.

| File | Role |
|------|------|
| `fix_applier.py` | Validates `original_code` against the file (whitespace-normalized), creates `.agent_backup`, writes to `.tmp` then atomically renames (`os.replace`), applies multiple fixes per file in descending line order, rolls back all files on partial failure |
| `git_manager.py` | Opens a session branch `agent/fix-session/<UTC-timestamp>`, commits the `Program.cs` injection at preflight, then one fix commit per resolved error |
| `safety_checker.py` | Pre-apply rules: no generated files, no external assemblies, no `NotImplementedException` in `fixed_code`, max 10-file proposals |
| `propagator/` | Pattern-based fix propagation to sibling call sites (experimental; off by default) |

### 3.5 Validator (`validator/`)

Confirms the fix actually works.

| File | Role |
|------|------|
| `build_validator.py` | Runs MSBuild on affected `.csproj` files (600 s timeout); rolls back on build failure |
| `runtime_validator.py` | Re-launches the app, re-executes the same test plan, captures all errors from the log feed with a 2 s drain window |
| `outcome_classifier.py` | Maps (pre-errors, post-errors, original error) to: `FIXED` / `SAME_ERROR` / `NEW_ERROR` / `REGRESSION` / `TIMEOUT` / `BUILD_FAILED` |

Outcome routing in the state machine:
- `FIXED` → continue to next error in queue (or `DONE`)
- `SAME_ERROR` / `NEW_ERROR` → loop back to `FIXING` (retry with a new LLM proposal)
- `REGRESSION` / `TIMEOUT` / `BUILD_FAILED` → rollback + `BLOCKED`

### 3.6 Reporter (`reporter/`)

Logs and visualizes results.

| File | Role |
|------|------|
| `fix_logger.py` | Append-safe JSONL writer to `data/reports/fix_log.jsonl`; platform file locking (`msvcrt` on Windows, `fcntl` on POSIX) |
| `session_reporter.py` | Human-readable Markdown session summary under `data/run_summaries/` |
| `dashboard.py` | Streamlit web dashboard (optional) — fix rates, cost tracking, exception type heatmap |

---

## 4. Supporting Modules

### 4.1 Contracts (`contracts/`)

Single source of truth for all cross-module data types. **Modifying any field requires grepping all instantiation sites across the codebase.**

| File | Key Types |
|------|-----------|
| `error_models.py` | `ErrorContext`, `StackFrame` |
| `context_models.py` | `CodeSnippet`, `ClassMetadata`, `Layer1Context`, `Layer2Context`, `ImpactSummary`, `ProjectContext` |
| `llm_models.py` | `FixConfidence`, `FileFix`, `ContextRequest`, `LLMFixProposal` |
| `execution_models.py` | `TestPlan`, `ExecutionContext` |
| `report_models.py` | `FixRecord` |
| `validation_models.py` | `ValidationOutcome`, `BuildResult`, `RuntimeResult` |
| `propagation_models.py` | Pattern propagation contract (experimental) |

### 4.2 Graph (`graph/`)

Neo4j integration. All Cypher lives here. The context assembler is **read-only** against this layer.

**Writers** (must run in this order during indexing):
1. `SymbolWriter` — `:Class`, `:Method`, `:Field`, `:Property`, `:Namespace` nodes
2. `CallGraphWriter` — `[:CALLS]`, `[:READS]`, `[:WRITES]`, `[:THROWS]`, `[:CATCHES]` edges
3. `InheritanceWriter` — `[:INHERITS]`, `[:IMPLEMENTS]`, `[:OVERRIDES]` edges
4. `ProjectWriter` — `:Project`, `:File` nodes + `[:BELONGS_TO]`, `[:REFERENCES]` edges

**Query facades** (read-only, used by context assembler):
- `symbol_queries.py` — `get_enclosing_method()`, `get_class_metadata()`, `get_methods_in_file()`
- `callgraph_queries.py` — `get_direct_callers()`, `get_direct_callees()`, `get_call_path()`
- `inheritance_queries.py` — `get_ancestors()`, `get_descendants()`, `get_implementors()`
- `impact_queries.py` — `get_blast_radius()`, `get_transitive_callees()`, `is_entry_point()`
- `field_usage_queries.py` — `get_field_writers()`, `get_field_readers()`
- `project_queries.py` — `get_project_for_file()`, `get_project_dependencies()`

**Graph schema:** 7 node types (Namespace, Class, Method, Field, Property, Project, File, ExceptionType) and 10+ relationship types.

**Incremental updates** (post-fix): Changed files detected by git → per-file DETACH DELETE + rewrite, incoming relationships cached and restored.

### 4.3 Indexer (`indexer/`)

Extracts C# symbols into Neo4j using a .NET 8 Roslyn CLI.

- `roslyn-cli/` — .NET 8 console app; opens the solution via `MSBuildWorkspace`, performs full semantic analysis, emits 18 CSV files (nodes: namespace, class, method, field, property, project, file; relationships: all edge types)
- `roslyn_extractor.py` — Python wrapper that invokes the CLI and returns output CSV paths
- `graph_indexer.py` — Legacy SQLite indexer (superseded)

Output CSVs land in `data/export/` and are loaded into Neo4j by the graph writers.

### 4.4 Orchestrator (`orchestrator/`)

Agent loop and state machine.

| File | Role |
|------|------|
| `state_machine.py` | Explicit state machine; all transitions validated against `_TRANSITION_GRAPH`; full history logged as `(timestamp, from, to, reason)` tuples |
| `agent_loop.py` | Main orchestration loop wiring all pipeline stages; handles dry-run, manual mode, SIGINT graceful shutdown |
| `doctor.py` | Pre-flight environment checks (Neo4j connectivity, MSBuild available, config keys present) |
| `debug_recorder.py` | Dumps per-iteration context, prompts, LLM response, fix proposal, safety results, and outcomes to `data/debug/<test_case>/<timestamp>/` when `--debug-context` is set |
| `iteration_manager.py` | Tracks iteration count per error; enforces `max_iterations` cap |
| `console.py` | Terminal output formatting (progress lines, phase banners, cost tracking) |

### 4.5 UI Automation (`ui_automation/`) — Windows-only

pywinauto UIA backend for driving the MOSAIQ WinForms app.

- **`app_driver.py`** — process launch, main-window wait, graceful teardown, health monitoring
- **`actions/`** — click, double_click, right_click, type, select, navigate (menu paths), date (DateTimePicker), assert, screenshot, launch
- **`locators/`** — 4-tier control finding: AutomationId → Name + ControlType → ClassName + Index → Position
- **`fallback/`** — 4-tier fallback chain: locator retry → keyboard navigation → Claude Vision (screenshot → coordinate) → skip-and-flag
- **`winstate/`** — window tracking, app health monitoring (heartbeat, freeze detection, process exit)

**Requires a real Windows desktop session — does not run headless or in CI.**

### 4.6 Test Runner (`test_runner/`)

YAML test-plan executor.

- Plans live in `test_runner/plans/TC-*.yaml`
- `execution_engine.py` drives the app step-by-step with checkpoint/resume support
- Execution state persisted to `data/state/execution_state_{run_id}.json` for crash recovery

**Test case YAML structure:**
```yaml
test_case:
  id: TC-NNNN
  name: ...
  app_executable: Elekta.Mosaiq...exe
  timeout_seconds: 60
steps:
  - id: S01
    action: type | click | navigate | assert | screenshot | ...
    target: {name: ..., auto_id: ...}
    value: ...
checkpoints: [S04]
fallback_policy:
  max_retries_per_step: 2
  on_locator_failure: visual_llm
  on_visual_failure: keyboard_nav
  on_keyboard_failure: skip_and_flag
```

### 4.7 Configuration (`config/`)

- `agent_config.yaml` — all runtime tuning: models, token budgets, retry limits, layer settings, confidence retry, cost guard thresholds, Clarion settings, propagation settings
- `paths.py` — path resolution relative to `workspace_root`
- `exception_checklist.yaml` — heuristics for common exception types
- `exception_heuristics.yaml` — framework exception mapping

---

## 5. Key Data Flows

### Error Detection → Fix → Validation (one iteration)

```
JSON crash log
  ↓ error_parser
ErrorContext(exception_type, crash_file, crash_line, stack_frames[], error_id)
  ↓ context_assembler (L1–L6)
ProjectContext(crash_site, call_stack_frames, class_metadata, migration_hint, impact, token_count)
  ↓ prompt_builder + LLMClient
LLMFixProposal(root_cause, confidence, fixes[], reasoning, needs_more_context)
  ↓ safety_checker (pre-apply)
  ↓ fix_applier (atomic write + .agent_backup + git commit)
Modified source files
  ↓ build_validator (MSBuild)
BuildResult(success | errors[])
  ↓ runtime_validator (re-launch + re-run plan)
RuntimeResult(errors_observed[])
  ↓ outcome_classifier
ValidationOutcome: FIXED | SAME_ERROR | NEW_ERROR | REGRESSION | TIMEOUT | BUILD_FAILED
  ↓ state machine routing
FixRecord → fix_log.jsonl
```

### Indexing Flow (one-time setup / incremental update)

```
.sln file
  ↓ Roslyn CLI (.NET 8)
18 CSV files in data/export/
  ↓ graph pipeline (4 writers in order)
Neo4j graph (7 node types, 10+ edge types)
```

---

## 6. What AutoFixer Detects and Fixes

**Error types detected:**
- `NullReferenceException`, `InvalidOperationException`, `ArgumentException`, `KeyNotFoundException`
- `MissingManifestResourceException` (resource path lookup failures from the Clarion migration)
- Build failures (MSBuild compile errors)
- Wrapper exceptions automatically unwrapped: `TargetInvocationException`, `TypeInitializationException`, `ReflectionTypeLoadException`, `AggregateException`, `CompositionException`

**Fix types generated by the LLM:**
- Null-check guards before dereferencing
- Resource path corrections
- Field/property initialization before first use
- Constructor argument fixes
- Missing interface method implementations
- Exception handling additions
- Clarion-to-C# semantic adaptation (field initialization, threading model, etc.)

**Scope limits (what it does NOT do):**
- Does not fix compile errors that prevent the app from launching
- Does not handle non-deterministic/race-condition failures
- Does not perform multi-file refactors beyond small coordinated patches
- Does not touch database schema, configuration, or deployment
- Requires crashes to be reproducible via the YAML test plan
- Targets .NET 4.8 + Clarion-migrated C# only

---

## 7. Infrastructure Requirements

| Dependency | Purpose | Notes |
|------------|---------|-------|
| Python 3.11+ | Agent runtime | Managed via `uv` |
| .NET 8 SDK | Roslyn CLI build | One-time setup |
| .NET 4.8 SDK / MSBuild | MOSAIQ solution build | Must be on the PATH |
| Neo4j 5.x Community | Symbol graph database | Docker Compose provided |
| Docker | Neo4j container | Required for `setup_neo4j.sh` |
| Windows desktop session | UI automation | `ui_automation/` requires real desktop (no headless) |
| Anthropic API key | LLM calls | `ANTHROPIC_API_KEY` in `.env` |
| Git | Branch isolation, rollback | Repo must be a git working tree |

**Environment variables:** `ANTHROPIC_API_KEY`, `NEO4J_URI`, `NEO4J_USER`, `NEO4J_PASSWORD`

---

## 8. Runtime Cost Model

| Scenario | LLM calls/session | Cost (Sonnet primary) |
|----------|------------------|-----------------------|
| Simple (3–5 errors) | ~5 | ~$0.18 |
| Medium (7–12 errors) | ~14 | ~$0.49 |
| Complex (15–25 errors) | ~34 | ~$1.16 |
| Very complex (30–50 errors) | ~80 | ~$2.69 |

Hard session cap: **$5.00 USD** (enforced before each LLM call). Monthly cost for 8 sessions/day ≈ $74 USD.

---

## 9. CLI Reference

All commands run from `AutoFixer/runtime-fix-agent/`:

```bash
# Run the agent against a test case
uv run python main.py run --test-case TC-0001-login
uv run python main.py run --test-case TC-0001-login --mode manual   # wait for human-triggered crash
uv run python main.py run --test-case TC-0001-login --dry-run       # no patches, no git ops
uv run python main.py run --test-case TC-0001-login --debug-context # dump full context/prompts/responses

# Index the codebase into Neo4j
uv run python main.py index --symbols

# View fix history
uv run streamlit run reporter/dashboard.py
```

Debug artifacts land in `data/debug/<test_case>/<timestamp>/` and include per-iteration: error JSON, context JSON/MD, prompts JSON, LLM response JSON, fix proposal, safety results, and validation outcome.

---

## 10. Redundancy Assessment Notes

AutoFixer is **highly specialized** for the following problem domain:

- **Target:** Elekta MOSAIQ WinForms app (C# / .NET 4.8, Clarion migration)
- **Trigger:** Runtime exceptions caught during scripted UI test case execution
- **Action:** Autonomous code patch generation + application + validation
- **Feedback loop:** Build + re-run (fully automated)
- **Human involvement:** Only needed when proposals are low-confidence or safety rules block application

If a new agent is being considered for **any of the following**, AutoFixer likely already covers it:

| Potential overlap area | AutoFixer coverage |
|------------------------|-------------------|
| Runtime error analysis for MOSAIQ | ✅ Full coverage |
| Code context from Neo4j graph | ✅ 6-layer context assembly (L1–L6) |
| LLM-generated fix proposals for C# | ✅ With confidence retry and safety gates |
| Atomic code patching with rollback | ✅ Git-isolated, `.agent_backup` + git rollback |
| Build validation after a patch | ✅ MSBuild validator |
| Runtime re-validation after a patch | ✅ App re-launch + test-plan re-run |
| UI automation for MOSAIQ WinForms | ✅ pywinauto 4-tier fallback chain |
| Clarion-to-C# migration hint lookup | ✅ Layer 5 with reverse CLW engineering |
| Blast-radius analysis (who else breaks?) | ✅ Layer 6 impact analyzer |
| Fix audit trail / dashboard | ✅ JSONL log + Streamlit dashboard |

**Potential gaps** (areas AutoFixer does NOT cover, where a new agent might add value):

- Static analysis / code smell detection (not triggered by runtime crashes)
- Proactive refactoring suggestions (not triggered by errors)
- PBI / backlog management or progress reporting (not a scope concern)
- Cross-service or API-level integration testing (targets only the WinForms app)
- Non-MOSAIQ codebases (the Neo4j graph and Clarion hints are MOSAIQ-specific)
- Test case creation (plans must be authored manually; no auto-discovery of what to test)
