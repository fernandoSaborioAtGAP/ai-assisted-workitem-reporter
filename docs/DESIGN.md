# Work Item Agent — Design Document

**Status**: Authoritative
**Target consumer**: Claude Code
**Supersedes**: `docs/archive/DESIGN-pbi-v1.md`, the PBI-only design this was rewritten from

This document specifies the design of an AI-powered agent that reports work items — Product Backlog Items, Bugs and Features — to Azure DevOps. It captures decisions made during the design phase and is the authoritative reference for implementation. Implementation-level concerns (project layout, dependency versions, test strategy) belong in `IMPLEMENTATION.md`.

The organising principle is a hard split between **type-blind engine code** and **per-type data**. Everything that differs between a Bug and a Feature — which fields exist, what validates them, how they map to ADO, how the model is prompted for them — is data under `witypes/<slug>/`, and §6 is where that data model is specified. Read §6 before changing anything about a type.

---

## 1. Overview

### 1.1 Purpose

The agent takes a freeform description of a software issue or request — provided via chat, a markdown file, or a directory of files — and produces a well-formed work item in an Azure DevOps project. Before creating one, it searches existing work items for semantic duplicates and either appends new information to an existing item of the same type or surfaces matches alongside a newly created one.

The work item type is always an **explicit caller choice** (`--type bug`, or the MCP `type` argument), never inferred from the evidence. Type selection is the most consequential decision in a run, and a wrong guess writes to the wrong ADO endpoint; making it explicit keeps it visible and reviewable.

### 1.2 Glossary

- **PBI** — Product Backlog Item, one of the Azure DevOps work item types the agent creates.
- **Work item type** — an ADO type such as `Product Backlog Item`, `Bug` or `Feature`. Referred to internally by a **slug** (`product_backlog_item`, `bug`, `feature`).
- **Spec** — the data file describing one type: its fields, rules, ADO field map and prompts. Lives at `witypes/<slug>/spec.toml`. See §6.
- **ADO** — Azure DevOps.
- **WIQL** — Work Item Query Language, Azure DevOps's SQL-like query language.
- **PAT** — Personal Access Token, the credential format used to authenticate against ADO.
- **MCP** — Model Context Protocol, the protocol used to expose tools to Claude clients.
- **Embedding** — A vector representation of text used for semantic similarity comparison.
- **Novelty judge** — An LLM call that determines whether new content adds information not present in an existing work item.
- **Rule primitive** — one named, parameterised check (`min_words_each`, `non_empty_list`, …) that a spec selects for a field. The vocabulary is closed; see §6.2.
- **Shaper** — the function turning a draft value into the value ADO expects for a field (`html_ul_li`, `semicolon_join`, …). See §10.5.

---

## 2. Goals & Non-goals

### 2.1 Goals

- Convert a freeform issue description (chat or file/directory input) into a well-formed work item, of a caller-chosen type, in a configurable Azure DevOps project.
- Support Product Backlog Item, Bug and Feature, each independently adjustable — own fields, own ADO field map, own validation rules, own prompt guidance — with a seam that makes adding a further type a data change rather than a code change (§6.4).
- Refuse to submit when required fields cannot be inferred from input; ask the user, accumulate answers, then submit (strict validation mode).
- Search existing work items semantically before creating; if a strong match **of the same type** is found and the new report contains new information, append to the Discussion section of that item instead of creating a duplicate.
- Surface weak matches, and strong matches of a *different* type, to the user while still creating the new item (§9.5).
- Return a structured report describing the action taken (created, appended, or no-op) including the work item URL.
- Expose functionality through two equivalent entry points: an MCP server (callable from Claude apps) and a thin CLI wrapper, both backed by a shared core library.

### 2.2 Non-goals (v1)

- Work item types are limited to those with a shipped spec under `witypes/`. Today that is `Product Backlog Item`, `Bug` and `Feature`. Adding another is a data change (§6.4), not a code change, but it is still a change someone has to make — the agent will not invent a type it has no spec for.
- The type is chosen by the caller and never inferred from the evidence.
- Per-type ADO **workflow** is not modelled. State and reason transitions, and the rules governing them, are left to ADO: every item is created in the type's default state and the agent never moves it.
- Config tunes shipped types; it cannot define new ones or invent rules. The rule vocabulary is a closed union (§6.2) so an unrecognised rule fails when the spec loads rather than halfway through a run.
- Only one Azure DevOps organization and project per agent invocation. Multi-tenant support is out of scope.
- No editing of an existing work item beyond appending to its Discussion section and linking the new report's attachments (§10.6).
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
2. `./workitem-agent.toml` in the current working directory
3. `~/.config/workitem-agent/config.toml`
4. `workitem-agent.toml` at the root of the tool's own checkout, so the tool can be run
   from any directory without `--config` (source / editable installs only)
5. The legacy `./pbi-agent.toml` and `~/.config/pbi-agent/config.toml`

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
# Categories the extractor prefers when one fits. The tag is free-form and never
# validated, so this list is the only thing steering the choice; omit it to leave
# the extractor with no vocabulary.
subtype_examples    = ["Bug", "Crash", "UI", "Visual", "Performance", "Zero Stubs"]

[duplicate_detection]
strong_match_threshold = 0.85
weak_match_threshold   = 0.65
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

[report]
enabled = true                        # false disables the persisted Markdown report entirely
dir     = "results"                   # relative to the current working directory

[evidence]
rename_on_success = true              # rename the evidence directory to "<work item ID> - <name>" after a create or append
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

For any individual setting, the effective value follows five levels,
highest first:

