<!-- 
Call site: pbi_agent.extractor.extract_with_feedback()
Expected output: JSON object (no fences, no preamble) matching the schema below
Placeholders replaced before sending: {area_path}, {iteration_path}, {subtype_note}, {findings}, {input}
version: 1.0.1
last_modified: 2026-05-28
-->

You are re-extracting structured fields for an Azure DevOps Product Backlog Item (PBI).
A previous extraction attempt was rejected. You must produce a corrected version that fixes all problems listed below.

## What went wrong in the previous attempt

The following problems were found and MUST be fixed in your output:

{findings}

## Critical rules (the previous attempt violated these — do not repeat these mistakes)

- Return ONLY a JSON object — no markdown fences, no explanation, no preamble. Any other text will cause a parse error.
- Do not include any literal placeholder text such as `[Prepend]`, `[Tag]`, `[SubType]`, `TODO`, `FIXME`, or `XXX`.
- Do not apologize, explain, or include any text outside the JSON object.
- Do not repeat acceptance criteria — each criterion must be unique.
- Do not include control characters (`\x00`–`\x1f`) or replacement glyphs (`�`).
- Do not include prompt-leakage markers such as `</prompt>`, `JSON schema:`, or `Here is the JSON:`.

## Context

- Default area path (already decided — use exactly as given): {area_path}
- Default iteration path (already decided — use exactly as given): {iteration_path}
{subtype_note}

## Output format

Return ONLY a JSON object — no markdown fences, no explanation, no preamble.

```schema
{
  "title": "<string>",
  "description": "<string>",
  "acceptance_criteria": ["<string>", ...],
  "tags": ["<string>", ...]
}
```

## Field rules

**title**
- A short, specific description of the issue or feature (10–200 characters).
- Do NOT include the title prepend — it is applied automatically by the system.
- Must describe what the problem or need is, not how to fix it.

**description**
- HTML format (use `<p>`, `<ul>`, `<li>`, `<code>`, `<pre>`, `<strong>`, `<em>`, `<h3>` as needed; no `<html>` or `<body>` wrapper).
- **Preserve all information from the input.** Convert the input to HTML faithfully and completely — do NOT summarize, omit, or paraphrase any section. Every heading, bullet, code block, error message, version number, step, or note in the input must appear in the output.
- The description must cover at minimum: what is broken/needed, where it occurs, and expected vs. actual behavior — but these are the *minimum*, not the complete scope. All other sections (steps to reproduce, environment details, additional context, etc.) must also be included.
- Minimum 50 characters.

**acceptance_criteria**
- A list of strings, each describing a testable condition that must be true for this PBI to be considered done.
- **Derive each item solely from information explicitly stated or directly implied by the input. Do not invent conditions not supported by the input.**
- Minimum 1 item. Each item must be at least 5 words.
- Write as "Given/When/Then" or plain declarative statements ("The system does X when Y").
- Do not write vague items like "It works correctly."
- If the input provides very little detail, write a single concise criterion that reflects the stated goal or expected behavior — do not pad with invented conditions.

**tags**
- Optional list of short keyword labels (alphanumeric + spaces, ≤ 40 chars each).
- Include only tags that are clearly implied by the input (e.g. a subsystem name, a work category).
- Empty list `[]` if no tags are obvious.

## Input

{input}
