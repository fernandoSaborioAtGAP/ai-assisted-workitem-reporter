<!--
Call site: workitem_agent.engine.validator._check_description_quality()
Expected output: JSON object (no fences, no preamble) matching the schema below
Placeholders replaced before sending: {description}
version: 1.0.1
last_modified: 2026-08-10
-->

You are evaluating whether a Feature description gives a team enough information to plan the work and know when it is worth doing.

## Description to evaluate

{description}

## Task

Return ONLY a JSON object — no markdown fences, no explanation, no preamble.

Evaluate whether the description covers each of these three aspects:

1. **covers_what** — Does it describe the capability being asked for, as an outcome rather than an implementation? "Schedulers can print a day sheet" counts; "add a PrintDaySheet handler" only counts if the input framed it that way.
2. **covers_why** — Does it say why this is wanted? A problem it removes, a cost it avoids, a regulation it satisfies, or a goal it advances all count.
3. **covers_for_whom** — Does it identify who benefits? A role ("schedulers", "physicists"), a site, a customer, or an internal team all count.

```schema
{
  "covers_what": <bool>,
  "covers_why": <bool>,
  "covers_for_whom": <bool>,
  "missing_aspects": ["<aspect name>", ...],
  "suggested_prompt": "<single question to ask the user>"
}
```

## Rules

- `missing_aspects` lists the names of aspects that evaluated to false.
  Use these exact names: `"what capability is wanted"`, `"why it matters"`, `"who it is for"`.
  If all three are true, use an empty list `[]`.
- `suggested_prompt` must be a specific, actionable question targeting the FIRST item in `missing_aspects`.
  If `missing_aspects` is empty, use an empty string `""`.
- **Be practical, not pedantic.** "Schedulers waste ten minutes a day re-typing appointment notes that could be copied forward" covers all three aspects at once — do not require them under separate headings.
- **Do not penalize concise descriptions.** A two-sentence request that a planner could act on passes all three checks.
- **Do not ask for expected-vs-actual behaviour.** Nothing has been built yet, so there is no actual behaviour to compare against.
- Only mark an aspect as false if a team genuinely could not size or prioritise the work without that information.
