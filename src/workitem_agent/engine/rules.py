"""Rule primitives — the behaviour behind the names in ``witypes.spec.RULE_NAMES``.

Each primitive is a small pure function of (value, field, rule, context) that
returns zero or more findings. Nothing here imports ``anthropic`` or ``httpx``:
the one rule needing an LLM (``llm_description_quality``) calls a judge supplied
on the ``RuleContext``, so the whole layer is testable with no network and no
mocks.

The messages are deliberately byte-identical to the hand-written validator this
replaces, so the parity gate can diff old against new.

See DESIGN §6.2, §7.2-7.4.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from dataclasses import field as dc_field
from typing import TYPE_CHECKING

from workitem_agent.models import DescriptionQualityResult

if TYPE_CHECKING:
    from workitem_agent.witypes.spec import FieldSpec, RuleSpec, WorkItemTypeSpec

_TAG_RE = re.compile(r"^[A-Za-z0-9 ]+$")
_BRACKET_TAG_RE = re.compile(r"^\[([^\]]+)\](.*)$", re.DOTALL)

# ── Plain-terms opener (DESIGN §7.2) ─────────────────────────────────────────
# Deliberately loose: the heading may be <h2>/<h3>/<strong>, wrapped in <p>,
# numbered ("0."), colon-suffixed, or upper-cased, so strip tags and look for the
# phrase near the top of the visible text rather than matching an exact HTML
# shape. Warning-only: a false negative costs one stderr line, never a retry.
_TAG_STRIP_RE = re.compile(r"<[^>]+>")
_PLAIN_TERMS_HEAD_CHARS = 400
_PLAIN_TERMS_RE = re.compile(r"\bin\s+plain\s+(?:terms|english|language)\b", re.IGNORECASE)


def has_plain_terms_opening(description: str) -> bool:
    """True if the description opens with a plain-language 'In plain terms' section."""
    head = _TAG_STRIP_RE.sub(" ", description)[:_PLAIN_TERMS_HEAD_CHARS]
    return bool(_PLAIN_TERMS_RE.search(head))


#: (message, suggestion) — suggestion None means "no suggestion".
Finding = tuple[str, str | None]


@dataclass
class RuleContext:
    """Everything a primitive may consult beyond the value being checked.

    Deliberately plain values rather than an ``AgentConfig``, so this layer does
    not depend on the shape of the config file.
    """

    spec: WorkItemTypeSpec
    title_prepend: str = ""
    require_subtype_tag: bool = True
    quality_judge: Callable[[str], DescriptionQualityResult] | None = None
    """Injected by the validator. None disables ``llm_description_quality``."""

    warnings: list[str] = dc_field(default_factory=list)
    """Out-of-band notes a primitive could not express as a field finding."""


RuleFn = Callable[[object, "FieldSpec", "RuleSpec", RuleContext], list[Finding]]


# ── helpers ───────────────────────────────────────────────────────────────────


def _as_text(value: object) -> str:
    return "" if value is None else str(value)


def _as_items(value: object) -> list[str]:
    if isinstance(value, list):
        return [str(v) for v in value]
    return [] if value is None else [str(value)]


def _finish(rule: RuleSpec, ctx: RuleContext, message: str, suggestion: str | None) -> Finding:
    """Apply any spec-level message/suggestion override and render ``{label}``."""
    msg = ctx.spec.render(rule.message) if rule.message else message
    if rule.suggestion:
        sug: str | None = ctx.spec.render(rule.suggestion)
    else:
        sug = ctx.spec.render(suggestion) if suggestion else suggestion
    return msg, sug


# ── primitives ────────────────────────────────────────────────────────────────


def length_between(
    value: object, field: FieldSpec, rule: RuleSpec, ctx: RuleContext
) -> list[Finding]:
    text = _as_text(value).strip()
    lo, hi = rule.min, rule.max  # type: ignore[union-attr]
    if lo <= len(text) <= hi:
        return []
    return [
        _finish(
            rule,
            ctx,
            f"{field.resolved_label()} must be {lo}-{hi} characters (got {len(text)})",
            None,
        )
    ]


def bracket_subtype_after_prepend(
    value: object, field: FieldSpec, rule: RuleSpec, ctx: RuleContext
) -> list[Finding]:
    if not ctx.require_subtype_tag:
        return []
    text = _as_text(value).strip()
    prepend = ctx.title_prepend.strip()
    remainder = text[len(prepend) :].strip() if text.startswith(prepend) else text
    match = _BRACKET_TAG_RE.match(remainder)
    if match and match.group(2).strip():
        return []
    return [_finish(rule, ctx, f"{field.resolved_label()} must contain a subtype tag", None)]


def min_chars(value: object, field: FieldSpec, rule: RuleSpec, ctx: RuleContext) -> list[Finding]:
    text = _as_text(value).strip()
    lo = rule.min  # type: ignore[union-attr]
    if len(text) >= lo:
        return []
    return [
        _finish(
            rule,
            ctx,
            f"{field.resolved_label()} must be at least {lo} characters (got {len(text)})",
            None,
        )
    ]


def plain_terms_opener(
    value: object, field: FieldSpec, rule: RuleSpec, ctx: RuleContext
) -> list[Finding]:
    if has_plain_terms_opening(_as_text(value).strip()):
        return []
    return [
        _finish(
            rule, ctx, f"{field.resolved_label()} does not open with a plain-terms section", None
        )
    ]


def llm_description_quality(
    value: object, field: FieldSpec, rule: RuleSpec, ctx: RuleContext
) -> list[Finding]:
    """Delegate to the injected judge. A judge that raises is the caller's problem."""
    if ctx.quality_judge is None:
        return []
    quality = ctx.quality_judge(_as_text(value).strip())
    if not quality.missing_aspects:
        return []
    return [
        _finish(
            rule,
            ctx,
            f"{field.resolved_label()} is missing: {', '.join(quality.missing_aspects)}",
            quality.suggested_prompt or None,
        )
    ]


