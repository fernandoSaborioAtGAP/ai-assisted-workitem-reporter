<!--
Call site: workitem_agent.witypes.resolve_prompt() via compose_extract_prompt()
Expected output: the whole extractor prompt; JSON shape is enforced by the tool schema
Placeholders replaced before sending: {type_block}, {retry_block}, {area_path}, {iteration_path}, {subtype_note}, {field_rules}, {findings}, {input}
version: 1.0.3
last_modified: 2026-08-10
-->

{type_block}

{retry_block}## Context

- Default area path (already decided — use exactly as given): {area_path}
- Default iteration path (already decided — use exactly as given): {iteration_path}
{subtype_note}

## Field rules

{field_rules}

## Input

{input}
