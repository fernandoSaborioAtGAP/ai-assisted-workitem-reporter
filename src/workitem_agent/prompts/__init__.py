"""Prompt loader. Returns the contents of a versioned prompt file.

Usage:
    from workitem_agent.prompts import load_prompt
    text = load_prompt("extract")
"""

from __future__ import annotations

from pathlib import Path

_PROMPTS_DIR = Path(__file__).parent


def load_prompt(name: str) -> str:
    """Load a prompt by name (without the .md extension).

    Args:
        name: Prompt name, e.g. "extract", "novelty_judge".

    Returns:
        Full text content of the prompt file.

    Raises:
        FileNotFoundError: If the named prompt file does not exist.
    """
    path = _PROMPTS_DIR / f"{name}.md"
    return path.read_text(encoding="utf-8")