```
CLI flag / MCP tool argument
    > [types.<slug>].<key>            per-type table
    > [defaults] / [title] / ...      global blocks
    > witypes/<slug>/spec.toml        the spec's own [defaults]
    > the model default
```

`config.resolve_type()` is the single place this is collapsed, producing one
`ResolvedTypeConfig` that every downstream stage reads. Stages must not
re-resolve a type themselves — two call sites disagreeing about the effective
settings is exactly the bug the single entry point prevents, and a test enforces
it. The per-type table may override any of `area_path`, `iteration_path`,
`relations`, `dup_search_types`, `constants`, and partial sub-tables for `title`,
`duplicate_detection`, `extraction` and `llm`. An unknown slug in a `[types.x]`
table is a startup `ConfigError` listing the valid ones, not a silently ignored
section. `enabled = false` makes `--type <slug>` a clean CLI error.

For a *field value* (as opposed to a setting), the tail of the chain is
unchanged: when no level supplies one and the field is required, strict mode
prompts the user.

> **Partially implemented.** Relations are overridable per invocation; other fields are not yet. The CLI exposes `--relations`, and the MCP `workitem_draft` `overrides` argument is now honored by `core.draft()` for its `relations` key. Still pending: field-override flags for area path / iteration / parent (`--area-path`, `--parent`) and their `overrides` keys — for those fields the effective value remains the config-file value (or, in strict mode, a prompt). Tracked in `BACKLOG.md`.

Relations override (implemented):

- CLI: `workitem-report ./issue.md --relations 'parent:760879,affects:772322'` — comma-separated `<relation>:<id>` pairs (a bare `<id>` defaults to `related`). The flag *replaces* `[defaults].relations` for that run; `--relations ''` creates the PBI with no links.
- MCP: `workitem_draft(input, overrides={"relations": [{"id": 760879, "relation": "parent"}]})`.

Example (intended, not yet built): `workitem-report ./issue.md --area-path 'Some\Other\Path' --parent 999999` would override the configured area path and parent for that invocation only.

---

## 5. Interaction Modes

### 5.1 Mode A — Chat (MCP)

The MCP server exposes three tools (full contracts in §8.1):

- `workitem_draft(input, attachments=[], preuploaded=[], overrides={})` — parses input, returns either a structured draft or a list of missing fields with prompts.
- `workitem_submit(draft)` — validates a finalized draft, runs duplicate search, then either creates a work item or appends to an existing one. Returns a structured result.
- `workitem_search(query, scope=null)` — standalone duplicate search; returns candidates with similarity scores without committing to any action.

The validation loop is driven by the client (Claude). The server is stateless: every call carries the full draft state.

### 5.2 Mode B — CLI

