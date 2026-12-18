"""The ``Embedder`` of a text search: the chat domain's embeddings, which wrote the
conversation indexes (``chat_file_embeddings.embed_text``): ``hash-v1`` offline, any
other model through the engine's model registry or the provider's API."""

from __future__ import annotations

import numpy as np
from naas_abi.apps.nexus.apps.api.app.services.vectors.vectors__schema import EmbeddingModel


def embed_with_chat_models(text: str, model: EmbeddingModel) -> np.ndarray:
    from naas_abi.apps.nexus.apps.api.app.services.chat.chat_file_embeddings import embed_text

    return embed_text(text, model.name, model.dimension)


__all__ = ["embed_with_chat_models"]
