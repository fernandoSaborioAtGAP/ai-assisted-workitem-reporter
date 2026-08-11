<!--
Call site: workitem_agent.witypes.resolve_prompt() via compose_extract_prompt()
Expected output: a field-rule block interpolated into extract_shell.md
Placeholders replaced before sending: (none)
version: 1.0.3
last_modified: 2026-08-11
-->

**expected_behavior**
- A list of strings, each one observable outcome the reader should have seen instead of the defect.
- **Only what the input states or directly implies.** If it says the screen should match the legacy one, say that — do not expand it into a list of specific controls nobody claimed.
- Write outcomes, not actions: "The grid shows the same columns as the legacy screen", not "Check the columns".
- An input written with an `[Expected]` block gives you these almost verbatim. Preserve its wording rather than paraphrasing it into something vaguer.
- Each item must be at least 4 words. Do not restate a repro step here.
- Return an empty list `[]` when the input never says what should have happened. An empty value is expected and is not a failure — the section is simply omitted.
