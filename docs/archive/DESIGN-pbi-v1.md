# PBI Agent — Design Document

**Status**: Draft for implementation
**Target consumer**: Claude Code

This document specifies the design of an AI-powered agent that reports Product Backlog Items (PBIs) to Azure DevOps. It captures decisions made during the design phase and is the authoritative reference for implementation. Implementation-level concerns (project layout, dependency versions, test strategy) belong in a separate implementation plan document.

---

## 1. Overview

### 1.1 Purpose

The agent takes a freeform description of a software issue — provided via chat, a markdown file, or a directory of files — and produces a well-formed PBI in an Azure DevOps project. Before creating a new PBI, it searches existing work items for semantic duplicates and either appends new information to an existing PBI or surfaces weak matches alongside a newly created one.

### 1.2 Glossary

- **PBI** — Product Backlog Item, a work item type in Azure DevOps.
- **ADO** — Azure DevOps.
- **WIQL** — Work Item Query Language, Azure DevOps's SQL-like query language.
- **PAT** — Personal Access Token, the credential format used to authenticate against ADO.
- **MCP** — Model Context Protocol, the protocol used to expose tools to Claude clients.
- **Embedding** — A vector representation of text used for semantic similarity comparison.
- **Novelty judge** — An LLM call that determines whether new content adds information not present in an existing PBI.

---

## 2. Goals & Non-goals

### 2.1 Goals

- Convert a freeform issue description (chat or file/directory input) into a well-formed PBI in a configurable Azure DevOps project.
- Refuse to submit when required fields cannot be inferred from input; ask the user, accumulate answers, then submit (strict validation mode).
- Search existing work items semantically before creating; if a strong match is found and the new report contains new information, append to the Discussion section of the existing PBI instead of creating a duplicate.
- Surface weak matches to the user while still creating a new PBI.
- Return a structured report describing the action taken (created, appended, or no-op) including the work item URL.
- Expose functionality through two equivalent entry points: an MCP server (callable from Claude apps) and a thin CLI wrapper, both backed by a shared core library.

### 2.2 Non-goals (v1)

- Only the `Product Backlog Item` work item type is supported. No `Task`, `Bug` (as a separate type), or `Feature` creation.
- Only one Azure DevOps organization and project per agent invocation. Multi-tenant support is out of scope.
- No editing of existing PBIs beyond appending to the Discussion section.
- No automatic assignment of work items, no priority setting, no sprint placement beyond defaults.
- No persistent embedding cache. Each duplicate search re-embeds candidates fresh from ADO. Caching is documented in §9.4 as a future enhancement.
- No OCR of screenshots. Images are attached as-is.

---

## 3. Architecture

### 3.1 Layered structure

```
┌─────────────────┐   ┌─────────────────┐
│  MCP server     │   │  CLI wrapper    │
│  (stdio/http)   │   │  (argparse)     │
└────────┬────────┘   └────────┬────────┘
         │                     │
         └──────────┬──────────┘
                    ▼
         ┌────────────────────┐
         │   Core library     │
         │  ─ config loader   │
         │  ─ input parser    │
         │  ─ field extractor │  (LLM)
         │  ─ output linter   │  (deterministic)
         │  ─ validator       │
         │  ─ dup detector    │  (lexical + semantic)
         │  ─ novelty judge   │  (LLM)
         │  ─ ADO client      │
         │  ─ telemetry       │  (side channel, JSONL)
         └─────────┬──────────┘
                   ▼
       ┌───────────┼───────────┐
       ▼           ▼           ▼
   Azure DevOps  Embedding   Claude
    REST API     provider     LLM
```

The core library is the single source of truth for all business logic. The MCP server and CLI wrapper are protocol adapters: they translate inputs into core calls and format outputs for their respective consumers.

### 3.2 Technology choice

**Language**: Python. Rationale: mature MCP SDK, well-supported `sentence-transformers` library for local embeddings, straightforward ADO REST integration via `requests` or `httpx`, and Claude Code handles Python projects fluently.

### 3.3 External dependencies (design-level)

| Dependency | Purpose |
|---|---|
| `mcp` (Python SDK) | MCP server implementation |
| `httpx` or `requests` | Azure DevOps REST API client |
| `sentence-transformers` | Local embedding provider (default) |
| `anthropic` | LLM calls for field extraction and novelty judging |
| `tomllib` (stdlib) | Configuration file parsing |
| `pydantic` | Data model validation |

Concrete versions are decided at implementation time and recorded in the implementation plan.

### 3.4 Prompt management

All LLM prompts — field extraction, description-quality check, novelty judge, and any future LLM calls — live as standalone `.md` files in a versioned `prompts/` directory rather than as inline Python strings. Each prompt file has:

- A short header noting which call site uses it and what structured output the call expects back.
- The full prompt body, including the JSON schema of the expected response.

Rationale: prompts are reviewable in code review, swappable per environment (e.g. an experimental variant during threshold tuning), and editable without code changes. Inline prompts in Python source make all of those harder, and create a temptation to add no-context `+` string concatenation that's easy to break.

The implementation plan specifies the file layout and loader.

---

## 4. Configuration