def non_empty_list(
    value: object, field: FieldSpec, rule: RuleSpec, ctx: RuleContext
) -> list[Finding]:
    if any(item.strip() for item in _as_items(value)):
        return []
    return [_finish(rule, ctx, f"At least one {field.item_label.lower()} is required.", None)]


def min_words_each(
    value: object, field: FieldSpec, rule: RuleSpec, ctx: RuleContext
) -> list[Finding]:
    n = rule.n  # type: ignore[union-attr]
    out: list[Finding] = []
    for i, item in enumerate(_as_items(value)):
        if len(item.split()) < n:
            out.append(
                _finish(
                    rule,
                    ctx,
                    f"{field.item_label} {i + 1} has fewer than {n} words: {item!r}",
                    None,
                )
            )
    return out


def non_empty_string(
    value: object, field: FieldSpec, rule: RuleSpec, ctx: RuleContext
) -> list[Finding]:
    if _as_text(value).strip():
        return []
    return [_finish(rule, ctx, f"{field.name} is required", None)]


def tag_charset(value: object, field: FieldSpec, rule: RuleSpec, ctx: RuleContext) -> list[Finding]:
    max_len = rule.max_len  # type: ignore[union-attr]
    out: list[Finding] = []
    for item in _as_items(value):
        if len(item) > max_len or not _TAG_RE.match(item):
            out.append(
                _finish(
                    rule,
                    ctx,
                    f"Tag {item!r} is too long or contains invalid characters "
                    f"(max {max_len}, alphanumeric + spaces only)",
                    None,
                )
            )
    return out


#: Name → implementation. Must cover exactly ``witypes.spec.RULE_NAMES``.
RULE_FNS: dict[str, RuleFn] = {
    "length_between": length_between,
    "bracket_subtype_after_prepend": bracket_subtype_after_prepend,
    "min_chars": min_chars,
    "plain_terms_opener": plain_terms_opener,
    "llm_description_quality": llm_description_quality,
    "non_empty_list": non_empty_list,
    "min_words_each": min_words_each,
    "non_empty_string": non_empty_string,
    "tag_charset": tag_charset,
}
