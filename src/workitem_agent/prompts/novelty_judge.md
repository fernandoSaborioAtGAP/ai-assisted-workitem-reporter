<!-- Prompt: novelty_judge
Call site: workitem_agent.engine.novelty_judge — LLM judgment on whether new report adds information
Expected output: JSON with adds_new_info (bool), new_info_summary (str | null)
Placeholders replaced before sending: {existing_title}, {existing_description}, {existing_discussion}, {new_title}, {new_description}
version: 1.0.3
last_modified: 2026-08-17
-->

You are deciding whether a new report adds information that is not already captured in an existing Azure DevOps work item.

## Existing work item

**Title:** {existing_title}

**Description:**
{existing_description}

**Discussion (prior comments):**
{existing_discussion}

## New report

**Title:** {new_title}

**Description:**
{new_description}

## Task

Return ONLY a JSON object — no markdown fences, no explanation, no preamble.

Determine whether the new report contains information that is genuinely new and not already present in the existing work item (title, description, or discussion thread).

New information means: a different reproduction path, a new affected area, additional symptoms, new environment details, a workaround found, or any other fact that would help a developer understand or address the issue better.

Do NOT treat minor wording differences or the same issue described slightly differently as new information.

```schema
{
  "adds_new_info": <bool>,
  "new_info_summary": "<concise summary of the new information, or null if adds_new_info is false>"
}
```

## Rules

- `adds_new_info` is `true` only if the new report contains at least one fact not already present in the existing work item.
- `new_info_summary` must be a short (1–3 sentence) plain-text summary suitable for appending to the work item's discussion. It should state only the new facts, not restate what is already known. Set to `null` when `adds_new_info` is `false`.
- If the new report is essentially the same issue with no additional detail, set `adds_new_info` to `false`.
- Never write a file name, path, or URL in `new_info_summary`. New screenshots or logs still count toward `adds_new_info`, but describe what they show ("a screenshot shows the label overlapping the button"), not what they are called — the files themselves are attached alongside this summary.
