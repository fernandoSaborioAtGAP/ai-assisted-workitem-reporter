<!--
Call site: workitem_agent.witypes.resolve_prompt() via compose_extract_prompt()
Expected output: the re-extraction preamble interpolated into extract_shell.md
Placeholders replaced before sending: {findings}
version: 1.0.3
last_modified: 2026-08-10
-->

A previous extraction attempt was rejected. You must produce a corrected version that fixes all problems listed below.

## What went wrong in the previous attempt

The following problems were found and MUST be fixed in your output:

{findings}

## Critical rules (the previous attempt violated these — do not repeat these mistakes)

- Do not include any literal placeholder text such as `[Prepend]`, `[Tag]`, `[SubType]`, `TODO`, `FIXME`, or `XXX`.
- Do not repeat acceptance criteria — each criterion must be unique.
- Do not include control characters (`\x00`–`\x1f`) or replacement glyphs (`�`).
