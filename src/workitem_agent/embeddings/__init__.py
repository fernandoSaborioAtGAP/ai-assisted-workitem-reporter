"""Embedding provider subpackage."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from workitem_agent.embeddings.base import EmbeddingProvider
    from workitem_agent.models import EmbeddingConfig


def make_embedding_provider(config: EmbeddingConfig) -> EmbeddingProvider:
    """Instantiate an embedding provider from config."""
    if config.provider == "local":
        from workitem_agent.embeddings.local import LocalEmbedding

        return LocalEmbedding(model=config.model)
    if config.provider == "voyage":
        from workitem_agent.embeddings.voyage import VoyageEmbedding

        api_key = os.environ.get(config.api_key_env_var, "")
        return VoyageEmbedding(model=config.model, api_key=api_key)
    if config.provider == "openai":
        from workitem_agent.embeddings.openai import OpenAIEmbedding

        api_key = os.environ.get(config.api_key_env_var, "")
        return OpenAIEmbedding(model=config.model, api_key=api_key)
    raise ValueError(f"Unknown embedding provider: {config.provider!r}")
