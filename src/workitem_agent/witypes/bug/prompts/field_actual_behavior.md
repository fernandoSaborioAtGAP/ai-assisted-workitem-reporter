<!--
Call site: workitem_agent.witypes.resolve_prompt() via compose_extract_prompt()
Expected output: a field-rule block interpolated into extract_shell.md
Placeholders replaced before sending: (none)
version: 1.0.3
last_modified: 2026-08-11
-->

**actual_behavior**
- A list of strings, each one thing that actually happens — the symptoms a reader would see on screen.
- **Only what the input states or directly implies.** Report the symptom, not a theory about its cause; a guess at the cause sends the engineer to the wrong file.
- One symptom per item: "An extra empty column is shown at the left", "The >> row-selector is missing from the header column".
- An input written with an `[Actual]` block gives you these almost verbatim. Preserve its wording rather than paraphrasing it into something vaguer.
- Each item must be at least 4 words. Do not restate a repro step here.
- Return an empty list `[]` when the input never states the observed behaviour. An empty value is expected and is not a failure — the section is simply omitted.
