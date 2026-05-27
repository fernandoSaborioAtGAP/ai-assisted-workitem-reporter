# TechDebtOrch — System Reference

> Last updated: 2026-05-27  
> Source: `s:\Elekta-Mosaiq\Lab\Tools\TechDebtOrch\tech-debt-orch\`  
> Authoritative design spec: `PLAN.md` (v1)

---

## 1. Purpose

TechDebtOrch is a Python orchestration that **autonomously reduces technical debt** in the migrated
C# codebase (`elekta-mosaiq-target\ClarionCSharp`). The legacy Clarion→C# migration tool left
comment markers wherever the automated migration could not produce correct code:

```
// GAP-TODO: <userid>  <description>
// GAP-WORKAROUND: <userid>  <description>
```

TechDebtOrch discovers those markers, classifies the underlying problem, proposes and applies
code fixes, verifies them against a C# compiler, opens Azure DevOps pull requests, and extracts
reusable patterns into a knowledge base — all with three bounded human approval gates.

**Two primary objectives for every fix:**
1. The fixed code must behave as close to the legacy Clarion code as possible.
2. The fixed code must follow migration patterns and best practices already in ClarionCSharp.

**What the system never does:**
- Comment out or `if(false)`-wrap code
- Swallow issues with `try/catch`
- Defer problems with `throw NotImplementedException`
- Delete a marker without actually fixing the underlying code
- Touch any file outside `elekta-mosaiq-target\ClarionCSharp\` at runtime

---

## 2. High-Level Architecture

### 2.1 Framework and Runtime

| Concern | Choice |
|---|---|
| Orchestration framework | Microsoft Agent Framework (MAF) Python 1.0 (`agent-framework` package) |
| Graph construction | `WorkflowBuilder` — directed acyclic graph of executor nodes |
| Checkpointing | MAF built-in SQLite checkpointing; enables `resume` after crash |
| LLM provider | Anthropic API directly (`ANTHROPIC_API_KEY`); NOT Azure OpenAI |
| LLM client | `agent_framework.anthropic.AnthropicClient` |
| Reasoning-intensive agents | Claude reasoning model (configurable; typically claude-opus-4.x) |
| Fast/coding agents | Claude fast model (configurable; typically claude-haiku or claude-sonnet) |
| Persistent state | SQLite via SQLAlchemy ORM at `tech-debt-orch/db/state.db` |
| Approval files | Filesystem-based: `approvals/{pending,approved,rejected}/{solution,learning}/` |
| CLI | Click-based; entry point `orchestrator.py` → `tech_debt_orch.cli:main()` |

### 2.2 Per-Workaround State Machine

Every GAP marker is tracked as a **Workaround** record in SQLite with a `status` field.
Transitions are linear with retry loops:

```
discovered
    │
    ▼
context_built
    │
    ▼
classified ──── [pinvoke-skip] ──────────────────────────→ skipped_pinvoke  (terminal)
    │
    ├── [comment-only-confirm] ──→ CoderConfirm ──────────→ verifying
    │
    └── [all other classes] ──→ Fixer
                                  │
                                  ▼
                        awaiting_solution_approval
                                  │  (human approves)
                                  ▼
                        solution_approved
                                  │
                                  ▼
                              Coder ──── [compile fail, retry ≤2] ──→ Fixer
                                  │
                                  ▼
                             verifying ←─────── CoderConfirm (merges here)
                                  │
                                  ▼
                            Verifier ──── [issues, same retry budget] ──→ Fixer
                                  │
                                  ▼
                         verified_locally
                                  │
                                  ▼
                            Publisher
                                  │
                                  ▼
                              pr_open / pr_adopted  (human merges in ADO)
                                  │
                                  ▼
                             pr_merged
                                  │
                                  ▼
                              Learner (async, post-merge)
                                  │
                        awaiting_learning_approval
                                  │  (human approves)
                                  ▼
                           knowledge/<slug>.md