```
workitem-report ./issue.md              # one file → one PBI
workitem-report ./issue-folder/         # one folder → one PBI
workitem-report --batch ./issues/       # folder of folders → many PBIs
workitem-report --dry-run ./issue.md    # show draft, do not submit
workitem-report --non-interactive ./issue.md   # fail on missing fields rather than prompt
workitem-report --json ./issue.md       # emit raw JSON result for scripting
workitem-report --search ./notes.md     # find related existing PBIs (no PBI created)
workitem-report --search ./issue-dir/   # same, from a directory
workitem-report --search "login 500"    # same, from an inline text query
workitem-report --no-rename ./issue-folder/     # leave the evidence folder's name alone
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

#### 5.3.1 Evidence directory tagging

After a work item is created — or evidence is appended to an existing duplicate — the CLI renames
the evidence *directory* in place to `<work item ID> - <original name>`, so the folder on disk names
the item it produced and reads as already reported. This applies to single runs and `--batch` alike.

- Only the `created` and `appended` outcomes rename. A `no-op` (duplicate with no new information)
  reports a pre-existing item this run did not write to; `--dry-run` and every failure leave the
  folder untouched. A single-*file* input is never renamed.
- **Idempotent.** A name already beginning with `<digits> - ` is left alone when the ID matches, and
  has its prefix *replaced* when the ID differs. Prefixes never stack. The match is byte-exact to
  what the tool writes, so `794654-name` and `794654 – name` are treated as ordinary names.
- **Best effort.** The rename happens after `core.submit()` returns, by which point the work item
  exists in ADO and cannot be un-created — so nothing about it may change the run's outcome or exit
  code. Anything that prevents it prints one line to stderr and the run reports success (§12).
- The parser itself (§5.3) never writes: it reads every text file eagerly and holds no handles, which
  is what makes renaming afterwards safe. Nothing reads the evidence directory after submit.
- On by default; suppressed per run with `--no-rename` or globally with
  `[evidence].rename_on_success = false`.

---

## 6. Work Item Types

This is the heart of the design. Everything that differs between one ADO work
item type and another is **data**, described here, loaded from
`src/workitem_agent/witypes/<slug>/spec.toml`. The pipeline that consumes it —
extractor, validator, linter, patch builder — never names a type.

Three invariants hold this in place, each enforced by a test:

1. `engine/` must never name a work item type.
2. `witypes/` contains no behaviour — only `*.toml`, `*.md` and the two loader modules.
3. Adding a type touches `witypes/<slug>/` and fixtures only.

If you find yourself editing `engine/` or `ado/workitems.py` to add a type, stop:
the seam is wrong, and the answer is a new rule primitive or shaper (both closed
registries, §6.2 and §10.5), not a branch in the pipeline.

### 6.1 The spec model

A spec has three parts: what the type *is*, what fields it *has*, and what
prompts describe it.

**`WorkItemTypeSpec`** — the type itself:

| Key | Meaning |
|---|---|
| `slug` | Registry key and `--type` value. Taken from the directory name; the file may not override it. `--type` also accepts it in any casing |
| `ado_name` | The ADO work item type name, e.g. `Product Backlog Item`. Drives the create endpoint (§10.3) |
| `label` | Short user-facing name (`PBI`, `Bug`) used in messages and prompts. `{label}` renders it inside rule text. Doubles as a short form accepted by `--type`, so `--type PBI` selects `product_backlog_item` — a label that collides with another type's slug is simply not registered, since the canonical slug always wins |
| `include` | Field names pulled from `common/fields.toml`, **in patch order** |
| `fields` | Fully resolved fields, in patch order. An inline `[[fields]]` entry whose name also appears in `include` overrides it *in place*; an inline-only field is appended |
| `narrative_field` | The field the LLM quality judge inspects (§7.3). Defaults to `description` |
| `title_field` | The field carrying the title. Defaults to `title` |
| `dup_search_types` | ADO type names this type considers its own kind when searching for duplicates (§9) |
| `constants` | ADO fields written with a fixed value on every create, keyed by reference name (§10.5) |
| `defaults` | Level-4 config defaults for this type: `require_subtype_tag`, `title_prepend`, `title_subtype_examples` (§4.3) |

**`FieldSpec`** — one field:

| Key | Meaning |
|---|---|
| `name` | The draft key. Universal names (`title`, `description`, `tags`, `area_path`, `iteration_path`) live as typed attributes on `Draft`; everything else lives in `Draft.extras` |
| `kind` | `string`, `html`, `string_list` or `int`. Drives the tool-schema type and the coercion applied to the model's answer |
| `label`, `item_label` | User-facing names for the field and for one element of a list field (`Acceptance criteria` / `Criterion`), used in validation messages |
| `ado_field` | ADO reference name. Empty means the field is not persisted directly — it must then be named by some other field's `compose` |
| `compose` | Other fields whose values make up this one, as `{ field, heading }` sections in render order. Empty when the field carries its own value. See §10.5 |
| `required` | Whether the extractor's tool schema demands it, and whether the linter flags it empty. **Not** what produces the "is empty" validation message — see the note below |
| `extract` | Whether the field appears in the extractor's tool schema at all. `false` for config-sourced fields like `area_path`, so the model cannot invent a destination |
| `lintable` | Whether the deny-list rules (§7.1) run over the value |
| `shaper` | Name of the draft-value to ADO-value function (§10.5) |
| `omit_if_empty` | Skip the ADO patch operation entirely when the value is empty, rather than writing an empty one |
| `rules` | Ordered list of rule entries (§6.2) |
| `lint` | Extra per-field lint rules; today only `no_duplicate_items` |
| `prompt_key` | Basename of the prompt partial describing this field. Defaults to `name` |
| `preview_label` | Prefix used when previewing a list field on the CLI (`AC1:`, `Repro 1:`) |
| `missing_prompt` | Question shown to the user when the field is missing |
| `llm_description` | Optional per-field `description` in the extractor tool schema |

**Emptiness is expressed as a rule, not derived from `required`.** A field that
must not be empty says so with `non_empty_list`, `non_empty_string` or
`min_chars`, so each field has exactly one message for being empty and that
message can be worded for the type. `required` drives the tool schema and the
linter only.

### 6.2 The rule vocabulary

`rules` is a **closed discriminated union**: an unrecognised `rule` name, or a
known rule missing a required parameter, fails when the spec is loaded rather
than mid-run. Each entry is `{ rule = "<name>", severity = "error" | "warning",
message = "...", suggestion = "...", ...params }`; `message` and `suggestion`
override the primitive's built-in text and may contain `{label}`.

| Primitive | Params | Applies to | Checks |
|---|---|---|---|
| `length_between` | `min`, `max` | string | Character count is within range |
| `bracket_subtype_after_prepend` | — | string | After the configured prepend, the title opens with `[Tag]` followed by text. Deliberately checks only that *a* tag is present, never which one — the vocabulary is a project convention, not a schema, and `[title].subtype_examples` steers it from the extractor side. No-op when `require_subtype_tag = false` |
| `min_chars` | `min` | string, html | At least `min` characters |
| `plain_terms_opener` | — | html | Opens with a plain-language "In plain terms" section (§7.2). Defaults to `severity = "warning"` |
| `llm_description_quality` | `prompt` | html | Delegates to the LLM judge (§7.3), using the named prompt resolved type-local first |
| `non_empty_list` | — | string_list | At least one non-blank item |
| `min_words_each` | `n` | string_list | Every item has at least `n` words |
| `non_empty_string` | — | string | Non-blank after stripping |
| `tag_charset` | `max_len` | string_list | Each item is within `max_len` chars, alphanumeric + spaces. Defaults to `severity = "warning"` |

**Severity** decides the bucket: `error` blocks submission and drives
re-extraction; `warning` is reported and submitted anyway.

**Rule order matters.** Within a field, the first rule that produces an *error*
stops that field's remaining rules. Put the size/emptiness gate first: a
three-character title has nothing useful to say about its subtype tag, and
piling derived complaints into the retry feedback makes the model fix the wrong
thing. Warnings never stop anything.

`engine/rules.py` implements the primitives as pure functions of
`(value, field, rule, context)`. The one rule needing an LLM receives a callable
on its `RuleContext`, so the rule layer imports no HTTP or model library and is
testable with no network and no mocks.

### 6.3 The shipped types

Fields are listed in patch order. "Config" means the value is supplied by
configuration and never extracted. Each type is selected by its slug or, case-
insensitively, by its label — `--type PBI` and `--type product_backlog_item` are
the same run, and the canonical slug is what gets echoed and used as the
`[types.<slug>]` key.

**Product Backlog Item** (`product_backlog_item`, label `PBI`)

| Field | ADO field | Required | Kind / shaper | Rules |
|---|---|---|---|---|
| `title` | `System.Title` | yes | string / text | `length_between(10, 255)`, `bracket_subtype_after_prepend` |
| `description` | `System.Description` | yes | html / html | `min_chars(50)`, `plain_terms_opener` (warn), `llm_description_quality` |
| `acceptance_criteria` | `Microsoft.VSTS.Common.AcceptanceCriteria` | yes | string_list / html_ul_li | `non_empty_list`, `min_words_each(5)` |
| `area_path` | `System.AreaPath` | yes (config) | string / text | `non_empty_string` |
| `iteration_path` | `System.IterationPath` | yes (config) | string / text | `non_empty_string` |
| `tags` | `System.Tags` | no | string_list / semicolon_join | `tag_charset(40)` (warn) |

**Bug** (`bug`, label `Bug`) — a PBI whose Description section is called Repro
Steps. It adds the fields that go into that section and changes nothing else:
acceptance criteria are required and validated exactly as a PBI's. The criteria
say when the fix is accepted, the steps say how to see the defect, and both are
needed.

| Field | ADO field | Required | Kind / shaper | Rules |
|---|---|---|---|---|
| `title` | `System.Title` | yes | string / text | as PBI |
| `description` | `System.Description` | yes | html / html | as PBI |
| `repro_steps` | — (composed) | yes | string_list | `non_empty_list`, `min_words_each(5)` |
| `expected_behavior` | — (composed) | no | string_list | `min_words_each(4)` |
| `actual_behavior` | — (composed) | no | string_list | `min_words_each(4)` |
| `bug_body` | `Microsoft.VSTS.TCM.ReproSteps` | not extracted | html / html_sections | none; composed from the four fields above |
| `system_info` | `Microsoft.VSTS.TCM.SystemInfo` | no | html / html | none; omitted when empty |
| `acceptance_criteria` | `Microsoft.VSTS.Common.AcceptanceCriteria` | yes | string_list / html_ul_li | as PBI: `non_empty_list`, `min_words_each(5)` |
| `area_path`, `iteration_path`, `tags` | as PBI | | | |

The criteria row is inherited from `common/fields.toml`, not re-declared. That is
deliberate: emptiness is expressed as a rule, not derived from `required`
(§6.1), so overriding the field to set `required = true` while dropping
`non_empty_list` would demote an empty list from a validator error carrying the
`{label}`-rendered suggestion to the linter's generic `empty_required_field`.
Inheriting gives a Bug the same message a PBI gets, with "Bug" in it.

The criteria and `expected_behavior` are allowed to say much the same thing.
They address different readers: Expected describes the defect as observed,
the criteria describe what must hold before the fix is accepted.

Constants: `Microsoft.VSTS.Common.ValueArea = "Business"` and
`Microsoft.VSTS.Common.Severity = "3 - Medium"` — both `alwaysRequired` on this
project.

**Why the Bug body is composed.** The project's Bug form has no Description
control. `System.Description` is still written — it is what the duplicate-detection
embeddings and the `llm_description_quality` judge read — but a reader never sees
it, so a Bug reported this way lost its problem statement entirely. The fix is
not to fold everything into one HTML blob, which would cost `repro_steps` its
per-step word count, its duplicate lint and its `Repro N:` preview lines. Instead
each concept stays its own validated field with no `ado_field`, and `bug_body` —
extracted from nothing, holding no information of its own — lays them out into
the one control a reader actually sees:

```
description (brings its own <h3>In plain terms</h3>, plus the attachment <img> tags)
<h3>Steps to reproduce</h3><ul>…</ul>
<h3>Expected</h3><ul>…</ul>          ← omitted when the field is empty
<h3>Actual</h3><ul>…</ul>            ← omitted when the field is empty
```

Expected and actual are optional: plenty of reports state only one of them, and
blocking there would spend the retry budget on evidence that will never satisfy
it. The shared description prompt already requires the narrative to cover
expected-vs-actual, so nothing is lost when they are absent.

**Feature** (`feature`, label `Feature`) — judged on what / why / for-whom rather
than expected-vs-actual, via a type-local `description_quality` prompt.

| Field | ADO field | Required | Kind / shaper | Rules |
|---|---|---|---|---|
| `title` | `System.Title` | yes | string / text | as PBI |
| `description` | `System.Description` | yes | html / html | `min_chars(50)`, `plain_terms_opener` (warn), `llm_description_quality` |
| `acceptance_criteria` | `Microsoft.VSTS.Common.AcceptanceCriteria` | no | string_list / html_ul_li | `min_words_each(5)`; omitted when empty |
| `area_path`, `iteration_path`, `tags` | as PBI | | | |

Constant: `Microsoft.VSTS.Common.Priority = 2` — `alwaysRequired` on this project.

**Not extracted for any type:** `effort`, `Business Value`, `Time Criticality`,
and `Severity` / `Priority` as *judgements*. These are refinement-time decisions
the team makes together, not facts recoverable from an issue report. Fixed
values are available via `constants`. `state` and `reason` are left at ADO's
defaults (§2.2).

**The field set is a property of the project, not of Azure DevOps.** This
project runs a customised Scrum process, so its Bug has both `System.Description`
*and* `ReproSteps`, which stock documentation would not tell you.
`workitem-report --check --type <slug>` reads the live field set, asserts every
`ado_field` in the spec exists, and reports `alwaysRequired` fields the spec does
not set. Re-run it rather than trusting the tables above after a process edit.

### 6.4 Adding a work item type

The whole recipe. No Python is edited.

1. Find out what the project actually offers:
   `_apis/wit/workitemtypes/<name>/fields` is the source, and the `--check`
   output for an existing type shows the shape.
2. Create `witypes/<slug>/spec.toml`: set `ado_name`, `label`,
   `dup_search_types`, and `include` the shared fields you want from
   `common/fields.toml` in patch order. Declare type-specific fields as
   `[[fields]]` entries — listing the name in `include` too keeps it in the
   position you chose.
3. Override a shared field by re-declaring it inline with the same name. This is
   how Feature makes `acceptance_criteria` optional without touching `common/`.
   Override only what genuinely differs — a re-declaration replaces the shared
   entry wholesale, so a copy that drops a rule by accident silently changes the
   error a user sees.
4. Add `[constants]` for any `alwaysRequired` field the type does not extract.
5. Create `witypes/<slug>/prompts/type.md` (the framing preamble) and
   `field_<name>.md` for every extracted field with no suitable shared partial.
   Anything you do not provide falls back to `witypes/common/prompts/`.
   `description_quality.md` may also be overridden when "complete" means
   something different for this type.
6. Add a fixture under `tests/fixtures/<slug>/` and, if the type has behaviour
   worth pinning, a `tests/unit/test_<slug>_type.py`.
7. `workitem-report --check --type <slug>` against the real project, then
   `--type <slug> --dry-run` over the fixture.

The generic conformance and prompt-composition suites are parametrised over
`available_types()`, so a new spec is covered the moment it exists: every
`rules[].rule` must be in the primitive registry, every `shaper` in the shaper
registry, every extracted field must have a prompt partial, and the composed
prompt must resolve every placeholder and mention only that type's fields.

---

## 7. Output Linting & Validation

Two sequential checks run between field extraction and submission: the **output linter** (§7.1) catches LLM artefacts and obvious garbage in the extracted draft before semantic validation runs; the **validator** (§7.2–7.4) then enforces field-level rules.

### 7.1 Output linter

A pre-validation pass that scans the LLM's extracted output for known failure modes and rejects them before they reach the validator. The linter exists because LLM extractors occasionally produce text that *looks* well-formed to a field-rule validator but is obvious garbage to a human reviewer — and the field validator wastes its (more expensive, sometimes LLM-backed) work asking semantic questions about content that should have been thrown out on sight.

Rules are a deterministic deny-list, and they are deliberately **not**
per-type configurable: placeholder text, model apologies, prompt leakage and
control characters are wrong in every work item type, and a knob for them would
only be a way to switch off a check that should never be off.

What *is* spec-driven is the **field set** they run over. The linter flattens
every field with `lintable = true` into `(field name, text)` pairs — one pair per
element for a list field — and runs the deny-list over that. `empty_required_field`
is driven by each field's `required` flag, and `duplicated_item` runs only on
fields that declare `lint = ["no_duplicate_items"]`. So a Bug's repro steps are
linted exactly like a PBI's acceptance criteria, with no rule naming either.

A linter failure means the draft is rejected and the agent re-extracts with the findings injected as feedback:

| Rule | Example trigger | Field(s) checked |
|---|---|---|
| No literal placeholder strings | Title contains `[Prepend]` instead of the configured prepend value | title |
| No model apologies / refusals | "I cannot complete this request" / "As an AI…" / "I don't have enough information…" | description, acceptance_criteria, title |
| No bare `TODO` / `FIXME` / `XXX` placeholders | An acceptance criterion is literally `- TODO` | acceptance_criteria, description |
| No empty or whitespace-only required fields after extraction | Description is `\n  \n` | every field the spec marks `required` |
| No prompt-leakage markers | Output contains `</prompt>`, `JSON schema:`, `Here is the JSON:`, code fences around the entire output | all |
| No duplicated items in a list field | Two byte-identical bullets in `acceptance_criteria`, or two identical repro steps | any list field declaring `no_duplicate_items` |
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

**`workitem_draft`** — input parsing, extraction, and validation pass.

```
Input:
  input: string | path        # freeform text, or path to file/directory
  attachments: list[path]     # additional files to attach (optional)
  preuploaded: list[Attachment]  # attachments already uploaded on an earlier turn,
                              #   handed back from a prior response's draft.attachments
                              #   so a needs_info round-trip does not re-upload (optional)
  overrides: dict             # per-invocation field overrides (optional) — NOTE: accepted but
                              #   not yet applied by core.draft(); see §4.3 and BACKLOG.md

