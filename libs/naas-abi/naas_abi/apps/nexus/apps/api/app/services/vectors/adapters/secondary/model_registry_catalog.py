"""The ``EmbeddingModelCatalog`` of Vectors: the embedding models of the engine's model
registry, with their dimension (None when the registry does not say it), read as the
engine. One entry per canonical id; the registry's default embedding model is marked."""

from __future__ import annotations

from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.vectors.vectors__schema import (
    RegistryEmbeddingModel,
)
from naas_abi_core import logger


def embedding_models_of(registry: Any) -> list[RegistryEmbeddingModel]:
    """The registry's embedding models, one per canonical id (its first entry that says
    a dimension, else its first)."""
    from naas_abi_core.models.Model import EmbeddingModel

    default = getattr(registry, "default_embedding_model_id", None)
    found: dict[str, RegistryEmbeddingModel] = {}
    for canonical_id, model in registry.list_registered_models():
        if not isinstance(model, EmbeddingModel):
            continue
        model_id = str(canonical_id)
        dimensions = getattr(model, "dimensions", None)
        entry = RegistryEmbeddingModel(
            id=model_id,
            name=str(getattr(model, "name", None) or model_id),
            provider=str(getattr(model, "provider", "") or ""),
            dimension=int(dimensions) if isinstance(dimensions, int) and dimensions > 0 else None,
            default=model_id == default,
        )
        known = found.get(model_id)
        if known is None or (known.dimension is None and entry.dimension is not None):
            found[model_id] = entry
    return list(found.values())


def embedding_models_from_registry() -> list[RegistryEmbeddingModel]:
    """The engine's embedding models; none when there is no engine (a test, a script)."""
    try:
        from naas_abi import ABIModule
        from naas_abi_core.engine.call_context import as_service_account

        registry = ABIModule.get_instance().engine.services.model_registry
        with as_service_account("engine"):
            return embedding_models_of(registry)
    except Exception as exc:  # noqa: BLE001 - the list answers empty, Vectors still works
        logger.warning(f"Vectors: no embedding models from the registry ({type(exc).__name__})")
        return []


__all__ = ["embedding_models_from_registry", "embedding_models_of"]
