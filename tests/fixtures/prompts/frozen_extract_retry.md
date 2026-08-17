<!-- 
Call site: workitem_agent.engine.extractor.extract_with_feedback()
Expected output: tool_use call to extract_pbi (JSON enforced by API)
Placeholders replaced before sending: {area_path}, {iteration_path}, {subtype_note}, {tags_note}, {findings}, {input}
version: 1.1.1
last_modified: 2026-08-06
-->

You are re-extracting structured fields for an Azure DevOps Product Backlog Item (PBI).
A previous extraction attempt was rejected. You must produce a corrected version that fixes all problems listed below.

## What went wrong in the previous attempt

The following problems were found and MUST be fixed in your output:

{findings}

## Critical rules (the previous attempt violated these — do not repeat these mistakes)

- Do not include any literal placeholder text such as `[Prepend]`, `[Tag]`, `[SubType]`, `TODO`, `FIXME`, or `XXX`.
- Do not repeat acceptance criteria — each criterion must be unique.
- Do not include control characters (`\x00`–`\x1f`) or replacement glyphs (`�`).
## Context

- Default area path (already decided — use exactly as given): {area_path}
- Default iteration path (already decided — use exactly as given): {iteration_path}
{subtype_note}

## Field rules

**title**
- A short, specific description of the issue or feature (10–200 characters).
- Do NOT include the title prepend — it is applied automatically by the system.
- Must describe what the problem or need is, not how to fix it.

**description**
- HTML format (use `<p>`, `<ul>`, `<li>`, `<code>`, `<pre>`, `<strong>`, `<em>`, `<h3>` as needed; no `<html>` or `<body>` wrapper).
- The input may contain several files, each introduced by a `# file: <path>` header.
- **Open with a plain-terms section** — emit exactly `<h3>In plain terms</h3>` followed by exactly one `<p>` of 2–4 sentences, as the first two elements of the description: what goes wrong from the user's point of view, and what is causing it underneath (cause → effect). If the input does not establish a cause, say so plainly. This is an *introduction to* the report, never a replacement for any part of it — and it is the only content you may add; everything after it is a faithful conversion of the input.
- **Keep that paragraph in layman terms** — write for someone who has not seen the code: no `file:line` citations, no class, method, property, table, column or field names, no `<code>` spans, no file or path names, no Clarion/C#/SQL/migration jargon, no acronyms the issue reporter would not use. Prefer "the date box keeps showing yesterday's date" over naming the control and the helper that formats it.
- **Reuse, don't duplicate** — if the input already opens with a plain-terms section (a heading such as `## 0. In plain terms`, or an equivalent plain-language intro), convert that text into this section, tightened to 2–4 sentences if it is longer. Never emit two plain-terms sections, and never repeat it further down.
- **Primary narrative** — the main report or issue write-up (e.g. `report.md`, the issue description): **preserve it faithfully and completely.** Convert it to HTML — do NOT summarize, omit, or paraphrase its headings, bullets, steps, error messages, version numbers, or notes.
- **Attachments** — the input may contain `[Image attached: <name>]` or `[Attachment: <name>](<url>)` markers. Refer to what they show in generic terms ("a screenshot of the Report Navigator shows the overlapping label"), and **never write the file name, the URL, or an image/link tag** — the system embeds the images itself after extraction. Do not add a "Screenshots" or "Evidence" section listing them.
- **Supporting evidence** — grep/search output, diffs, logs, and code files (typically files under an `evidence/` path, or large data dumps): do **NOT** reproduce these in full. Briefly state what each shows and include only the most relevant short excerpts inside `<pre><code>` blocks. Keep the description a readable ticket, not a paste of the whole corpus.
- The description must cover at minimum: what is broken/needed, where it occurs, and expected vs. actual behavior — but these are the *minimum*, not the complete scope. All other sections of the primary narrative (steps to reproduce, environment details, additional context, etc.) must also be included.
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
{tags_note}

## Input

{input}
