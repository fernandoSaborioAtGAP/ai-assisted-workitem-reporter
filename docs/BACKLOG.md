# Backlog

Ideas and potential improvements to consider for future implementation phases.

## Feature Ideas

1. **Force-add flag to bypass duplicate detection**
   When the agent rejects a work item because it found a duplicate, add a CLI flag (e.g., `--force`) that lets the user override the duplicate check and submit anyway. Useful when the detected duplicate is a false positive or when intentional near-duplicate entries are desired.

2. **Plain-terms register audit (warning-only)**
   The validator currently checks only that the `In plain terms` opener is *present* (DESIGN §7.2), not that the paragraph is actually written in layman terms — a model could emit the heading and then fill it with class names and `file:line` citations. A small LLM judge could rate the paragraph's register and warn when it reads like the technical narrative. It must stay non-blocking and must **not** be folded into the description-quality check (§7.3): that check's `missing_aspects` produces a blocking error, which would let a fully-evidenced work item be lost over an intro paragraph's phrasing.

## Closed

- **Per-invocation relation overrides (CLI flag + MCP `overrides`)** — delivered. `--relations` takes comma-separated `<relation>:<id>` pairs and replaces `[defaults].relations` for that run (empty string clears all links); `core.draft()` honors `overrides["relations"]` for MCP callers. Extending overrides to `--area-path`/`--parent` (DESIGN §4.3) is still open.
- **Review tag generation — only add tags when explicitly specified** — delivered. `ExtractionConfig.infer_tags` defaults to `False`, and `extractor._tags_note` then instructs the model to include only tags explicitly stated in the input and to return `[]` otherwise.
- **Auto-link weak-duplicate work items** — superseded by the multi-type design's cross-type
  duplicate handling: a strong match of a *different* type never appends, and is instead
  surfaced as a cross-type match with an optional `related` link
  (`[duplicate_detection].link_cross_type_matches`). See DESIGN §10.4.