### 4.1 Lookup order

The agent loads configuration from the first file found in this order:

1. Path passed via `--config` CLI flag (or `config_path` MCP argument)
2. `./pbi-agent.toml` in the current working directory
3. `~/.config/pbi-agent/config.toml`

If no file is found and required fields are missing from invocation arguments, the agent fails at startup with a clear error.

### 4.2 Schema

```toml
[azure_devops]
org_url        = "https://dev.azure.com/wearegap"
project        = "WebMAP - Elekta - MosaiQ"
pat_env_var    = "ADO_PAT"          # PAT is read from this env var; never stored in the file

[defaults]
area_path      = 'WebMAP - Elekta - MosaiQ\Testing Backlog Orchestrator'
iteration_path = 'WebMAP - Elekta - MosaiQ'
# Work items to link the new PBI to. Optional. Each entry is { id, relation }.
# `relation` is a friendly alias (table below) or a raw ADO link reference name;
# defaults to "related". The compact inline form below is equivalent to repeated
# [[defaults.relations]] table blocks.
relations      = [{ id = 786022, relation = "parent" }]

[title]
prepend             = "[Elekta-Mosaiq]"  # always prepended to user-supplied title
require_subtype_tag = true               # if true, validator requires a second [Tag] after prepend

[duplicate_detection]
mode                   = "semantic"   # "semantic" | "lexical" — NOTE: not yet honored; both the
                                      #   lexical (WIQL) and semantic (embedding) stages always run
strong_match_threshold = 0.85
weak_match_threshold   = 0.65
search_scope           = "area_path"  # "area_path" | "project"
max_candidates         = 50

[embedding]
provider        = "local"             # "local" | "voyage" | "openai"
model           = "all-MiniLM-L6-v2"  # model identifier specific to provider
api_key_env_var = ""                  # required only for cloud providers

[llm]
extractor_model           = "claude-sonnet-4-6"   # heavy field extraction from freeform input
description_quality_model = "claude-sonnet-4-6"   # small structured judgment on description completeness
novelty_judge_model       = "claude-sonnet-4-6"   # small structured judgment on whether new info exists
api_key_env_var           = "ANTHROPIC_API_KEY"

[retry]
extraction_max_attempts = 2           # 1 initial + 1 re-extraction with feedback; shared by linter and validator

[telemetry]
path = ""                             # empty = use default (~/.local/state/pbi-agent/telemetry/YYYY-MM.jsonl); explicit path overrides
enabled = true                        # false disables telemetry recording entirely

[extraction]
infer_tags = false                    # if true, the LLM infers tags from input content; false = only explicit tags
```

Relation aliases (`relation` field of each `relations` entry) resolve to ADO link type reference names:

| Alias | ADO reference name |
| --- | --- |
| `parent` | `System.LinkTypes.Hierarchy-Reverse` |
| `child` | `System.LinkTypes.Hierarchy-Forward` |
| `related` (default) | `System.LinkTypes.Related` |
| `predecessor` | `System.LinkTypes.Dependency-Reverse` |
| `successor` | `System.LinkTypes.Dependency-Forward` |
| `duplicate` | `System.LinkTypes.Duplicate-Forward` |
| `duplicate-of` | `System.LinkTypes.Duplicate-Reverse` |
| `tests` | `Microsoft.VSTS.Common.TestedBy-Reverse` |
| `tested-by` | `Microsoft.VSTS.Common.TestedBy-Forward` |
| `affects` | `Microsoft.VSTS.Common.Affects-Forward` |
| `affected-by` | `Microsoft.VSTS.Common.Affects-Reverse` |

Any value not in the table passes through unchanged, so a raw reference name (e.g. `System.LinkTypes.Related`) is accepted directly. Relation targets are not pre-validated — ADO rejects invalid links at create time.

### 4.3 Precedence

For any individual field, the effective value follows:

```
CLI flag / MCP tool argument
    > config file
    > prompt the user (strict mode)
```

> **Partially implemented.** Relations are overridable per invocation; other fields are not yet. The CLI exposes `--relations`, and the MCP `pbi_draft` `overrides` argument is now honored by `core.draft()` for its `relations` key. Still pending: field-override flags for area path / iteration / parent (`--area-path`, `--parent`) and their `overrides` keys — for those fields the effective value remains the config-file value (or, in strict mode, a prompt). Tracked in `BACKLOG.md`.

Relations override (implemented):

- CLI: `pbi-report ./issue.md --relations 'parent:760879,affects:772322'` — comma-separated `<relation>:<id>` pairs (a bare `<id>` defaults to `related`). The flag *replaces* `[defaults].relations` for that run; `--relations ''` creates the PBI with no links.
- MCP: `pbi_draft(input, overrides={"relations": [{"id": 760879, "relation": "parent"}]})`.

Example (intended, not yet built): `pbi-report ./issue.md --area-path 'Some\Other\Path' --parent 999999` would override the configured area path and parent for that invocation only.

---

## 5. Interaction Modes

### 5.1 Mode A — Chat (MCP)

The MCP server exposes three tools (full contracts in §8.1):

