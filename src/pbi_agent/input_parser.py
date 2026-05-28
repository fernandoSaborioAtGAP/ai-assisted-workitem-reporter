"""Freeform input parser: file or directory → text content + attachment paths.

Phase 2 implements the single-file case. Directory walking is Phase 4.
See DESIGN §5.3.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class ParsedInput:
    text_content: list[str] = field(default_factory=list)
    attachment_paths: list[Path] = field(default_factory=list)


def parse_input(path: Path) -> ParsedInput:
    """Parse a file or directory into text content and attachment paths."""
    if path.is_file():
        return ParsedInput(text_content=[path.read_text(encoding="utf-8")])
    if path.is_dir():
        raise NotImplementedError("directory input is Phase 4")
    raise FileNotFoundError(f"Input path does not exist: {path}")