```

**Terminal statuses:** `skipped_pinvoke`, `pr_merged`, `resolved_externally`, `needs_human`, `failed`

### 2.3 Workflow Graph (MAF WorkflowBuilder)

Defined in `src/tech_debt_orch/workflow.py` (~774 lines).

The graph contains **7 executor nodes**:

| Node | Executor class | Trigger condition |
|---|---|---|
| ctx | ContextBuilderExecutor | status == discovered |
| clf | ClassifierExecutor | status == context_built |
| fix | FixerExecutor | status ∈ {classified, solution_approved, build_failed} and class_id ≠ comment-only-confirm |
| cod | CoderExecutor | status == solution_approved (after Fixer path) |
| confirm | ConfirmOnlyExecutor | status == classified and class_id == comment-only-confirm |
| ver | VerifierExecutor | status == verifying |
| pub | PublisherExecutor | status ∈ {verified_locally, publish_failed} |

**Conditional routing after Classifier:**
```python
if class_id == "comment-only-confirm":
    → ConfirmOnlyExecutor
else:
    → FixerExecutor
```

**Retry loops:**
- `build_failed` → FixerExecutor (with compile errors injected as `build_feedback`)
- `retry_count_fixer` capped at `config.retries.fixer_max` (default 2); on exhaustion → `needs_human`
- `retry_count_coder` capped at `config.retries.coder_max` (default 2)

**Batch vs Single-mode:**
- **Batch:** Fixer output stays in `approvals/pending/solution/`; humans review offline; `resume` picks up approved items on next run
- **Single (interactive):** MAF `request_info(ApprovalRequest)` pauses the graph and waits for CLI response before continuing

### 2.4 Run Lifecycle (Batch Mode)

```
orchestrator.py run [--limit N] [--workaround-id ID]
    │
    ├─ RepoSync: git fetch + fast-forward pull + submodule update
    ├─ Discover: scan ClarionCSharp, upsert DB, reconcile deleted markers
    ├─ For each eligible workaround (up to N):
    │      Resume from current status → run graph executors
    ├─ Learner poll: check ADO for merged PRs → draft KB entries
    └─ Summary: print counts by outcome, log costs.json + summary.md
```

**Run artifacts (per run):** `runs/<timestamp>/events.jsonl`, `summary.md`, `costs.json`

### 2.5 Two-Phase Coder/Publisher Split

The Coder and Publisher are intentionally separated:

| Phase | What it does | Remote I/O |
|---|---|---|
| Coder | Checkout branch → apply edits → compile → local commit | None |
| Publisher | git push → create ADO PR → link Work Item | ADO REST API + git remote |

This isolation means retry loops (compile fails, Verifier issues) never interact with remote state.
Publisher is idempotent: it checks for an existing PR on the source branch before creating a new one.

---

## 3. Agent Inventory

### 3.1 Discover
- **File:** `src/tech_debt_orch/agents/discover.py` (~74 lines)
- **Type:** Pure Python, no LLM, idempotent
- **Input:** `clarion_csharp_path` (directory root)
- **Output:** `DiscoverResult` — counts of inserted, updated, resolved_externally, total_scanned
- **Logic:**
  - Recursively scans all `.cs` files
  - Regex: `(?i)//\s*GAP-(?:TODO|WORKAROUND):\s*(?-i:[a-z]+)\b`
    - Captures lowercase user ID immediately after colon
    - Auto-skips capitalized variants (tooling artifacts from the migration conversion tool)
  - Computes Workaround ID = `SHA1(normalize(marker_line) + 3-lines-before + 3-lines-after)`
  - Upserts into `workarounds` table
  - Reconcile: markers no longer present in files → `resolved_externally` if not terminal

