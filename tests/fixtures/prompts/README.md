# Frozen extractor prompt fixtures

Captured from `src/workitem_agent/prompts/` at the start of Phase 3A, immediately before the
monolithic prompts were replaced by composed partials under
`src/workitem_agent/witypes/*/prompts/`.

These files are the **parity oracle** for prompt composition: `tests/unit/test_prompt_composition.py`
asserts that the composed Product Backlog Item prompt still carries every field-rule bullet the
frozen prompt carried. Do not edit them to make a test pass — a diff here means the composed
prompt drifted, which is the thing the fixture exists to catch.

| File | Source |
|---|---|
| `frozen_extract.md` | `src/workitem_agent/prompts/extract.md` @ v1.1.1, superseded — see below |
| `frozen_extract_retry.md` | `src/workitem_agent/prompts/extract_retry.md` @ v1.1.1, superseded — see below |
| `frozen_tool_schema.json` | `extractor._PBI_TOOL` |

## Deliberate supersedes

The baseline is re-captured only when the parent repo (`ai-assisted-pbi-reporter`, the monolithic
PBI-only tool these were frozen from) changes the prompt for a reason that must also hold here.
That keeps the oracle meaning "we still match the parent" rather than "we still match whatever we
last wrote". Each re-capture is listed here and called out in its commit message.

| When | Change | Why |
|---|---|---|
| Port of parent `138feac` | Added the **Attachments** bullet to the `description` field rules, between *Primary narrative* and *Supporting evidence* | The parent's fix for attachment file names leaking into LLM prose. Ported here into `witypes/common/prompts/field_description.md`, so the composed prompt legitimately gains the bullet. |

They are deliberately outside `src/workitem_agent/`, so `scripts/bump_prompts.py` does not
version-stamp them.
