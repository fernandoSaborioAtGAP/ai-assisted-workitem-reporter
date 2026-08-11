"""Value shapers — turn a draft field value into the value ADO expects.

Named in ``witypes/*/spec.toml`` via ``shaper = "..."``. Keeping these separate
from the rules means a type can reuse "list of strings rendered as a bulleted
HTML list" for acceptance criteria, repro steps, or anything else without the
patch builder growing a branch per field.

See DESIGN §10.5.
"""

from __future__ import annotations

from collections.abc import Callable

#: A shaper receives the raw draft value and returns the ADO field value.
Shaper = Callable[[object], str | int]


def _items(value: object) -> list[str]:
    if isinstance(value, list):
        return [str(v) for v in value]
    return [] if value is None else [str(value)]


def text(value: object) -> str:
    """Plain string, unchanged."""
    return "" if value is None else str(value)


def html(value: object) -> str:
    """HTML passthrough. ADO stores the markup as given."""
    return "" if value is None else str(value)


def html_ul_li(value: object) -> str:
    """List of strings rendered as ``<ul><li>…</li></ul>``.

    Emits ``<ul></ul>`` for an empty list, matching how acceptance criteria have
    always been written.
    """
    return "<ul>" + "".join(f"<li>{item}</li>" for item in _items(value)) + "</ul>"


def html_sections(value: object) -> str:
    """``(heading, value)`` pairs rendered as headed HTML sections.

    A blank heading emits no heading element, for a section whose value already
    carries its own markup. Lists go through ``html_ul_li``, everything else
    through ``html``. Sections are dropped upstream when empty, so anything
    arriving here is rendered.
    """
    if not isinstance(value, list):
        return html(value)
    parts: list[str] = []
    for heading, section in value:
        if heading:
            parts.append(f"<h3>{heading}</h3>")
        parts.append(html_ul_li(section) if isinstance(section, list) else html(section))
    return "".join(parts)


def semicolon_join(value: object) -> str:
    """List of strings joined the way ``System.Tags`` expects."""
    return "; ".join(_items(value))


def integer(value: object) -> int:
    """Numeric field such as Priority or Business Value."""
    return int(str(value).strip())


#: Name → implementation. Every ``shaper`` named by a spec must appear here.
SHAPERS: dict[str, Shaper] = {
    "text": text,
    "html": html,
    "html_ul_li": html_ul_li,
    "html_sections": html_sections,
    "semicolon_join": semicolon_join,
    "integer": integer,
}