### 3.2 ContextBuilder
- **File:** `src/tech_debt_orch/agents/context_builder.py` (~196 lines)
- **Type:** Pure Python + git + tree-sitter, no LLM
- **Input:** `Workaround` record
- **Output:** `Context` dataclass, persisted to `workarounds.context_json`; status → `context_built`
- **Context fields:**
  - `file_path`, `line_no`, `marker_text`
  - `workaround_block` — lines of code belonging to this workaround
  - `surrounding_code` — ±50 lines numbered, for LLM context window
  - `commit_info` — hash, author, date, message of introducing commit
  - `other_files_in_commit` — other changed files (migration context)
  - `workaround_block_derivation` — `"git-diff"` or `"fallback-blank-line"`
  - `enclosing` — C# namespace → type chain → member via **tree-sitter** (`csharp_parser.py`)
  - `clarion_origin` — decoded Clarion construct (kind, name, program) via `clarion_reverse` decoder
  - `clarion_source` — `list[SourceCandidate]` from legacy `elekta-mosaiq-src/` (`clarion_locator.py`)
- **Block derivation strategy:**
  1. Primary: `git log -L <line>:<file>` → extract added/modified lines from the introducing commit diff
  2. Fallback: marker line + following lines until blank line or end-of-block
- **Clarion origin decoding:** tree-sitter extracts fully-qualified C# name → `clarion_reverse` decoder maps naming patterns to Clarion kind (PROCEDURE, CLASS, FUNCTION, etc.)
- **Legacy source lookup:** `clarion_locator.py` two-tier search:
  - Tier 1: exact basename match across all `.clw` / `.inc` / `.equ` files (cached)
  - Tier 2: `git grep` for declaration keywords (PROCEDURE, CLASS, QUEUE, etc.)

### 3.3 Classifier
- **File:** `src/tech_debt_orch/agents/classifier.py` (~138 lines)
- **Type:** MAF LLM agent, fast model
- **Input:** `Workaround` with `context_json`; taxonomy YAML; config regex
- **Output:** `ClassificationResult` — `{class_id, confidence: float 0..1, rationale, tags}`; status → `classified` or `skipped_pinvoke`
- **PInvoke heuristic:** before any LLM call, regex checks for `DllImport`, `Marshal.*`, `extern`, `[UnmanagedFunctionPointer]`, or `/interop/` in path; match → `pinvoke-skip` (confidence=1.0), no API call, terminal status
- **Prompt:** `prompts/classifier.md` — injected with full taxonomy + workaround context
- **Token usage + cost** logged per call

### 3.4 Fixer
- **File:** `src/tech_debt_orch/agents/fixer.py` (~663 lines)
- **Type:** MAF LLM agent, reasoning model
- **Input:** `Workaround` with `classification_json`; approved KB entries (top-5 by class+tag overlap); optional `build_feedback` (compile errors or Verifier critique from retry)
- **Output:** `ProposedSolution` markdown file at `approvals/pending/solution/<wid>.md`; status → `awaiting_solution_approval`
- **ProposedSolution schema (JSON inside Markdown):**
  ```json
  {
    "problem_summary": "string",
    "legacy_intent": "string",
    "proposed_code_change": "Before/After pairs with ### file:line headers",
    "pr_title": "imperative-mood fix description",
    "wi_title": "problem description",
    "rationale_primary": "string",
    "rationale_secondary": "migration pattern reference",
    "generalization_potential": "regex/Roslyn rule if generalizable-pattern",
    "risks_unknowns": "string",
    "kb_refs": ["slug1", "slug2"],
    "confidence": 0.0,
    "lines": "file:line"
  }
  ```
- **Before/After format (two supported shapes):**
  1. Multi-site: one or more `### path:line` headers each followed by `Before:` / `After:` fenced blocks
  2. Legacy: single unified `After:` label + code fence
- **Output linter** (`_lint_proposed_code`): scans only the After blocks; bans:
  - Unresolved `GAP-TODO` / `GAP-WORKAROUND` markers
  - `if(false)` patterns
  - `NotImplementedException`
  - Requires `confirm_label` present in output code
- **Marker convention:** old marker replaced with `<confirm_label>: <userid>. MM-DD-YYYY. <rationale ≤120 chars>`
- **Retry behaviour:** on retry, build errors or Verifier issues are injected as additional context; Fixer must revise, not regenerate verbatim