- `pbi_draft(input, attachments=[], overrides={})` — parses input, returns either a structured draft or a list of missing fields with prompts.
- `pbi_submit(draft)` — validates a finalized draft, runs duplicate search, then either creates or updates a PBI. Returns a structured result.
- `pbi_search(query, scope=null)` — standalone duplicate search; returns candidates with similarity scores without committing to any action.

The validation loop is driven by the client (Claude). The server is stateless: every call carries the full draft state.

### 5.2 Mode B — CLI

```
pbi-report ./issue.md              # one file → one PBI
pbi-report ./issue-folder/         # one folder → one PBI
pbi-report --batch ./issues/       # folder of folders → many PBIs
pbi-report --dry-run ./issue.md    # show draft, do not submit
pbi-report --non-interactive ./issue.md   # fail on missing fields rather than prompt
pbi-report --json ./issue.md       # emit raw JSON result for scripting
pbi-report --search ./notes.md     # find related existing PBIs (no PBI created)
pbi-report --search ./issue-dir/   # same, from a directory
pbi-report --search "login 500"    # same, from an inline text query
```

`--search` is a read-only mode: no LLM extraction, no ADO writes. It calls `core.search()` directly, which uses the same WIQL + semantic embedding pipeline as duplicate detection but with a lower similarity floor (0.3 vs 0.65) to surface borderline matches useful for exploration. Output: ranked table of candidates to stdout; `--json` emits `{"status": "search_results", "query": "...", "candidates": [...]}`. Mutually exclusive with `--dry-run`, `--batch`, and `--non-interactive`.

In interactive mode, the CLI prints `missing[].prompt` to stdout and reads answers from stdin. In `--non-interactive` mode, the CLI exits non-zero with the structured error JSON.

### 5.3 Input parsing (freeform directory)

No required filenames. The parser walks the provided directory recursively and classifies each file by extension and content:

| Extension / pattern | Treated as |
|---|---|
| `.md`, `.txt`, no extension | Text content — passed to the extractor LLM as candidate description / criteria material |
| `.png`, `.jpg`, `.gif`, `.webp` | Image attachment — embedded in Description via attachment URL |
| `.log`, files matching log patterns | Supporting evidence — appended to Description as fenced code blocks |
| `.cs`, `.py`, `.js`, `.ts`, `.cpp`, etc. | Code context — embedded as fenced code blocks with language hint |
| `.json`, `.xml`, `.yaml`, `.yml` | Structured data — embedded as code blocks |
| `.pdf`, `.docx` | Attached to PBI as-is |
| Other binary types | Attached to PBI as-is |

When multiple text files exist, the extractor LLM receives all of them in a single prompt and decides which is the primary narrative and which are supplementary. No `description.md must exist` requirement.

For **batch mode** (`--batch`), every immediate subdirectory is treated as its own PBI input. A flat directory of `.md` files in batch mode means one PBI per file.

---

## 6. PBI Schema

| Field | Required | Source / default | Notes |
|---|---|---|---|
| `title` | ✓ | LLM-extracted | After applying `[title].prepend`, must follow `[Prepend][SubType] short description` when `require_subtype_tag = true` |
| `area_path` | ✓ | Config default, overridable per invocation | Must resolve to a valid area in the project |
| `iteration_path` | ✓ | Config default, overridable per invocation | Must resolve to a valid iteration in the project |
| `description` | ✓ | LLM-extracted from input + embedded attachments | Rich text/HTML; images referenced by attachment URL. Opens with a short plain-language section — one `<h3>In plain terms</h3>` heading plus a single 2–4 sentence `<p>`, no code identifiers and no `file:line` — which introduces, and never replaces, the faithful conversion of the input narrative that follows |
| `acceptance_criteria` | ✓ | LLM-extracted | Bullet list, minimum 1 item, each ≥ 5 words |
| `tags` | ✗ | LLM-suggested from input content | Semicolon-separated in ADO; alphanumeric + spaces, ≤ 40 chars each |
| `relations` | ✗ | Config default or per-invocation override | List of `{ id, relation }` links to other work items; `relation` is a friendly alias (§4.2) or raw ADO link reference name, defaulting to `related`. Not pre-validated |
| `effort` | ✗ | Not set at report time | Filled by team during refinement |
| `state` | (auto) | `New` on create | Not user-provided |
| `reason` | (auto) | `New` on create | Not user-provided |

---

## 7. Output Linting & Validation

Two sequential checks run between field extraction and submission: the **output linter** (§7.1) catches LLM artefacts and obvious garbage in the extracted draft before semantic validation runs; the **validator** (§7.2–7.4) then enforces field-level rules.

### 7.1 Output linter

A pre-validation pass that scans the LLM's extracted output for known failure modes and rejects them before they reach the validator. The linter exists because LLM extractors occasionally produce text that *looks* well-formed to a field-rule validator but is obvious garbage to a human reviewer — and the field validator wastes its (more expensive, sometimes LLM-backed) work asking semantic questions about content that should have been thrown out on sight.

Rules are a deterministic deny-list. A linter failure means the draft is rejected and the agent re-extracts with the findings injected as feedback:

