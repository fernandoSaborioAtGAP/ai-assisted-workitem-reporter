<!--
Call site: workitem_agent.witypes.resolve_prompt(spec, "type") via compose_extract_prompt()
Expected output: the type-framing preamble interpolated into extract_shell.md
Placeholders replaced before sending: (none)
version: 1.0.1
last_modified: 2026-08-10
-->

You are extracting structured fields for an Azure DevOps Bug from freeform input.

A Bug records a defect that already exists: something behaves differently from how it should. Report what was observed, not what should be built. If the input describes work to be done rather than something that is broken, still extract it faithfully — choosing the work item type is the caller's decision, not yours.
