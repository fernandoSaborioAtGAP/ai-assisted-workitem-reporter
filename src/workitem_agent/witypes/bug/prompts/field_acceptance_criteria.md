<!--
Call site: workitem_agent.witypes.resolve_prompt() via compose_extract_prompt()
Expected output: a field-rule block interpolated into extract_shell.md
Placeholders replaced before sending: (none)
version: 1.0.3
last_modified: 2026-08-11
-->

**acceptance_criteria**
- A list of strings, each describing a testable condition that must be true before the fix to this Bug is accepted.
- **Start from `expected_behavior`.** What should have happened is what the fix must deliver, so restate each expectation as a condition someone can verify. Overlap between the two fields is correct and expected — one describes the defect, the other describes the fix.
- **Derive each item solely from information explicitly stated or directly implied by the input. Do not invent conditions not supported by the input.**
- Minimum 1 item. Each item must be at least 5 words.
- Write as "Given/When/Then" or plain declarative statements ("The system does X when Y").
- Do not restate a repro step as a criterion, and do not write vague items like "It works correctly."
- If the input provides very little detail, write a single concise criterion that reflects the stated expected behaviour — do not pad with invented conditions.
