"""OpenAI cloud embedding provider.

See DESIGN §9.2.
Warning: sends text to OpenAI's API — only enable when permitted by data policy.
"""

from __future__ import annotations


class OpenAIEmbedding:
    """OpenAI embedding provider (cloud, requires OPENAI_API_KEY)."""

    def __init__(self, model: str, api_key: str) -> None:
        self.model = model
        self.api_key = api_key

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Embed texts via OpenAI embeddings API."""
        raise NotImplementedError
