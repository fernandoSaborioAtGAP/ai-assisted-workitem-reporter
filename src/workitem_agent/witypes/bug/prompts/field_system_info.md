<!--
Call site: workitem_agent.witypes.resolve_prompt() via compose_extract_prompt()
Expected output: a field-rule block interpolated into extract_shell.md
Placeholders replaced before sending: (none)
version: 1.0.1
last_modified: 2026-08-10
-->

**system_info**
- HTML format, same tag vocabulary as the description.
- The environment the defect was observed in: build or version number, browser, operating system, database, deployment or site, user role — whichever of these the input actually states.
- **Only what the input states.** Never guess a version, a browser or an OS. This field exists so an engineer can reproduce on the right machine; an invented value sends them to the wrong one.
- Return an empty string `""` if the input says nothing about the environment. An empty value is expected and is not a failure — the field is simply omitted.
