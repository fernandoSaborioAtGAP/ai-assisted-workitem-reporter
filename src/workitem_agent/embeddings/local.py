"""Local sentence-transformers embedding provider.

No data leaves the machine when this provider is used.
The model (~100 MB) is downloaded on first use and cached by sentence-transformers.
See DESIGN §9.2.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


class LocalEmbedding:
    """sentence-transformers embedding provider (default, local, no data egress)."""

    def __init__(self, model: str = "all-MiniLM-L6-v2") -> None:
        self.model = model
        self._st: Any = None

    def _load(self) -> None:
        if self._st is not None:
            return
        from sentence_transformers import SentenceTransformer

        logger.info(
            "Loading local embedding model '%s' (first run may download ~100 MB)", self.model
        )
        self._st = SentenceTransformer(self.model)

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Embed texts using the local sentence-transformers model."""
        self._load()
        vecs = self._st.encode(texts, convert_to_numpy=True)
        return [v.tolist() for v in vecs]