### 3.5 CoderConfirm (deterministic fast-path)
- **File:** `src/tech_debt_orch/agents/coder_confirm.py` (~285 lines)
- **Type:** Pure Python, no LLM
- **Trigger:** `class_id == "comment-only-confirm"` (code already correct; only the GAP marker needs replacing)
- **Input:** `Workaround`
- **Output:** `CoderConfirmResult` — `{succeeded, branch_name, solution_path, error}`; auto-writes to `approvals/approved/` (bypasses approval gate)
- **Logic:**
  1. Derives `pr_title` and `wi_title` deterministically from marker text (extracts PBI number phrase if present, e.g. `'788584: ...'`)
  2. Writes stub `ProposedSolution` directly to `approvals/approved/<wid>.md` (no pending step)
  3. Replaces GAP marker in-place with `confirm_label + original-owner-userid + date + rationale`
  4. Checkout branch `tech-debt/<wid[:8]>`, apply marker swap, commit
  5. Hands off to Verifier → Publisher
- **On failure:** → `needs_human` (not Fixer retry; same deterministic path would hit same error)

### 3.6 Coder
- **File:** `src/tech_debt_orch/agents/coder.py` (~367 lines)
- **Type:** MAF LLM agent, fast model; LOCAL ONLY (no push/PR)
- **Input:** `Workaround` with `branch_name` (will be set); `solution_path` (approved solution.md)
- **Output:** `CoderResult` — `{succeeded, branch_name, build_errors}`; status → `verifying` or `build_failed`
- **Tools available to Coder LLM:**
  - `read_file(path, start_line, end_line)` — max_window_lines enforced for ClarionCSharp files
  - `replace_in_file(path, old_text, new_text, line_hint?)` — exact snippet substitution
  - `write_file(path, content, target_marker?)` — for marker-only changes
  - `checkout_new_branch(name, base_branch)` — idempotent; stale branch cleanup
  - `git_commit(message)` — local commit only; no push
  - `cscompile_solution()` — invokes Mobilize.Roslyn.CSCompile.exe; returns structured errors
- **Branch naming:** `tech-debt/<workaround_id[:8]>` (deterministic from workaround SHA1)
- **Idempotent branch logic:**
  - Branch absent → create from `base_branch`
  - Branch exists, no `pr_url`, no remote ref → hard-discard + recreate
  - Branch exists + `pr_url` or remote ref → error; operator must `reset <wid>`
- **Execution flow:**
  1. Parse change sites from solution (extract `### path:line` headers; sort bottom-up per file to avoid line-shift issues)
  2. `checkout_new_branch`
  3. For each site: `read_file` → `replace_in_file` or `write_file`
  4. `cscompile_solution()` — if errors → return them (triggers Fixer retry)
  5. `git_commit("[tech-debt] <pr_title>")`

