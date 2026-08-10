<!--
Call site: workitem_agent.witypes.resolve_prompt() via compose_extract_prompt()
Expected output: a field-rule block interpolated into extract_shell.md
Placeholders replaced before sending: (none)
version: 1.0.1
last_modified: 2026-08-10
-->

**acceptance_criteria**
- Optional for a Feature. A Feature is often raised before its criteria are agreed, and inventing them here would put words in the team's mouth.
- Write criteria at the Feature's own altitude — the outcome a stakeholder could confirm — not the checks belonging to the individual items that will implement it.
- **Derive each item solely from information explicitly stated or directly implied by the input. Do not invent conditions not supported by the input.**
- Each item must be at least 5 words, and must describe a condition someone can test.
- Return `[]` if the input does not state what "done" looks like. An empty list is the honest answer and is not a failure.
- Do not write vague items like "It works correctly."