| Rule | Example trigger | Field(s) checked |
|---|---|---|
| No literal placeholder strings | Title contains `[Prepend]` instead of the configured prepend value | title |
| No model apologies / refusals | "I cannot complete this request" / "As an AI…" / "I don't have enough information…" | description, acceptance_criteria, title |
| No bare `TODO` / `FIXME` / `XXX` placeholders | An acceptance criterion is literally `- TODO` | acceptance_criteria, description |
| No empty or whitespace-only required fields after extraction | Description is `\n  \n` | title, description, acceptance_criteria |
| No prompt-leakage markers | Output contains `</prompt>`, `JSON schema:`, `Here is the JSON:`, code fences around the entire output | all |
| No duplicated criteria | Two byte-identical bullets in `acceptance_criteria` | acceptance_criteria |
| No control characters or replacement glyphs | Output contains `\ufffd`, raw `\x00`, etc. | all |

The linter's output shape mirrors the validator's:

```python
@dataclass
class LinterFinding:
    field: str
    rule: str             # which deny-list rule triggered
    snippet: str          # short excerpt of the offending content

@dataclass
class LinterResult:
    ok: bool
    findings: list[LinterFinding]
```

When `ok == False`, the agent re-runs the extractor with the linter findings folded into the prompt as feedback (the extractor is told *what* was wrong, not just *that* something was wrong). Re-extraction is capped at the budget configured under `[retry].extraction_max_attempts` (default: 2 total attempts — one initial extraction plus one retry). This budget is shared with the validator (§7.4): a linter rejection followed by a validator rejection on the retry exhausts the budget. On exhaustion the agent surfaces the findings to the user and stops without contacting ADO.

The linter is deterministic — no LLM call, no embeddings — and the rules are tuned to be high-precision (rejects only obvious problems) so the cost of a re-extraction round-trip is paid only when justified. If a rule starts producing false positives in practice, it is tightened or removed; tightening rules is preferred over loosening the linter as a whole.

### 7.2 Field validation rules

Each field has a check; failures produce structured errors the caller surfaces to the user.

| Field | Check | Prompt on failure |
|---|---|---|
| `title` | After prepend applied: 10–255 chars total; if `require_subtype_tag = true`, contains a second `[Tag]` after the prepend; remaining text after tags is non-empty | "Short title needed. If you want a sub-type tag like `[Zero Stubs]`, include it." |
| `description` | Non-empty; ≥ 50 chars; opens with a plain-language "In plain terms" section (deterministic, **warning only**); LLM-judged for whether it covers *what is broken*, *where*, and *expected vs. actual* | "The description doesn't cover [missing aspect]. Can you describe [specific question]?" |
| `acceptance_criteria` | ≥ 1 bullet; each ≥ 5 words | "What needs to be true for this to be considered done? List one or more criteria." |
| `area_path` | Resolves via ADO API to a valid area in the project | "Area path `X` doesn't exist. Closest matches: `Y`, `Z`." |
| `iteration_path` | Resolves via ADO API to a valid iteration in the project | Same pattern. |
| `relations` | Not pre-validated; ADO rejects invalid link targets/types at create time | — |
| `tags` | Optional; if provided, each is alphanumeric + spaces, ≤ 40 chars | "Tag `X` is too long or has invalid characters." |

**Plain-terms opener (non-blocking).** The extractor prompts require every description to open with a short plain-language `In plain terms` section: one `<h3>` heading plus a single 2–4 sentence paragraph saying what goes wrong from the user's point of view and what is causing it underneath, with no code identifiers and no `file:line`. When the input already carries such a section — reports written by the sibling `analyze-issue` skill open with `## 0. In plain terms` — the extractor carries that one over rather than emitting a second.

The validator checks only that the section is *present*, deterministically and with no LLM call: the phrase is matched against the first 400 characters of the tag-stripped description, so any reasonable heading variant satisfies it (`<h2>`/`<h3>`/`<strong>`, a wrapping `<p>`, a `0.` prefix, a trailing colon, any casing, leading whitespace). A miss produces a `warnings` entry, never an `errors` entry: it does not block submission and does not consume the shared re-extraction budget (§7.1) — losing a fully-evidenced PBI over a missing intro paragraph would be a bad trade. It lives in the validator rather than the linter precisely because the linter has no non-blocking severity (every finding there forces a re-extraction), and the opener is a presentation convention, not garbage output. Judging whether the paragraph is genuinely free of jargon is deliberately out of scope and is *not* folded into the description-quality check (§7.3), which is blocking.

### 7.3 Description quality check

The description-quality check is an LLM call, not a deterministic heuristic. The LLM receives the extracted description and returns a structured judgment:

```json
{
  "covers_what": true,
  "covers_where": true,
  "covers_expected_vs_actual": false,
  "missing_aspects": ["expected behavior"],
  "suggested_prompt": "What should happen instead when the dashboard runs?"
}
```

If any required aspect is missing, the validator emits an error using `suggested_prompt`.

### 7.4 Validator output shape

```python
@dataclass
class FieldError:
    field: str
    message: str
    suggestion: str | None = None

@dataclass
class ValidationResult:
    ok: bool
    errors: list[FieldError]    # blocking
    warnings: list[FieldError]  # non-blocking
```