### 3.7 Verifier
- **File:** `src/tech_debt_orch/agents/verifier.py` (~153 lines)
- **Type:** MAF LLM agent, reasoning model
- **Input:** `Workaround` with `branch_name`; `solution_path` (approved solution.md)
- **Output:** `VerifierResult` — `{ok: bool, issues: list[str]}`; status → `verified_locally` or `build_failed`
- **Verification rules (non-negotiable):**
  - Old `GAP-TODO` / `GAP-WORKAROUND` marker must be replaced with `confirm_label + correct userid`
  - No `if(false)`, `try/catch` wrapping, or exception-throwing patterns in diff
  - No file writes outside `ClarionCSharp\`
  - No unrelated edits in diff
  - Diff must semantically match the approved ProposedSolution (minor whitespace drifts OK)
- **Userid extraction:** scans `After` blocks of solution for first occurrence of `<confirm_label>: <userid>`
- **Data source:** committed diff via `git_ops` (`base_branch..tech-debt/<id>`)
- **Prompt:** `prompts/verifier.md` — injected with ProposedSolution text + committed diff
- **On issues:** status → `build_failed`; routed back to Fixer with Verifier critique (same retry budget as compile failures)

### 3.8 Publisher
- **File:** `src/tech_debt_orch/agents/publisher.py` (~261 lines)
- **Type:** Pure Python, no LLM
- **Input:** `Workaround` with `branch_name` and `class_id`; approved `solution_text`; ADO config
- **Output:** `PublisherResult` — `{succeeded, pr_url, pr_id, adopted_existing, error}`; status → `pr_open`, `pr_adopted`, or `publish_failed`
- **Idempotency:** queries ADO for existing PR on `source_branch == branch_name`; if found and title/target match → adopt (no duplicate PR)
- **PR creation:**
  - Title: `[tech-debt] <pr_title from solution>`
  - Description: solution body (trimmed to 3800 chars if too long)
- **Work Item linking:**
  - If marker text contains PBI number pattern (`'\d+: ...'`) → verify PBI exists and is not in Removed state → link it
  - Else → create new PBI under `config.ado.pbi_area_path` → link to PR
  - Link URI format: `vstfs:///Git/PullRequestId/{projectId}%2F{repoId}%2F{prId}`
- **Dry ADO mode (`--dry-ado`):** stubs all git push and ADO calls; writes evidence to `C:\TechDebtOrch\Dummy\<run_id>.jsonl`

### 3.9 Learner
- **File:** `src/tech_debt_orch/agents/learner.py` (~224 lines)
- **Type:** MAF LLM agent, reasoning model
- **Trigger:** After a PR is merged in ADO (polled from ADO on each run)
- **Input:** merged PR info; approved `solution_path`; existing KB entries (filtered by class_id + tags)
- **Output:** KB draft at `approvals/pending/learning/<slug>.md`; or `None` if not novel enough
- **Novelty check (before LLM call):**
  - Score draft concept against top-5 existing KB entries (keyword + class overlap)
  - `score = class_match(+1.0) + Σ tag_overlap(+0.5 each)`
  - If `max_score >= learner.novelty_threshold` (default 0.4) → skip draft
- **KB entry schema (YAML frontmatter + Markdown body):**
  ```yaml
  slug: kebab-case-identifier
  class: class_id
  tags: [tag1, tag2]
  added: ISO timestamp
  source_workaround: wid
  ```
  Body sections:
  1. `# Title`
  2. `## When this applies`
  3. `## Legacy Clarion behavior`
  4. `## Correct C# replacement`
  5. `## Example before/after` (code fences)
  6. `## Gotchas`
- **Approval workflow:** human reviews `approvals/pending/learning/<slug>.md`; `approve <slug> --kind learning` → moves to `knowledge/<slug>.md`, rebuilds `knowledge/INDEX.md`
- **Taxonomy extension:** Learner may also propose new taxonomy classes via `approvals/pending/learning/taxonomy-<slug>.md`

---

## 4. Tools

