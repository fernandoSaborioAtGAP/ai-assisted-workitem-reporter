# Backlog

Ideas and potential improvements to consider for future implementation phases.

## Feature Ideas

1. **Force-add flag to bypass duplicate detection**
   When the agent rejects a work item because it found a duplicate, add a CLI flag (e.g., `--force`) that lets the user override the duplicate check and submit anyway. Useful when the detected duplicate is a false positive or when intentional near-duplicate entries are desired.

2. **Plain-terms register audit (warning-only)**
   The validator currently checks only that the `In plain terms` opener is *present* (DESIGN §7.2), not that the paragraph is actually written in layman terms — a model could emit the heading and then fill it with class names and `file:line` citations. A small LLM judge could rate the paragraph's register and warn when it reads like the technical narrative. It must stay non-blocking and must **not** be folded into the description-quality check (§7.3): that check's `missing_aspects` produces a blocking error, which would let a fully-evidenced work item be lost over an intro paragraph's phrasing.

## Cut from the multi-type v1

Deliberately out of scope for the Bug/Feature work, recorded here so the reasoning
is not re-litigated from scratch.

3. **Type inference from evidence.** The type is an explicit `--type` choice. Guessing
   it would make the most consequential decision in the run the least visible one,
   and a wrong guess writes to the wrong ADO endpoint.
4. **`Task` and `Epic`.** `Task` is the intended first post-v1 exercise of the seam —
   adding it should touch `witypes/task/` and fixtures only, and if it does not, the
   seam has decayed.
5. **User-authored specs and user rule overrides.** Config tunes shipped types
   (`[types.<slug>]`); it cannot define a new type or invent a rule. The rule
   vocabulary is a closed union on purpose, so an unknown rule fails at spec load
   rather than mid-run.
6. **LLM extraction of `Severity` / `Priority` / `BusinessValue` / `TimeCriticality`.**
   These are refinement-time judgements the team makes together — the same rationale
   DESIGN §6 already uses to exclude `effort`. Fixed values are available today via
   `[types.<slug>.constants]`.
7. **Per-type embedding config, telemetry files and report templates.** One embedding
   model, one telemetry stream and one report format across all types until there is
   evidence they need to diverge.
8. **Making the linter's universal deny-list per-type configurable.** Placeholder text,
   model apologies, prompt leakage and control characters are wrong in every type;
   configurability would only create a way to switch off a check that should never
   be off.
9. **Relation type-pair validation.** ADO already rejects invalid link pairs at create
   time (DESIGN §10.6), so a local model of the rules would be a second source of
   truth that can only drift.
10. **`cross_type_matches` on the appended/no-action responses.** Phase 6 reports
    cross-type matches only on `SubmitResponseCreated`. When a same-type match takes
    over the submission, the response is about that append; surfacing unrelated
    resemblances there would bury the thing the user needs to read.

## Closed

- **Per-invocation relation overrides (CLI flag + MCP `overrides`)** — delivered. `--relations` takes comma-separated `<relation>:<id>` pairs and replaces `[defaults].relations` for that run (empty string clears all links); `core.draft()` honors `overrides["relations"]` for MCP callers. Extending overrides to `--area-path`/`--parent` (DESIGN §4.3) is still open.
- **Review tag generation — only add tags when explicitly specified** — delivered. `ExtractionConfig.infer_tags` defaults to `False`, and `extractor._tags_note` then instructs the model to include only tags explicitly stated in the input and to return `[]` otherwise.
- **Auto-link weak-duplicate work items** — superseded by the multi-type design's cross-type
  duplicate handling: a strong match of a *different* type never appends, and is instead
  surfaced as a cross-type match with an optional `related` link
  (`[duplicate_detection].link_cross_type_matches`). See DESIGN §10.4.
