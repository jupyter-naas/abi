"""The model registry as Vectors reads it, as the engine.

- ``EmbeddingModelCatalog``: its embedding models, with their dimension (None when the
  registry does not say it). One entry per canonical id; the default one is marked.
- ``QueryInstructionLookup``: how a model expects a search query, as its
  ``EmbeddingModel.query_template`` (and ``query_task``) declares it; None when it
  declares no template, and the domain falls back to the model's name."""

from __future__ import annotations

from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.vectors.vectors__schema import (
    QueryInstruction,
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


def query_instruction_of(registry: Any, model_id: str) -> QueryInstruction | None:
    """The query template the registry declares for ``model_id`` (a canonical id): the
    first of its embedding variants that names one; None when none does or the model
    is not registered."""
    from naas_abi_core.models.Model import EmbeddingModel

    for canonical_id, model in registry.list_registered_models():
        if str(canonical_id) != model_id or not isinstance(model, EmbeddingModel):
            continue
        template = getattr(model, "query_template", None)
        if isinstance(template, str) and template:
            task = getattr(model, "query_task", None)
            return QueryInstruction(template=template, task=task or None)
    return None


def _engine_registry() -> Any:
    from naas_abi import ABIModule

    return ABIModule.get_instance().engine.services.model_registry


def embedding_models_from_registry() -> list[RegistryEmbeddingModel]:
    """The engine's embedding models; none when there is no engine (a test, a script)."""
    try:
        from naas_abi_core.engine.call_context import as_service_account

        registry = _engine_registry()
        with as_service_account("engine"):
            return embedding_models_of(registry)
    except Exception as exc:  # noqa: BLE001 - the list answers empty, Vectors still works
        logger.warning(f"Vectors: no embedding models from the registry ({type(exc).__name__})")
        return []


def query_instruction_from_registry(model_id: str) -> QueryInstruction | None:
    """The engine registry's query template for ``model_id``; None when it declares none
    or cannot be read (no engine: a test, a script), and the name rule applies."""
    try:
        from naas_abi_core.engine.call_context import as_service_account

        registry = _engine_registry()
        with as_service_account("engine"):
            return query_instruction_of(registry, model_id)
    except Exception as exc:  # noqa: BLE001 - the query falls back to the name rule
        logger.warning(f"Vectors: no query template from the registry ({type(exc).__name__})")
        return None


__all__ = [
    "embedding_models_from_registry",
    "embedding_models_of",
    "query_instruction_from_registry",
    "query_instruction_of",
]
