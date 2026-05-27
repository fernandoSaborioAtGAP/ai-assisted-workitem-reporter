"""Local sentence-transformers embedding provider.

Stub for Phase 0. Implemented in Phase 5. See DESIGN §9.2.
No data leaves the machine when this provider is used.
"""

from __future__ import annotations


class LocalEmbedding:
    """sentence-transformers embedding provider (default, local, no data egress)."""

    def __init__(self, model: str = "all-MiniLM-L6-v2") -> None:
        self.model = model

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Embed texts using a local sentence-transformers model."""
        raise NotImplementedError
