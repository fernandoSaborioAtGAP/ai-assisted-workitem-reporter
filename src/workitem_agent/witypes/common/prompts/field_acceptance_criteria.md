<!--
Call site: workitem_agent.witypes.resolve_prompt() via compose_extract_prompt()
Expected output: a field-rule block interpolated into extract_shell.md
Placeholders replaced before sending: (none)
version: 1.0.0
last_modified: 2026-08-07
-->

**acceptance_criteria**
- A list of strings, each describing a testable condition that must be true for this PBI to be considered done.
- **Derive each item solely from information explicitly stated or directly implied by the input. Do not invent conditions not supported by the input.**
- Minimum 1 item. Each item must be at least 5 words.
- Write as "Given/When/Then" or plain declarative statements ("The system does X when Y").
- Do not write vague items like "It works correctly."
- If the input provides very little detail, write a single concise criterion that reflects the stated goal or expected behavior — do not pad with invented conditions.
