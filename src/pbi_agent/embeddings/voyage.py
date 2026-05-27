"""Voyage AI cloud embedding provider.

Stub for Phase 0. Implemented in Phase 6. See DESIGN §9.2.
Warning: sends text to Voyage AI's API — only enable when permitted by data policy.
"""

from __future__ import annotations


class VoyageEmbedding:
    """Voyage AI embedding provider (cloud, requires VOYAGE_API_KEY)."""

    def __init__(self, model: str, api_key: str) -> None:
        self.model = model
        self.api_key = api_key

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Embed texts via Voyage AI API."""
        raise NotImplementedError