Strict mode means `ok == False` if any `errors` exist; the agent loops back to ask for fixes. Warnings do not block submission.

**Strict mode is always on.** There is no configuration toggle to disable it. The v1 design treats "submit anyway" as out of scope; if the validator can't be satisfied, the answer is always to ask the user for more information, not to relax the rules.

When validation fails on an LLM-judged check (e.g. description quality, §7.3), the agent first attempts re-extraction with the validator's findings injected into the extractor prompt — using the same retry budget shared with the linter (§7.1). User-facing prompts are emitted only after the retry budget is exhausted. Field rules that depend on user input (e.g. missing `area_path` in config) skip re-extraction and prompt the user immediately.

---

## 8. Conversation Protocol

### 8.1 MCP tool contracts

All three tools are stateless. The client carries draft state across turns.

**`pbi_draft`** — input parsing, extraction, and validation pass.

```
Input:
  input: string | path        # freeform text, or path to file/directory
  attachments: list[path]     # additional files to attach (optional)
  overrides: dict             # per-invocation field overrides (optional) — NOTE: accepted but
                              #   not yet applied by core.draft(); see §4.3 and BACKLOG.md

Output: DraftResponse (see §8.2)
```

**`pbi_submit`** — duplicate check, then create or append.

```
Input:
  draft: Draft                # the validated draft from a previous pbi_draft call

Output: SubmitResponse (see §8.3)
```

**`pbi_search`** — standalone duplicate search, no side effects.

```
Input:
  query: string               # text to search against (title + description style)
  scope: "area_path" | "project" | null    # overrides config default

Output: SearchResponse (see §8.4)
```

### 8.2 DraftResponse

```json
{
  "status": "needs_info | ready",
  "draft": {
    "title": "[Elekta-Mosaiq][Zero Stubs] ...",
    "description": "...",
    "acceptance_criteria": ["..."],
    "area_path": "...",
    "iteration_path": "...",
    "relations": [{ "id": 786022, "relation": "parent" }],
    "tags": ["Zero Stubs"],
    "attachments": ["path1.png", "path2.txt"]
  },
  "missing": [
    {
      "field": "acceptance_criteria",
      "reason": "no criteria found in input",
      "prompt": "What needs to be true for this PBI to be considered done?"
    }
  ],
  "warnings": [
    {
      "field": "description",
      "reason": "describes the symptom but not the expected behavior",
      "prompt": "What should happen instead when the dashboard runs?"
    }
  ]
}
```

When `status == "needs_info"`, the client reads `missing[].prompt`, asks the user, then calls `pbi_draft` again with the user's answers folded into `input`. The draft accumulates across turns.

When `status == "ready"`, the client renders a preview to the user and asks for confirmation before calling `pbi_submit`.

### 8.3 SubmitResponse

One of three shapes depending on duplicate-detection outcome:

```json
{
  "status": "created",
  "pbi_id": 791987,
  "url": "https://dev.azure.com/wearegap/.../_workitems/edit/791987",
  "title": "[Elekta-Mosaiq][Zero Stubs] ...",
  "weak_matches": [
    {"id": 787869, "title": "...", "similarity": 0.72, "url": "..."}
  ]
}
```

```json
{
  "status": "duplicate_appended",
  "pbi_id": 787869,
  "url": "...",
  "similarity": 0.91,
  "comment_added": "New occurrence reported on 2026-05-25: also crashes when..."
}
```

```json
{
  "status": "duplicate_no_new_info",
  "pbi_id": 787869,
  "url": "...",
  "similarity": 0.93,
  "reason": "All information in the new report is already documented in the existing PBI."
}
```

### 8.4 SearchResponse

```json
{
  "query": "...",
  "candidates": [
    {"id": 787869, "title": "...", "similarity": 0.91, "url": "..."},
    {"id": 776543, "title": "...", "similarity": 0.74, "url": "..."}
  ]
}
```

### 8.5 Preview step

Between `pbi_draft` returning `ready` and `pbi_submit` being called, the user always sees a rendered preview of the PBI as it will appear in ADO. This is a hard rule, not a flag. Implementations must not allow a path that bypasses preview.

### 8.6 Cancel

At any prompt the user can cancel (chat: say "cancel"; CLI: SIGINT). The draft is discarded. Nothing is sent to ADO until `pbi_submit` is explicitly called.

---

## 9. Duplicate Detection

### 9.1 Flow

```
new draft
    │
    ▼
┌─────────────────────────────────────────┐
│ Stage 1: Lexical pre-filter (ADO WIQL)  │
│ - same area_path (or project, by cfg)   │
│ - keyword match on title + description  │
│ - returns top max_candidates IDs        │
└────────────────┬────────────────────────┘
                 ▼
┌─────────────────────────────────────────┐
│ Stage 2: Embed + cosine similarity      │
│ - embed new draft (title + description) │
│ - embed each candidate                  │
│ - rank by similarity score              │
└────────────────┬────────────────────────┘
                 ▼
         ┌───────┴────────┬─────────────────────┐
         ▼                ▼                     ▼
   score ≥ 0.85    0.65 ≤ score < 0.85    score < 0.65
         │                │                     │
         ▼                ▼                     ▼
   ┌──────────┐    ┌──────────────┐      ┌──────────┐
   │ Stage 3a │    │ Create new   │      │  Create  │
   │ Novelty  │    │ AND report   │      │   new    │
   │  judge   │    │ weak matches │      │   PBI    │
   │  (LLM)   │    │ to user      │      └──────────┘
   └────┬─────┘    └──────────────┘
        │
   ┌────┴────┐
   ▼         ▼
 new info  no new
   │       info
   ▼         ▼
 append    no-op
 to disc.  (report
           only)
```

