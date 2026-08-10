<!-- 
Call site: workitem_agent.engine.validator._check_description_quality()
Expected output: JSON object (no fences, no preamble) matching the schema below
Placeholders replaced before sending: {description}
version: 1.0.3
last_modified: 2026-08-10
-->

You are evaluating whether a PBI (Product Backlog Item) description gives a developer enough information to understand the problem and act on it.

## Description to evaluate

{description}

## Task

Return ONLY a JSON object — no markdown fences, no explanation, no preamble.

Evaluate whether the description covers each of these three aspects:

1. **covers_what** — Does it describe what is broken or what is needed? A symptom, error message, or feature request counts.
2. **covers_where** — Does it describe where the problem occurs? This can be a screen name, module, API endpoint, configuration file, workflow step, or any other location indicator.
3. **covers_expected_vs_actual** — Does it describe both what was expected and what actually happened? This can be explicit ("Expected: X, Actual: Y") or implicit ("crashes" implies actual=crash, expected=no crash).

```schema
{
  "covers_what": <bool>,
  "covers_where": <bool>,
  "covers_expected_vs_actual": <bool>,
  "missing_aspects": ["<aspect name>", ...],
  "suggested_prompt": "<single question to ask the user>"
}
```

## Rules

- `missing_aspects` lists the names of aspects that evaluated to false.
  Use these exact names: `"what is broken or needed"`, `"where it occurs"`, `"expected vs actual behavior"`.
  If all three are true, use an empty list `[]`.
- `suggested_prompt` must be a specific, actionable question targeting the FIRST item in `missing_aspects`.
  If `missing_aspects` is empty, use an empty string `""`.
- **Be practical, not pedantic.** A description that says "the login page crashes when submitting an empty password" implicitly covers all three aspects — do not require explicit "Expected:" / "Actual:" labels.
- **Do not penalize concise descriptions.** A one-sentence bug report that is clear to a developer passes all three checks.
- Only mark an aspect as false if a developer genuinely could not understand or reproduce the issue without that information.