Output: DraftResponse (see §8.2)
```

**`workitem_submit`** — duplicate check, then create or append.

```
Input:
  draft: Draft                # the validated draft from a previous workitem_draft call

Output: SubmitResponse (see §8.3)
```

**`workitem_search`** — standalone duplicate search, no side effects.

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
    "attachments": [
      { "name": "screenshot.png", "url": "<ado attachment url>", "is_image": true },
      { "name": "trace.txt", "url": "<ado attachment url>", "is_image": false }
    ]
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

`attachments[].url` is the ADO attachment URL returned by the upload (§10.7), not a local path — the files are uploaded during `workitem_draft`, and `workitem_submit` only links them. `name` and `is_image` ride along so consumers can render a display name and choose between an inline `<img>` and a link. A bare `list[str]` of URLs is still accepted on input and coerced to this shape, with `name` recovered from the URL's `fileName` query parameter.

When `status == "needs_info"`, the client reads `missing[].prompt`, asks the user, then calls `workitem_draft` again with the user's answers folded into `input`. The draft accumulates across turns. Attachments already uploaded on an earlier turn are carried forward rather than re-uploaded: the CLI does this internally, and an MCP client hands the previous response's `draft.attachments` back as the `preuploaded` argument. Re-passing `attachments` instead would upload the same files a second time and leave the first set of blobs unreferenced.

When `status == "ready"`, the client renders a preview to the user and asks for confirmation before calling `workitem_submit`.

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

Between `workitem_draft` returning `ready` and `workitem_submit` being called, the user always sees a rendered preview of the PBI as it will appear in ADO. This is a hard rule, not a flag. Implementations must not allow a path that bypasses preview.

### 8.6 Cancel

At any prompt the user can cancel (chat: say "cancel"; CLI: SIGINT). The draft is discarded. Nothing is sent to ADO until `workitem_submit` is explicitly called.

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

When a strong match is found (similarity ≥ 0.85), the novelty judge determines whether the new report adds information not already in the existing work item. It is an LLM call with this contract:

```
Input:
  existing_item: { title, description, discussion_thread }
  new_report:    { title, description }

