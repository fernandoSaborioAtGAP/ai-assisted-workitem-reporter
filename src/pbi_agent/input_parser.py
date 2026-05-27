"""Freeform input parser: file or directory → text content + attachment paths.

Stub for Phase 0. Implemented in Phase 4. See DESIGN §5.3.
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
    raise NotImplementedError
