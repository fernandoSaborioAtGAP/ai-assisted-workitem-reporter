<!--
Call site: workitem_agent.witypes.resolve_prompt() via compose_extract_prompt()
Expected output: a field-rule block interpolated into extract_shell.md
Placeholders replaced before sending: (none)
version: 1.0.1
last_modified: 2026-08-17
-->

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
