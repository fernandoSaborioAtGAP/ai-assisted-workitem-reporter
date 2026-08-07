"""Deterministic output linter: deny-list checks on LLM-extracted draft.

See DESIGN §7.1.
"""

from __future__ import annotations

import re

from workitem_agent.models import Draft, LinterFinding, LinterResult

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


def lint(draft: Draft) -> LinterResult:
    """Check draft for known LLM failure modes. Returns LinterResult.

    Deterministic — no LLM calls, no network. See DESIGN §7.1.
    """
    findings: list[LinterFinding] = []

    def add(field: str, rule: str, snippet: str) -> None:
        findings.append(LinterFinding(field=field, rule=rule, snippet=snippet[:120]))

    # Build flat list of (field_name, text_value) for multi-field passes
    scalar: list[tuple[str, str]] = [
        ("title", draft.title),
        ("description", draft.description),
    ]
    listed: list[tuple[str, str]] = [
        ("acceptance_criteria", item) for item in draft.acceptance_criteria
    ] + [("tags", tag) for tag in draft.tags]
    all_pairs = scalar + listed

    # ── Rule: empty / whitespace-only required fields ─────────────────────────
    for name, value in [("title", draft.title), ("description", draft.description)]:
        if not value or not value.strip():
            add(name, "empty_required_field", repr(value))

    if not draft.acceptance_criteria:
        add("acceptance_criteria", "empty_required_field", "[]")
    else:
        for item in draft.acceptance_criteria:
            if not item or not item.strip():
                add("acceptance_criteria", "empty_required_field", repr(item))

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

    # ── Rule: duplicated acceptance criteria ─────────────────────────────────
    seen: set[str] = set()
    for criterion in draft.acceptance_criteria:
        key = criterion.strip()
        if key in seen:
            add("acceptance_criteria", "duplicated_criterion", key[:120])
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
