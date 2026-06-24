# Backlog

Ideas and potential improvements to consider for future implementation phases.

## Feature Ideas

1. **Force-add flag to bypass duplicate detection**
   When the agent rejects a PBI because it found a duplicate, add a CLI flag (e.g., `--force`) that lets the user override the duplicate check and submit the PBI anyway. Useful when the detected duplicate is a false positive or when intentional near-duplicate entries are desired.

2. **Auto-link weak-duplicate PBIs via description comment**
   When a weak-match duplicate is detected during PBI creation, automatically insert a note in the new PBI's description referencing the related existing PBI(s). This makes the relationship visible inside Azure DevOps without blocking the submission, helping teams track related or overlapping work items.

3. **Review tag generation — only add tags when explicitly specified**
   The agent currently adds tags too aggressively during PBI creation. Tags should not be inferred or auto-generated; they should only be included when the user explicitly names them in the input. Review the tagging logic and add a guard so that tag fields are left empty unless tag values are present in the source material.

4. **Per-invocation relation overrides (CLI flag + MCP `overrides`)** — _pending_
   Relations (`[defaults].relations`) can currently only be set in the config file; there is no way to add or change them for a single run. Two gaps to close: (a) add a repeatable CLI flag, e.g. `--relation parent:792547 --relation related:101`, that overrides/extends the configured relations for that invocation; and (b) actually apply the `overrides` dict that `pbi_draft` already accepts — it is presently declared in `core.draft()` but ignored, so MCP callers cannot override relations (or any other field) per call except by editing the draft dict before `pbi_submit`. Wiring `overrides` would also retroactively enable the `--area-path`/`--parent`-style precedence that DESIGN §4.3 describes.