Output:
  { adds_new_info: bool, new_info_summary: string | null }
```

If `adds_new_info == true`, the agent appends `new_info_summary` to the existing work item's Discussion section (`System.History` field) and returns `duplicate_appended`. Otherwise it returns `duplicate_no_new_info`.

The appended comment carries the new report's evidence with it: images are embedded inline, other files are linked, and every attachment is linked to the work item in the same patch (§10.6). Without that link the uploaded blobs stay unreferenced and ADO garbage-collects them, leaving a comment that points at files which do not exist. For the same reason `new_report.description` is passed to the judge with its `<img>` tags stripped, and the judge is instructed never to name a file — new screenshots still count toward `adds_new_info`, but they are described by what they show, and the attachments themselves are the reference.

### 9.4 Cross-type matches

The search may span work item types (§10.4). Acting on a match may not.

- **Strong match of the same type** — the existing behaviour: novelty judge, then
  append to Discussion or report no-new-info.
- **Strong match of a different type** — the item is **created anyway**, and the
  match is reported as a `cross_type_matches` entry on the response. When
  `[duplicate_detection].link_cross_type_matches = true`, a `related` link is
  added to it as well.
- **Weak match of any type** — reported alongside the created item, carrying the
  type it belongs to.

This asymmetry is the safety property that makes searching widely safe at all.
Appending a Bug report into a Product Backlog Item's Discussion buries it under
the wrong type, where nobody triaging bugs will find it; and dropping it as
"no new information" loses the report outright. Reporting the resemblance costs
the user one line to read and loses nothing.

When both kinds are present, a same-type match wins even if a cross-type one
scored higher — otherwise a near-identical Bug would be filed twice because a
PBI happened to rank above it. A match ADO reports no type for is treated as
same-type, preserving the single-type behaviour for anything the search cannot
classify.

Linking is best-effort: a failure to add the `related` link is logged and
swallowed, because the item already exists and losing an advisory link is not
worth turning a successful create into an error.

### 9.5 Caching (documented, not implemented in v1)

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
| Create work item | `POST {base}/_apis/wit/workitems/${ado_name}?api-version=7.1` (Content-Type: `application/json-patch+json`). `{ado_name}` is the spec's `ado_name`, URL-escaped: `$Product%20Backlog%20Item`, `$Bug`, `$Feature`. The `$` is a literal route marker and is not escaped |
| Append to Discussion | `PATCH {base}/_apis/wit/workitems/{id}?api-version=7.1` setting `System.History` |

### 10.4 WIQL query template (lexical pre-filter)

```sql
SELECT [System.Id], [System.Title]
FROM WorkItems
WHERE [System.TeamProject] = @project
  AND [System.WorkItemType] IN ('Product Backlog Item', 'Bug', 'Feature')
  AND [System.AreaPath] UNDER '<area_path or project>'
  AND (
    [System.Title] CONTAINS '<keyword1>'
    OR [System.Title] CONTAINS '<keyword2>'
  )
