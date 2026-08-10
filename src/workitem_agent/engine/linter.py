"""Deterministic output linter: deny-list checks on LLM-extracted draft.

See DESIGN §7.1.
"""

from __future__ import annotations

import re

from workitem_agent.models import Draft, LinterFinding, LinterResult
from workitem_agent.witypes.spec import WorkItemTypeSpec

# ── Compiled patterns ─────────────────────────────────────────────────────────

# Literal placeholder tokens — template variable names that should never appear
# verbatim in extracted output. Matches [Prepend], [SubType], etc.
# Does NOT match [Elekta-Mosaiq] or [Zero Stubs] — those are real values.
_PLACEHOLDER_RE = re.compile(
    r"\[(?:Prepend|SubType|PLACEHOLDER|YOUR[_ ]|INSERT)\b",
    re.IGNORECASE,
)

_APOLOGY_RES: list[re.Pattern[str]] = [
    re.compile(p, re.IGNORECASE)
    for p in [
        r"I cannot (?:complete|fulfill|process|do) this",
        r"\bAs an AI\b",
        r"I don'?t have enough information",
        r"I'?m (?:sorry|unable)",
        r"I apologize",
        r"I'?m not able to",
    ]
]

_TODO_RE = re.compile(r"\b(TODO|FIXME|XXX)\b")

_LEAKAGE_RES: list[re.Pattern[str]] = [
    re.compile(p, re.IGNORECASE)
    for p in [
        r"</prompt>",
        r"JSON schema:",
        r"Here is the JSON:",
        r"Here is the (?:extracted|structured) (?:JSON|output)",
    ]
]

_FENCE_START_RE = re.compile(r"^\s*```")

_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_REPLACEMENT_GLYPH = "�"


def _snippet(text: str, match: re.Match[str]) -> str:
    start = max(0, match.start() - 20)
    end = min(len(text), match.end() + 20)
    return text[start:end][:120]


def lint(draft: Draft, spec: WorkItemTypeSpec) -> LinterResult:
    """Check draft for known LLM failure modes. Returns LinterResult.

    Deterministic — no LLM calls, no network. The deny-list rules below are
    genuinely type-independent and stay non-configurable; the spec supplies only
    the *field set* they run over, plus which fields are required and which
    declare ``no_duplicate_items``. See DESIGN §7.1.
    """
    findings: list[LinterFinding] = []

    def add(field: str, rule: str, snippet: str) -> None:
        findings.append(LinterFinding(field=field, rule=rule, snippet=snippet[:120]))

    # One (field name, text) pair per scalar field and per list element.
    all_pairs = spec.text_pairs(draft.get)

    # ── Rule: empty / whitespace-only required fields ─────────────────────────
    for spec_field in spec.fields:
        if not spec_field.required or not spec_field.lintable:
            continue
        value = draft.get(spec_field.name)
        if spec_field.is_list():
            items = value if isinstance(value, list) else []
            if not items:
                add(spec_field.name, "empty_required_field", "[]")
            else:
                for item in items:
                    if not item or not str(item).strip():
                        add(spec_field.name, "empty_required_field", repr(item))
        elif not value or not str(value).strip():
            add(spec_field.name, "empty_required_field", repr(value))

    # ── Rule: literal placeholder tokens ─────────────────────────────────────
    for field, text in all_pairs:
        m = _PLACEHOLDER_RE.search(text)
        if m:
            add(field, "literal_placeholder", _snippet(text, m))

    # ── Rule: model apologies / refusals ─────────────────────────────────────
    for field, text in all_pairs:
        for pat in _APOLOGY_RES:
            m = pat.search(text)
            if m:
                add(field, "model_apology", _snippet(text, m))
                break  # one finding per field

    # ── Rule: bare TODO / FIXME / XXX ─────────────────────────────────────────
    for field, text in all_pairs:
        m = _TODO_RE.search(text)
        if m:
            add(field, "bare_todo", _snippet(text, m))

    # ── Rule: prompt-leakage markers ─────────────────────────────────────────
    for field, text in all_pairs:
        for pat in _LEAKAGE_RES:
            m = pat.search(text)
            if m:
                add(field, "prompt_leakage", _snippet(text, m))
                break
        # Also flag if the field value itself starts with a code fence
        if _FENCE_START_RE.match(text.strip()):
            add(field, "prompt_leakage", text.strip()[:40])

    # ── Rule: duplicated items in a list field that declares it ──────────────
    for spec_field in spec.fields:
        if "no_duplicate_items" not in spec_field.lint:
            continue
        value = draft.get(spec_field.name)
        seen: set[str] = set()
        for item in value if isinstance(value, list) else []:
            key = str(item).strip()
            if key in seen:
                add(spec_field.name, "duplicated_item", key[:120])
            else:
                seen.add(key)

    # ── Rule: control characters and replacement glyphs ──────────────────────
    for field, text in all_pairs:
        if _REPLACEMENT_GLYPH in text:
            idx = text.index(_REPLACEMENT_GLYPH)
            add(field, "replacement_glyph", text[max(0, idx - 10) : idx + 10])
        m = _CONTROL_RE.search(text)
        if m:
            add(field, "control_character", repr(text[max(0, m.start() - 5) : m.end() + 5]))

    return LinterResult(ok=len(findings) == 0, findings=findings)