### 4.1 filesystem.py
- Reads `.cs` files with encoding detection fallback chain: `utf-8-sig` → `cp1252` → `latin-1`
- `replace_in_file(path, old_text, new_text, line_hint?)`: exact-snippet substitution; uses `line_hint` to disambiguate when same text appears multiple times
- `write_file(path, content, target_marker?)`: writes with pre-write marker linting — rejects files containing unresolved `GAP-TODO`/`GAP-WORKAROUND` in new content
- **Security enforcement:** writable root strictly limited to `elekta-mosaiq-target\ClarionCSharp\`; any write outside this path raises an error

### 4.2 git_ops.py
- Built on **GitPython**
- `get_introducing_commit(file_path, line_no)`: `git log -L <line>:<file>` blame lookup
- `checkout_new_branch(name, base_branch)`: idempotent; handles stale branch cleanup
- `commit(message)`: local-only
- `push(branch_name)`: non-force push to origin
- `sync_repo(base_branch)`: fetch + fast-forward pull + submodule update
- Branch name enforcement: `^tech-debt/[a-f0-9]{8}$`

### 4.3 cscompile.py
- Wraps **Mobilize.Roslyn.CSCompile.exe** with 300-second timeout
- Parses TAB-separated `AllErrors.txt` (Severity | Code | Description | Project | File | Line | Column)
- Returns `CompileResult` with list of `CompileError` objects
- Priority file: errors in the file being edited are never truncated; non-priority errors capped at 50

### 4.4 ado_mcp.py
- Azure DevOps REST API client using Basic Auth (base64-encoded PAT)
- Creates PRs, retrieves/creates Work Items, links Work Items to PRs via ArtifactLink
- Surfaces detailed ADO error messages from JSON responses

### 4.5 kb_retriever.py
- Reads all `.md` files from `knowledge/` (excluding `INDEX.md`)
- Parses YAML frontmatter + Markdown body into `KBEntry`
- `search(class_id, tags, k=5)`: keyword + class-overlap scoring; returns top-k entries
- Scoring: `class_id match = +1.0`, `each tag overlap = +0.5`

### 4.6 csharp_parser.py (added 2026-04-27)
- **Tree-sitter–backed** C# scope extraction
- `extract_enclosing(file_path, line_no)` → `EnclosingChain | None`
- Finds innermost: namespace → type chain (class/struct/interface) → optional member (method/property/field)
- `to_fqn(chain)` → fully-qualified name string for Clarion origin decoding
- Lazy-loads tree-sitter Parser and Language singletons

### 4.7 clarion_locator.py (added 2026-04-27)
- Maps `ClarionOrigin` structs to actual source files in `elekta-mosaiq-src/`
- **Tier 1:** exact basename match across all `.clw` / `.inc` / `.equ` files (cached per src_root)
- **Tier 2:** `git grep` for declaration keywords (PROCEDURE, CLASS, QUEUE, etc.)
- Returns `list[SourceCandidate]`: each with `tier`, `file_path`, `line_no`, `body` (highest-confidence), `attached_routines`

### 4.8 clarion_reverse/ (subdirectory)
Decodes C# class names and namespaces back to their original Clarion constructs:
- `decoder.py` — maps C# naming patterns → Clarion kind (PROCEDURE, CLASS, FUNCTION, etc.), name, program, member
- `filename.py` — parses Clarion construct info from C# filenames
- `members.py` — member/routine classification
- `models.py` — `ClarionOrigin` dataclass
- `namespace.py` — namespace resolution
- `sanitize.py` — text normalization
- `suffixes.py` — maps C# class suffix patterns to Clarion kinds

---

## 5. Taxonomy (6 v1 classes)

Defined in `src/tech_debt_orch/taxonomy/taxonomy.yaml` (version: 1):

| Class ID | Description | Routing | Automated? |
|---|---|---|---|
| `comment-only-confirm` | Workaround code is already correct; fix is marker replacement only | `CoderConfirm` (deterministic) | Yes — no LLM approval gate |
| `pinvoke-skip` | PInvoke / DllImport / Marshal / Native Interop; owned by another team | `skip` | Yes — heuristic + LLM; terminal |
| `generalizable-pattern` | Deterministic transformation applicable repo-wide (e.g., `.ToStub().Text` → `.Caption`) | `Fixer` | No — human approval |
| `specific-logic-tweak` | Local semantic difference requiring custom logic | `Fixer` | No — human approval |
| `disabled-code` | Workaround disables code (`comment-out`, `if(false)`, early return) | `Fixer` (deep) | No — human approval |
| `unknown` | Classifier could not confidently classify | `Fixer` | No — human approval |

**Learner extensibility:** Learner may propose new classes via `approvals/pending/learning/taxonomy-<slug>.md`; on approval, inserted into `taxonomy.yaml`.

---

## 6. State Schema (SQLite, SQLAlchemy ORM)

**File:** `src/tech_debt_orch/state/models.py`

### Workaround table
| Column | Type | Description |
|---|---|---|
| `id` | str (PK) | SHA1 hash from marker + 3-context-lines |
| `file_path` | str | Absolute path to C# file |
| `line_no` | int | Marker line number |
| `marker_text` | str | Full `// GAP-...` comment |
| `status` | str | Workflow state (see §2.2) |
| `class_id` | str? | Taxonomy class from Classifier |
| `classification_confidence` | float? | 0..1 |
| `context_json` | str? | Serialized `Context` dataclass |
| `mini_context_json` | str? | Lightweight context (experimental) |
| `classification_json` | str? | Serialized `ClassificationResult` |
| `branch_name` | str? | `tech-debt/<8-hex>` |
| `pr_url` | str? | ADO PR URL |
| `pr_id` | int? | ADO PR ID |
| `work_item_id` | int? | ADO Work Item ID |
| `retry_count_fixer` | int | Fixer retry counter (max 2) |
| `retry_count_coder` | int | Coder retry counter (max 2) |
| `last_error` | str? | Error message from failed step |
| `first_seen_at` | str | ISO timestamp |
| `last_seen_at` | str | ISO timestamp (updated each scan) |
| `resolved_at` | str? | ISO timestamp when fixed |