ORDER BY [System.ChangedDate] DESC
```

The type clause is built from `[duplicate_detection].type_scope`:

| `type_scope` | Clause |
|---|---|
| `all_configured` (default) | `IN (...)` over every enabled type's `dup_search_types`, the searching type's own names first |
| `same_type` | `IN (...)` over this type's `dup_search_types` only |
| `any` | The clause is omitted entirely |

An empty type list **omits the clause** rather than emitting `IN ()`, which is a
WIQL syntax error. Single quotes inside any value are escaped by doubling.

`System.Description` is an HTML field and does not support `CONTAINS` in WIQL, so
only titles are matched lexically; description similarity is handled by the
semantic stage. Keywords are the top 5-10 distinctive terms from the new draft's
title and description after stopword removal. Results are truncated to
`[duplicate_detection].max_candidates` via the `$top` REST parameter.

### 10.5 Create body (JSON patch)

The document is built from the spec, in this order:

1. one `/fields/<ado_field>` op per **persisted field**, in the spec's field
   order, with the value passed through the field's **shaper**. A field with
   `omit_if_empty` and an empty value contributes no op at all. A field
   declaring `compose` takes its value from the fields it names instead of from
   its own draft key, as `(heading, value)` sections with the empty ones
   dropped — so an entirely empty composition is empty like any other value;
2. one op per entry in the spec's `constants`;
3. one `/relations/-` op per entry in the draft's `relations`, with `rel` set to
   the resolved link reference name (alias table in §4.2);
4. one `/relations/-` op per uploaded attachment, with `rel: "AttachedFile"`.

Shapers are a closed registry, keyed by name from the spec:

| Shaper | Draft value | ADO value |
|---|---|---|
| `text` | string | unchanged |
| `html` | string | unchanged; ADO stores the markup as given |
| `html_ul_li` | list of strings | `<ul><li>...</li></ul>` |
| `html_sections` | `(heading, value)` pairs from `compose` | `<h3>heading</h3>` per section — omitted when the heading is blank — then the value through `html_ul_li` if it is a list, `html` otherwise |
| `semicolon_join` | list of strings | `a; b; c`, the form `System.Tags` expects |
| `integer` | string or int | int |

**Product Backlog Item:**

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

**Bug** — the narrative is written twice: once to `System.Description`, which the
form does not show but the embeddings and the judge read, and once inside the
composed `ReproSteps` body, which is what a reader sees. Criteria are written
unconditionally, as for a PBI, and the two constants are always written:

```json
[
  {"op": "add", "path": "/fields/System.Title", "value": "[Elekta-Mosaiq][Startup] ..."},
  {"op": "add", "path": "/fields/System.Description", "value": "<h3>In plain terms</h3>..."},
  {"op": "add", "path": "/fields/Microsoft.VSTS.TCM.ReproSteps", "value": "<h3>In plain terms</h3>...<h3>Steps to reproduce</h3><ul><li>Launch the application...</li></ul><h3>Expected</h3><ul>...</ul><h3>Actual</h3><ul>...</ul>"},
  {"op": "add", "path": "/fields/Microsoft.VSTS.TCM.SystemInfo", "value": "<p>Build 2026.1.3, Windows 11</p>"},
  {"op": "add", "path": "/fields/Microsoft.VSTS.Common.AcceptanceCriteria", "value": "<ul><li>...</li></ul>"},
  {"op": "add", "path": "/fields/System.AreaPath", "value": "..."},
  {"op": "add", "path": "/fields/System.IterationPath", "value": "..."},
  {"op": "add", "path": "/fields/Microsoft.VSTS.Common.ValueArea", "value": "Business"},
  {"op": "add", "path": "/fields/Microsoft.VSTS.Common.Severity", "value": "3 - Medium"}
]
```

**Feature** — Priority is a constant, and is written as a number, not a string:

```json
[
  {"op": "add", "path": "/fields/System.Title", "value": "[Elekta-Mosaiq][Scheduling] ..."},
  {"op": "add", "path": "/fields/System.Description", "value": "<h3>In plain terms</h3>..."},
  {"op": "add", "path": "/fields/Microsoft.VSTS.Common.AcceptanceCriteria", "value": "<ul><li>...</li></ul>"},
  {"op": "add", "path": "/fields/System.AreaPath", "value": "..."},
  {"op": "add", "path": "/fields/System.IterationPath", "value": "..."},
  {"op": "add", "path": "/fields/Microsoft.VSTS.Common.Priority", "value": 2}
]
```

### 10.6 Append-to-Discussion body

One patch, so the comment and the evidence it refers to land in a single work item revision:

```json
[
  {"op": "add", "path": "/fields/System.History", "value": "<p>Additional info from new report: ...</p>\n<img src=\"<attachment_url>\" alt=\"screenshot.png\" />"},
  {"op": "add", "path": "/relations/-", "value": {"rel": "AttachedFile", "url": "<attachment_url>", "attributes": {"comment": ""}}}
]
```

The `System.History` value is HTML: the novelty judge's plain-text summary wrapped in `<p>`, followed by an `<img>` per image attachment and an `<a>` link per non-image attachment. One `/relations/-` op follows per attachment — the same op shape used on create (§10.5). The `comment_added` field of `SubmitResponseAppended` returns the plain summary, not this HTML, so terminal output and the run report stay readable; `attachments_added` reports how many files were linked.

### 10.7 Attachment upload flow

1. `POST {base}/_apis/wit/attachments?fileName=<name>&api-version=7.1` with binary body.
2. Response includes the attachment URL.
3. Reference the URL in the description HTML: `<img src="<attachment_url>" />` or as a markdown link.
4. Link the attachment to the work item with an `AttachedFile` relation — on create (§10.5) or, on the append path, in the same patch as the comment (§10.6). An uploaded attachment that no work item references is garbage-collected by ADO, so this step is what makes the reference in step 3 keep resolving.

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

After `workitem_submit` completes, the response shapes defined in §8.3 are returned. Surface behavior per mode:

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
Source                        Outcome      ID          Type      Title
----------------------------  -----------  ----------  --------  ------------------------------------------
issue-1                       created      #791987     Bug       [Elekta-Mosaiq] [Startup] …
issue-2                       appended     #787869     Bug       [Elekta-Mosaiq] [Startup] …
issue-3                       no-op        #787869     Bug       [Elekta-Mosaiq] [Startup] …
issue-5                       failed       —           —         description missing
----------------------------  -----------  ----------  --------  ------------------------------------------
4 processed — 1 created, 1 appended, 1 no-op, 1 failed
```

