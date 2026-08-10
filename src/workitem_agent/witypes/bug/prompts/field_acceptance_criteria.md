<!--
Call site: workitem_agent.witypes.resolve_prompt() via compose_extract_prompt()
Expected output: a field-rule block interpolated into extract_shell.md
Placeholders replaced before sending: (none)
version: 1.0.1
last_modified: 2026-08-10
-->

**acceptance_criteria**
- Optional for a Bug. The repro steps already define "done": the fix works when following them no longer produces the wrong behaviour.
- Return `[]` unless the input states a condition the repro steps do not already cover — for example a regression that must stay fixed, data that must not be altered, or behaviour required of a related screen.
- **Derive each item solely from information explicitly stated or directly implied by the input. Do not invent conditions not supported by the input.**
- Each item must be at least 5 words, and must describe a condition someone can test.
- Do not restate a repro step as a criterion, and do not write vague items like "It works correctly."