### Run table
| Column | Type | Description |
|---|---|---|
| `id` | str (PK) | Timestamp-based run ID |
| `started_at` | str | ISO timestamp |
| `finished_at` | str? | ISO timestamp |
| `mode` | str | `'batch'` or `'single'` |
| `limit_n` | int? | Batch size limit |
| `workaround_filter` | str? | Optional filter expression |
| `exit_status` | str? | `success` / `failure` |

### WorkaroundRun table (telemetry, composite PK)
| Column | Type | Description |
|---|---|---|
| `run_id` + `workaround_id` + `entered_state` | str (PK) | Composite |
| `exited_state` | str? | |
| `duration_ms` | int? | |
| `tokens_in` | int? | LLM input tokens |
| `tokens_out` | int? | LLM output tokens |
| `usd_cost` | float? | Computed from cost model |

### Approval table
| Column | Type | Description |
|---|---|---|
| `id` | str (PK) | |
| `kind` | str | `'solution'` \| `'learning'` \| `'pr'` |
| `target_id` | str | workaround_id or KB slug |
| `file_path` | str | Relative path in `approvals/` |
| `status` | str | `'pending'` \| `'approved'` \| `'rejected'` |
| `created_at` | str | ISO timestamp |
| `decided_at` | str? | ISO timestamp |

---

## 7. Configuration

**File:** `src/tech_debt_orch/config.py`; runtime config from `config.yaml` + environment variables.

### Environment variables (EnvConfig)
| Variable | Purpose |
|---|---|
| `ANTHROPIC_API_KEY` | Claude API authentication |
| `ADO_PAT` | Azure DevOps Personal Access Token |
| `ADO_ORG_URL` | ADO organization URL |
| `ADO_PBI_AREA_PATH` | Area path for newly created Product Backlog Items |

### config.yaml structure (AppConfig)
| Section | Key fields |
|---|---|
| `workspace` | `clarion_csharp_path`, `legacy_src_path`, `solution_file`, `cscompile_exe`, `cscompile_output_dir` |
| `ado` | `project`, `repository`, `target_branch`, `pbi_area_path` |
| `models.reasoning` | `model`, `max_tokens` — for Fixer, Verifier, Learner |
| `models.coding` | `model`, `max_tokens` — for Classifier, Coder |
| `state` | `db_path` (default: `db/state.db`) |
| `retries` | `fixer_max` (default 2), `coder_max` (default 2) |
| `batch` | `default_limit` (default 10) |
| `classifier` | `pinvoke_heuristic_regex` |
| `learner` | `novelty_threshold` (default 0.4) |
| `markers` | `confirm_label` (e.g. `GAP-NOTE esolano`), `operator` (fallback userid) |
| `cost_model` | Input/output cost per token for each model tier |
| `observability` | `redact_code_in_events` |