The Type column carries the spec's `label`. A batch run is single-type today
(`--batch --type bug` applies to every subfolder), but the column keeps the
report readable when several runs are read side by side, and the Markdown report
file carries the same columns.

In `--json` batch mode, the output is an array of per-item result objects (or error objects). Each carries both `path` — the evidence path as it was handed to the tool — and `renamed_to`, the path it now has when this run tagged it (§5.3.1), or `null`. Single-item `--json` emits the raw `SubmitResponse`, which has no such key; in both modes the rename itself is announced on stderr.

### 11.1.1 Persisted report file

In addition to the terminal output, both single and batch runs write a Markdown report to a subdirectory of the current working directory (default `results/`, configurable via `[report].dir`). The file is named `<source>-<timestamp>.md`, where `<source>` is the batch directory name (batch) or the input file name (single), so reports never clobber each other and remain matchable to their run. The report contains a table with columns `Source | Outcome | PBI ID | Title | Details`, where PBI ID is a clickable link to the ADO work item and Details carries the failure reason, no-op reason, or appended-comment summary. The trailing line repeats the `<N> processed — …` summary.

The report *filename* is derived from the input name **as given on the command line**, not from the post-rename directory name (§5.3.1), so a report stays matchable to the invocation that produced it. The `Source` column inside it does show the post-rename name, since that is the folder a reader can go find.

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
- **Evidence rename target already exists**: Never clobber. The folder keeps its name, stderr says which name was taken, and the work item is unaffected.
- **Evidence rename fails (folder locked, permission denied, path-length limit)**: Skip and warn on stderr; the exit code does not change. A cosmetic rename must never fail a run that created a work item. The path-length case is refused rather than performed, since Windows validates only the directory's own path and an over-long rename would strand the files inside it past `MAX_PATH`.
- **Evidence directory already carries an ID prefix**: Same ID → left untouched, silently, so a re-run is a no-op. Different ID → the prefix is replaced, never stacked.
- **Any unexpected error during the rename**: Swallowed and reported on stderr. See §5.3.1.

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
| Evidence directory renamed after submit, never before | Nothing reads the directory once `core.submit()` returns, so a rename there is safe; doing it earlier would invalidate the attachment paths still pending upload, and would have to be rolled back on failure |
| Renaming is best effort and swallows every error | By the time it runs the work item exists in ADO and cannot be un-created; letting a folder rename fail the run would trade a real result for a cosmetic one |
| `renamed_to` as a separate result key rather than mutating `path` | `path` answers "what was I asked to process?", which is what a caller correlates against its own input list; conflating the two would make the JSON claim it was handed a path that did not exist at the time |
| Retry budget of 2 attempts (1 initial + 1 retry), shared by linter and validator | Bails fast on persistent extractor confusion; one retry with structured feedback is enough to recover from the LLM's transient mistakes without spending an unbounded amount on a request the user can answer in a sentence |
| Opus 4.7 for extraction, Sonnet 4.6 for judgment calls | Field extraction from messy multi-file input is the hardest LLM task in this agent and benefits most from the strongest model; description-quality and novelty-judge calls are small structured judgments where Sonnet is more than enough |

