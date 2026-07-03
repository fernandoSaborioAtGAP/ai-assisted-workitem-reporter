"""Freeform input parser: file or directory → text content + attachment paths.

Phase 2 implements the single-file case. Phase 4 adds directory walking.
See DESIGN §5.3.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

_LANG_HINTS: dict[str, str] = {
    ".cs": "csharp",
    ".py": "python",
    ".js": "javascript",
    ".ts": "typescript",
    ".cpp": "cpp",
    ".c": "c",
    ".java": "java",
    ".go": "go",
    ".rs": "rust",
    ".rb": "ruby",
    ".sh": "bash",
    ".ps1": "powershell",
    ".json": "json",
    ".xml": "xml",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".sql": "sql",
    ".html": "html",
    ".css": "css",
}

_IMAGE_EXTS: frozenset[str] = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp"})
_BINARY_EXTS: frozenset[str] = frozenset({".pdf", ".docx", ".xlsx", ".zip", ".exe", ".dll"})
_TEXT_EXTS: frozenset[str] = frozenset({".md", ".txt", ""})


@dataclass
class ParsedInput:
    text_content: list[str] = field(default_factory=list)
    attachment_paths: list[Path] = field(default_factory=list)


def _classify_file(path: Path) -> str:
    """Return 'text', 'code', 'image', or 'binary' for the given file."""
    ext = path.suffix.lower()
    if ext in _IMAGE_EXTS:
        return "image"
    if ext in _BINARY_EXTS:
        return "binary"
    if ext in _TEXT_EXTS:
        return "text"
    if ext == ".log" or ext in _LANG_HINTS:
        return "code"
    # Unknown extension: peek at content to decide
    try:
        path.read_bytes()[:512].decode("utf-8")
        return "code"
    except UnicodeDecodeError:
        return "binary"


def _format_as_code_block(path: Path, display_name: str | None = None) -> str:
    """Read a code/log file and wrap it in a fenced code block with a language hint.

    ``display_name`` labels the block (defaults to the file name); pass a relative
    path so the model can tell where the file sits (e.g. under ``evidence/``).
    """
    lang = _LANG_HINTS.get(path.suffix.lower(), "")
    content = path.read_text(encoding="utf-8", errors="replace")
    return f"```{lang}\n# file: {display_name or path.name}\n{content}\n```"


def parse_input(path: Path) -> ParsedInput:
    """Parse a file or directory into text content and attachment paths."""
    if path.is_file():
        return ParsedInput(text_content=[path.read_text(encoding="utf-8")])
    if path.is_dir():
        text_parts: list[str] = []
        attach_paths: list[Path] = []
        for child in sorted(path.rglob("*")):
            if not child.is_file():
                continue
            rel = child.relative_to(path).as_posix()
            kind = _classify_file(child)
            if kind == "text":
                text = child.read_text(encoding="utf-8", errors="replace")
                if text.strip():
                    # Label each part with its relative path so the extractor can
                    # tell the primary narrative (e.g. report.md) from supporting
                    # evidence (e.g. files under evidence/).
                    text_parts.append(f"# file: {rel}\n{text}")
            elif kind == "code":
                text_parts.append(_format_as_code_block(child, display_name=rel))
            elif kind in ("image", "binary"):
                attach_paths.append(child)
        return ParsedInput(text_content=text_parts, attachment_paths=attach_paths)
    raise FileNotFoundError(f"Input path does not exist: {path}")