**Validation:** config loader detects unfilled `<placeholder>` values and raises `ValueError`.

---

## 8. Prompts

All prompts live as standalone `.md` files under `src/tech_debt_orch/prompts/`. They are never inlined in Python.

| File | Used by | Purpose |
|---|---|---|
| `classifier.md` | Classifier | Assign taxonomy class; output `{class_id, confidence, rationale, tags}` |
| `fixer.md` | Fixer | Generate ProposedSolution; Before/After code pairs; retry handling |
| `coder.md` | Coder | Step-by-step: checkout → read → replace → compile → commit |
| `verifier.md` | Verifier | Structural diff check; output `{ok, issues}` |
| `learner.md` | Learner | Draft KB entry if pattern is novel; novelty scoring instructions |
| `context_builder.md` | (unused in v1) | One-paragraph context summary from git diff |

---

## 9. Knowledge Base

- **Location:** `tech-debt-orch/knowledge/`
- **Format:** `.md` files with YAML frontmatter (`slug`, `class`, `tags`, `added`, `source_workaround`) + body
- **Index:** `knowledge/INDEX.md` — auto-rebuilt on KB changes
- **Seeded v1 entries (4):**
  - `stub-replacement-tostub-text.md` — `.ToStub().Text` → `.Caption`
  - `stub-replacement-tostub-visible.md` — `.ToStub().Visible` replacement
  - `for-switch-break-flag.md` — `for` + `switch` + `break` flag pattern
  - `disabled-code-root-cause-process.md` — how to root-cause disabled code

---

## 10. CLI Reference

Entry: `python orchestrator.py <command>`

| Command | Description |
|---|---|
| `discover` | Scan ClarionCSharp; update state.db |
| `context <wid>` | Build context for one workaround |
| `classify <wid>` | Run Classifier on one workaround |
| `fix <wid>` | Run Fixer (optionally `--mini` for mini_context) |
| `code <wid>` | Run Coder (local only; no push/PR) |
| `verify <wid>` | Run Verifier |
| `publish <wid>` | Run Publisher (`--dry-ado` to stub remote calls) |
| `learn <wid>` | Run Learner (treats PR as if merged) |
| `run [--limit N] [--workaround-id ID] [--dry-run]` | Full pipeline batch or single |
| `approve <id> --kind solution\|learning\|pr` | Move pending item to approved/ |
| `reject <id> --kind ... --reason "..."` | Move pending item to rejected/ |
| `reset <wid>` | Return workaround to `discovered`; clean approval files |
| `status` | Print workaround counts by status |
| `resume [--run-id ID]` | Resume incomplete run |

---

## 11. Writable Scope at Runtime

| Path | Writeable by |
|---|---|
| `elekta-mosaiq-target\ClarionCSharp\` | Coder agent + CoderConfirm (enforced by filesystem tool) |
| `tech-debt-orch\approvals\` | Fixer, CoderConfirm, Learner, CLI approve/reject commands |
| `tech-debt-orch\knowledge\` | CLI approve command (Learner entries) |
| `tech-debt-orch\runs\<ts>\` | Workflow (events.jsonl, summary.md, costs.json) |
| `tech-debt-orch\db\state.db` | All agents (via SQLAlchemy session) |

`elekta-mosaiq-src/` (legacy Clarion source) is **read-only** (used only for context lookup).

---

## 12. Human Approval Gates (v1)

Three mandatory gates; only `comment-only-confirm` auto-approves:

| Gate | Trigger | What human reviews |
|---|---|---|
| **Solution approval** | Fixer output to `approvals/pending/solution/<wid>.md` | Proposed Before/After code change; rationale; PR title |
| **Learning approval** | Learner output to `approvals/pending/learning/<slug>.md` | KB entry body; novelty assessment |
| **PR merge** | Publisher opens PR in ADO | Actual code diff; linked Work Item |