### 9.2 Embedding provider

**Default: local** via `sentence-transformers` with model `all-MiniLM-L6-v2` (or similar lightweight model). The model is downloaded on first run (~100MB) and cached in the user's home directory. No data leaves the user's machine.

**Alternative providers** (Voyage, OpenAI) are supported via the `[embedding]` config section.

> ⚠️ **Privacy warning**: When using a cloud embedding provider (Voyage, OpenAI), PBI titles and descriptions are sent to a third-party API for embedding. These may contain confidential product details, customer references, or proprietary code. Cloud providers should only be enabled when this is acceptable under the organization's data handling policy. The default `local` provider avoids this concern entirely.

The provider abstraction is a single interface:

```python
class EmbeddingProvider(Protocol):
    def embed(self, texts: list[str]) -> list[list[float]]: ...
```

Implementations: `LocalEmbedding`, `VoyageEmbedding`, `OpenAIEmbedding`.

### 9.3 Novelty judge

When a strong match is found (similarity ≥ 0.85), the novelty judge determines whether the new report adds information not already in the existing PBI. It is an LLM call with this contract:

```
Input:
  existing_pbi: { title, description, discussion_thread }
  new_report:   { title, description }

Output:
  { adds_new_info: bool, new_info_summary: string | null }
```

If `adds_new_info == true`, the agent appends `new_info_summary` to the existing PBI's Discussion section (`System.History` field) and returns `duplicate_appended`. Otherwise it returns `duplicate_no_new_info`.

### 9.4 Caching (documented, not implemented in v1)

Without caching, every duplicate-detection run re-embeds all candidates returned from the lexical pre-filter. This is slower than necessary but eliminates a moving part.

Future versions may add a local cache. The recommended approach:

- **SQLite cache** keyed by `(work_item_id, last_modified_date)`, storing the embedding as a BLOB.
- On each duplicate search, look up candidate IDs in the cache; embed only the ones missing or stale.
- Stale = cached `last_modified_date` differs from ADO's current `System.ChangedDate`.

A sidecar background indexer (continuously syncing all PBIs in scope) is a heavier alternative and not recommended for v1.

---

## 10. Azure DevOps Integration

### 10.1 Authentication

Personal Access Token (PAT) with `Work Items (read & write)` scope. Sent as HTTP Basic auth: empty username, PAT as password, base64-encoded. PAT is read from the environment variable named in `[azure_devops].pat_env_var` (default `ADO_PAT`). Never read from a file, never logged.

Step-by-step instructions for creating the token in the Azure DevOps UI are in the README, "Configuring the Azure DevOps PAT" section.

### 10.2 API version

`7.1` on every endpoint.

### 10.3 Endpoints

Let `{base} = {org_url}/{project}` from configuration.

| Operation | Method + path |
|---|---|
| Search candidates (lexical pre-filter) | `POST {base}/_apis/wit/wiql?api-version=7.1` with a WIQL query |
| Fetch work item batch | `GET {base}/_apis/wit/workitems?ids=1,2,3&$expand=all&api-version=7.1` |
| Validate area path | `GET {base}/_apis/wit/classificationnodes/Areas/...?api-version=7.1` |
| Validate iteration path | `GET {base}/_apis/wit/classificationnodes/Iterations/...?api-version=7.1` |
| Upload attachment | `POST {base}/_apis/wit/attachments?fileName=...&api-version=7.1` (binary body); returns attachment URL |
| Create PBI | `POST {base}/_apis/wit/workitems/$Product%20Backlog%20Item?api-version=7.1` (Content-Type: `application/json-patch+json`) |
| Append to Discussion | `PATCH {base}/_apis/wit/workitems/{id}?api-version=7.1` setting `System.History` |

### 10.4 WIQL query template (lexical pre-filter)

```sql
SELECT [System.Id], [System.Title]
FROM WorkItems
WHERE [System.TeamProject] = @project
  AND [System.WorkItemType] = 'Product Backlog Item'
  AND [System.AreaPath] UNDER '<area_path or project>'
  AND (
    [System.Title] CONTAINS '<keyword1>'
    OR [System.Title] CONTAINS '<keyword2>'
    OR [System.Description] CONTAINS '<keyword1>'
  )
ORDER BY [System.ChangedDate] DESC
```

Keywords are extracted from the new draft's title and description (top 5–10 distinctive terms after stopword removal). Result is truncated to `[duplicate_detection].max_candidates`.

### 10.5 Create body (JSON patch)