| Work item type is an explicit flag, never inferred | Type selection is the most consequential decision in a run — it picks the ADO endpoint. Inferring it would make it the least visible one, and a wrong guess writes the item to the wrong type with no signal |
| Per-type behaviour is data (`witypes/<slug>/`), not code | Adding a type is then a data change with a fixed recipe (§6.4) rather than a spreading edit. Enforced by three invariant tests, so the split cannot decay quietly |
| The rule vocabulary is a closed discriminated union | An unrecognised rule name fails when the spec loads rather than halfway through a run. The cost is that genuinely new behaviour needs a new primitive — which is the intended seam, and still not pipeline code |
| Emptiness is a rule, not derived from `required` | Each field then has exactly one message for being empty, worded for its own type. `required` drives only the tool schema and the linter |
| First error in a field stops that field's remaining rules | A three-character title has nothing useful to say about its subtype tag; piling derived complaints into the retry feedback makes the model fix the wrong thing |
| Universals stay typed on `Draft`; per-type fields live in `extras` | Title, description, paths, tags, relations and attachments are universal to every ADO type. Stringly-keying them would lose pydantic validation on the 90% of the payload that does not vary |
| `Draft.work_item_type` is required with no default | MCP is stateless, so a submit call must resolve the spec from the draft alone. A default would quietly post a Bug draft to the Product Backlog Item endpoint; a validation error is the better failure |
| One prompt shell composed from per-field partials | The alternative — one monolithic prompt per type — was already a byte-for-byte duplication problem with two prompts, and would be six near-copies with three types. Composition also makes prompt order data-driven |
| Composition fails loudly on an unresolved placeholder | A typo'd `{iteraton_path}` otherwise ships to the model verbatim, and the only symptom is a subtly worse extraction. `{findings}` and `{input}` are substituted after the check, because evidence can legitimately contain braces |
| Duplicate search spans types; append never does | Appending across types buries a report under the wrong type and dropping it loses it. Reporting the resemblance costs one line and loses nothing (§9.4) |
| Per-type ADO workflow is not modelled | State and reason transitions are ADO's business, and modelling them would duplicate rules the server already enforces, with no way to stay in step |
| `--check` verifies the spec against the live type | The process template is customised, so a spec that is right today can be wrong after a process edit. This turns a class of runtime HTTP 400s into a startup error |
| Deprecated `pbi_*` names kept rather than removed | The rename is not worth breaking an already-registered MCP client or someone's script over; the aliases are a few lines and carry a deprecation note |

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
