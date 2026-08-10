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
| `frozen_extract.md` | `src/workitem_agent/prompts/extract.md` @ v1.1.1 |
| `frozen_extract_retry.md` | `src/workitem_agent/prompts/extract_retry.md` @ v1.1.1 |
| `frozen_tool_schema.json` | `extractor._PBI_TOOL` |

They are deliberately outside `src/workitem_agent/`, so `scripts/bump_prompts.py` does not
version-stamp them.
