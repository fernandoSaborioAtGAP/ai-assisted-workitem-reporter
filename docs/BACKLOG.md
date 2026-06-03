# Backlog

Ideas and potential improvements to consider for future implementation phases.

## Feature Ideas

1. **Force-add flag to bypass duplicate detection**
   When the agent rejects a PBI because it found a duplicate, add a CLI flag (e.g., `--force`) that lets the user override the duplicate check and submit the PBI anyway. Useful when the detected duplicate is a false positive or when intentional near-duplicate entries are desired.

2. **Auto-link weak-duplicate PBIs via description comment**
   When a weak-match duplicate is detected during PBI creation, automatically insert a note in the new PBI's description referencing the related existing PBI(s). This makes the relationship visible inside Azure DevOps without blocking the submission, helping teams track related or overlapping work items.

3. **Review tag generation — only add tags when explicitly specified**
   The agent currently adds tags too aggressively during PBI creation. Tags should not be inferred or auto-generated; they should only be included when the user explicitly names them in the input. Review the tagging logic and add a guard so that tag fields are left empty unless tag values are present in the source material.