```json
[
  {"op": "add", "path": "/fields/System.Title", "value": "[Elekta-Mosaiq][Zero Stubs] ..."},
  {"op": "add", "path": "/fields/System.Description", "value": "<html with embedded attachment URLs>"},
  {"op": "add", "path": "/fields/Microsoft.VSTS.Common.AcceptanceCriteria", "value": "<ul><li>...</li></ul>"},
  {"op": "add", "path": "/fields/System.AreaPath", "value": "..."},
  {"op": "add", "path": "/fields/System.IterationPath", "value": "..."},
  {"op": "add", "path": "/fields/System.Tags", "value": "Zero Stubs; Dashboard"},
  {"op": "add", "path": "/relations/-", "value": {
    "rel": "System.LinkTypes.Hierarchy-Reverse",
    "url": "{org_url}/_apis/wit/workItems/786022"
  }}
]
```

One `/relations/-` op is emitted per entry in the draft's `relations` list, with `rel` set to the resolved link reference name (alias table in §4.2). The example above shows a single `parent` relation.

### 10.6 Append-to-Discussion body

```json
[
  {"op": "add", "path": "/fields/System.History", "value": "Additional info from new report: ..."}
]
```

### 10.7 Attachment upload flow

1. `POST {base}/_apis/wit/attachments?fileName=<name>&api-version=7.1` with binary body.
2. Response includes the attachment URL.
3. Reference the URL in the description HTML: `<img src="<attachment_url>" />` or as a markdown link.

### 10.8 Error handling

| Status | Cause | Agent behavior |
|---|---|---|
| 401 | Bad or expired PAT | Fail loud: "PAT is invalid. Set `<pat_env_var>` and rerun." |
| 403 | PAT lacks Work Items scope | Fail loud with reference to required scope |
| 404 (area/iteration) | Path doesn't exist in project | Surface as validation error with fuzzy suggestions from the classification tree |
| 404 (relation target) | A `relations[].id` doesn't exist | Not pre-validated; surfaces from the create call as an ADO API error |
| 429 | Rate limited | Exponential backoff respecting `Retry-After` header; max 3 retries |
| 5xx | ADO server issue | Retry twice with backoff, then fail with response body included in error |

---

## 11. Output Report

After `pbi_submit` completes, the response shapes defined in §8.3 are returned. Surface behavior per mode:

- **MCP / chat mode**: Claude renders the response as natural language with the URL as a clickable link.
- **CLI default**: Terminal prints a colored summary block:
  ```
  ✓ Created PBI #791987
    https://dev.azure.com/.../_workitems/edit/791987
    Title: [Elekta-Mosaiq][Zero Stubs] ...

    Weak matches surfaced (not duplicates):
      - #787869 (72%) https://...
  ```
- **CLI `--json` mode**: Emits the raw JSON response to stdout, no other output. Suitable for piping.

### 11.1 Batch mode reporting

In batch mode, the agent processes items sequentially and accumulates per-item results. Partial failures do not abort the batch. The final report is a table whose leftmost column is the **source subdirectory**, so every row is traceable back to its input:

```
Source                        Outcome      PBI ID      Title
----------------------------  -----------  ----------  --------------------------------------------------
issue-1                       created      #791987     [Elekta-Mosaiq] [Bug] …
issue-2                       appended     #787869     [Elekta-Mosaiq] [Bug] …
issue-3                       no-op        #787869     [Elekta-Mosaiq] [Bug] …
issue-5                       failed       —           description missing
----------------------------  -----------  ----------  --------------------------------------------------
4 processed — 1 created, 1 appended, 1 no-op, 1 failed
```

In `--json` batch mode, the output is an array of per-item SubmitResponse objects (or error objects).

### 11.1.1 Persisted report file

In addition to the terminal output, both single and batch runs write a Markdown report to a subdirectory of the current working directory (default `results/`, configurable via `[report].dir`). The file is named `<source>-<timestamp>.md`, where `<source>` is the batch directory name (batch) or the input file name (single), so reports never clobber each other and remain matchable to their run. The report contains a table with columns `Source | Outcome | PBI ID | Title | Details`, where PBI ID is a clickable link to the ADO work item and Details carries the failure reason, no-op reason, or appended-comment summary. The trailing line repeats the `<N> processed — …` summary.

Report writing is on by default. It is suppressed for a single run with `--no-report`, or globally by setting `[report].enabled = false`. Unlike telemetry (§11.2), the report intentionally contains user-facing field values (titles, URLs) and is written into the working directory, not the operator state directory.

### 11.2 Per-invocation telemetry

Distinct from the user-facing report above, every invocation also writes an append-only JSONL telemetry record summarising what happened internally. Telemetry is for the operator, not the requester — it answers questions like "why did this batch run cost $4?", "which stage is slowest?", and "which LLM models are we actually using in production?".

One JSON record per stage per invocation. Each record carries:

