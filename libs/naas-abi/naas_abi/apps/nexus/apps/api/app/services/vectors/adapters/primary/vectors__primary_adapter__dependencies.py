from __future__ import annotations

from fastapi import Depends, HTTPException, Request, status
from naas_abi.apps.nexus.apps.api.app.services.vectors.adapters.secondary.chat_embeddings import (
    embed_with_chat_models,
)
from naas_abi.apps.nexus.apps.api.app.services.vectors.adapters.secondary.collection_models_factory import (  # noqa: E501
    collection_model_store,
)
from naas_abi.apps.nexus.apps.api.app.services.vectors.adapters.secondary.model_registry_catalog import (  # noqa: E501
    embedding_models_from_registry,
    query_instruction_from_registry,
)
from naas_abi.apps.nexus.apps.api.app.services.vectors.adapters.secondary.workspace_names import (
    WorkspaceNames,
    workspace_names_from_database,
)
from naas_abi.apps.nexus.apps.api.app.services.vectors.service import VectorsService
from naas_abi_core.services.vector_store.VectorStoreService import VectorStoreService


def get_vector_store(request: Request) -> VectorStoreService | None:
    """The engine's vector store, or None when the deployment has none."""
    cached = getattr(request.app.state, "vector_store", None)
    if cached is not None:
        return cached
    try:
        from naas_abi import ABIModule

        services = ABIModule.get_instance().engine.services
        if not services.vector_store_available():
            return None
        store = services.vector_store
        request.app.state.vector_store = store
        return store
    except Exception as exc:  # pragma: no cover - runtime protection
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Vector store is not initialized. Load API through naas_abi.ABIModule.",
        ) from exc


def get_vectors_service(
    store: VectorStoreService | None = Depends(get_vector_store),
) -> VectorsService:
    return VectorsService(
        store,
        embed_with_chat_models,
        models=collection_model_store(),
        catalog=embedding_models_from_registry,
        instructions=query_instruction_from_registry,
    )


def get_workspace_names() -> WorkspaceNames:
    """The names of the workspaces collections are placed in (Platform Settings)."""
    return workspace_names_from_database
