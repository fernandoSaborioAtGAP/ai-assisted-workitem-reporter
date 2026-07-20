# Backlog

Ideas and potential improvements to consider for future implementation phases.

## Feature Ideas

1. **Force-add flag to bypass duplicate detection**
   When the agent rejects a PBI because it found a duplicate, add a CLI flag (e.g., `--force`) that lets the user override the duplicate check and submit the PBI anyway. Useful when the detected duplicate is a false positive or when intentional near-duplicate entries are desired.

2. **Auto-link weak-duplicate PBIs via description comment**
   When a weak-match duplicate is detected during PBI creation, automatically insert a note in the new PBI's description referencing the related existing PBI(s). This makes the relationship visible inside Azure DevOps without blocking the submission, helping teams track related or overlapping work items.

3. **Review tag generation — only add tags when explicitly specified**
   The agent currently adds tags too aggressively during PBI creation. Tags should not be inferred or auto-generated; they should only be included when the user explicitly names them in the input. Review the tagging logic and add a guard so that tag fields are left empty unless tag values are present in the source material.

4. **Per-invocation relation overrides (CLI flag + MCP `overrides`)** — _done_
   Both halves are implemented: (a) a single `--relations` CLI flag taking comma-separated `<relation>:<id>` pairs, e.g. `--relations "parent:792547,related:101"` (a bare `<id>` defaults to `related`), that replaces the configured relations for that invocation — an empty string clears all links; and (b) `core.draft()` now honors the `overrides` dict that `pbi_draft` already forwarded, so MCP callers can pass `overrides={"relations": [{"id": 792547, "relation": "parent"}]}`. Note the CLI uses one flag expressing multiple relations rather than the repeatable form originally sketched here. Extending `overrides`/precedence to other fields (`--area-path`/`--parent`, per DESIGN §4.3) is still pending.