- `invocation_id` — UUID generated at the top of every CLI / MCP call; the same value across all records belonging to one invocation
- `stage` — one of `extract`, `lint`, `validate`, `description_quality`, `dup_search_lexical`, `dup_search_embed`, `novelty_judge`, `attachment_upload`, `create`, `append`, `no_action`, `check`
- `ts_start`, `ts_end` — ISO-8601 timestamps
- `duration_ms` — derived
- `outcome` — `ok` | `retry` | `failed` | `skipped`
- `attempt` — 1-based retry counter for this stage within this invocation
- `llm_model` — model identifier, when the stage made an LLM call
- `tokens_in`, `tokens_out` — when applicable
- `usd_cost` — when applicable (computed from a per-model cost table)
- `embedding_count`, `embedding_model` — for the dup-search embed stage
- `ado_status` — HTTP status code, for ADO-touching stages
- `error_class` — short error class name, when `outcome == failed`

Telemetry is purely numeric and structural. It never includes extracted text, draft contents, attachment names, PBI titles, or any field that may carry product or customer information. The same privacy rule that applies to logs applies to telemetry: a leaked telemetry file must not be a confidentiality incident.

Storage location, rotation, and the precise schema are specified in the implementation plan.

---

## 12. Edge Cases

- **Directory with zero text content** (only images, no description): validation fails with `description` missing. User is prompted.
- **Self-match during re-run**: If the duplicate search returns a PBI whose title and description are byte-identical to the new draft, it is excluded from candidates. This prevents the agent finding itself when invoked on the same input twice.
- **Multiple weak matches**: Report at most 5, ordered by similarity descending. More is noise.
- **Batch mode partial failure**: Continue processing remaining items; final report lists per-item success/failure (see §11.1).
- **Attachment upload mid-flight failure**: Retry once. On second failure, degrade gracefully: include a `[attachment upload failed: <filename>]` marker in the description body and proceed with PBI creation.
- **Description contains a screenshot of code**: The agent does not OCR. The image is attached as-is. If the user wants the code transcribed, they include it as text.
- **Embedding model download fails on first run**: Fail loud with explicit fix instructions ("rerun with internet access, or switch to cloud provider in config").
- **WIQL returns zero candidates**: Skip Stage 2, proceed to create. Not an error.
- **Novelty judge fails (LLM error)**: Default to *create new* rather than risk overwriting. Log the failure.

---

## 13. Decision Log

Key decisions made during design, with rationale:

| Decision | Rationale |
|---|---|
| Hybrid MCP + CLI sharing one core | Two protocol adapters over shared logic minimizes duplication; both surfaces stay in sync by construction |
| Strict validation (block on missing fields) | Prevents low-quality PBIs entering the backlog; the inconvenience is the point |
| Stateless MCP server | Client (Claude) carries draft state; eliminates server-side session management |
| Semantic duplicate detection | Lexical-only misses paraphrased duplicates ("crashes on startup" vs. "fails when launched"); semantic catches them at the cost of an embedding step |
| Three-tier match behavior with strong cutoff at 0.85 | Empirically chosen; tunable per-deployment via config |
| Local embeddings as default | Avoids sending PBI content to external services; sufficient quality for this similarity task |
| Novelty judge as LLM call | Deterministic diffing would miss semantic equivalence; LLM produces both the decision and the discussion comment text in one shot |
| No persistent embedding cache in v1 | Simpler; performance is acceptable for typical PBI volumes; designed-in upgrade path documented |
| Freeform directory parsing | Reduces friction; users don't need to remember magic filenames |
| Title prepend configurable | Generalizes the tool beyond a single project's conventions |
| Externalised prompts (`.md` files, not inline strings) | Reviewable in code review, swappable per environment, editable without code changes; matches the pattern used by sibling agents (AutoFixer, TechDebtOrch) |
| Deterministic output linter before validation | Cheap, high-precision deny-list catches obvious LLM artefacts (placeholders, apologies, prompt leakage) before the more expensive semantic validator runs; re-extraction is cheaper than asking a confused user a confused question |
| Per-invocation telemetry JSONL alongside user-facing report | Operator-side observability is structurally different from the user's "what happened to my PBI?" report; separating them keeps both clean and lets telemetry stay machine-readable forever |
| Strict mode always on, no toggle | The whole point of strict validation is to keep low-quality PBIs out of the backlog; a "submit anyway" flag would defeat that on the first impatient afternoon. If the constraint is wrong, fix the rules, don't add an escape hatch |
| Retry budget of 2 attempts (1 initial + 1 retry), shared by linter and validator | Bails fast on persistent extractor confusion; one retry with structured feedback is enough to recover from the LLM's transient mistakes without spending an unbounded amount on a request the user can answer in a sentence |
| Opus 4.7 for extraction, Sonnet 4.6 for judgment calls | Field extraction from messy multi-file input is the hardest LLM task in this agent and benefits most from the strongest model; description-quality and novelty-judge calls are small structured judgments where Sonnet is more than enough |

---

## 14. Open Items for Implementation Plan

The following are intentionally out of scope for this design document and belong in a separate implementation plan:

- Concrete project layout and Python package structure
- Dependency version pinning and lockfile strategy
- Testing strategy (unit, integration, end-to-end with a mock ADO)
- CI / release workflow
- Logging and observability
- Distribution (PyPI, internal package registry, etc.)
- MCP server deployment topology (stdio for local use, HTTP for hosted)
