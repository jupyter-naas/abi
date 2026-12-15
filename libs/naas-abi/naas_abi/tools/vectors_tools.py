"""VectorsAgent tools for Nexus Vectors (the workspace's vector collections).

Every tool calls the route of ``/api/vectors`` it stands for
(``vectors__primary_adapter__FastAPI``), as the signed-in user, in the turn's
workspace, over the same ``VectorsService``: the access rules are the routes' own, not
a copy of them (ADR ``20261202_vector_collections_in_workspaces``):

- each tool first asks IAM the action its route's guard asks (``ListVectorCollections``
  ... ``DeleteVectorCollection``, with the ``vectors`` feature and the caller's
  membership), with the route's own refusal message;
- the route then applies ``access.py``: a workspace shows its own collections, never
  another workspace's, and the platform's unless its offer closes them; a conversation's
  file index (``chat_<conversation>``) only to the conversation's owner;
- creating a collection, setting the model of one placed in the workspace and deleting
  vectors are the workspace's owners' and admins'; deleting a collection is the
  platform admin's. The platform's ``/admin/collections`` routes are not offered here.

A refusal comes back as ``{"error": ..., "status": ...}`` with the route's reason. The
data attached to a vector is its ``metadata``: that is what the tools return. A
collection's embedding model is the collection's, held by the engine's vector store
(#1768): read with the collection, set through the store, which records a first model on
a collection that has none and changes or clears a recorded one only while the
collection holds no vector.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from langchain_core.tools import BaseTool, tool
from naas_abi_core.services.agent.confirmation import needs_confirmation

from naas_abi.agents.feature.context import active_feature_resource_id
from naas_abi.agents.feature.runtime import (
    clip,
    guarded,
    jsonable,
    matches,
    run_db,
    tool_context,
)

VECTOR_COLLECTION_RESOURCE_KIND = "vector_collection"
_FEATURE = "Vectors"
SEARCH_MODES = ("semantic", "keyword", "similar")
_MAX_K = 50
_MAX_PAGE = 100
_MAX_DELETE = 1000
_MAX_VALUE = 500


# ---------------------------------------------------------------------------
# The routes, as the caller
# ---------------------------------------------------------------------------


def _routes() -> Any:
    from naas_abi.apps.nexus.apps.api.app.services.vectors.adapters.primary import (
        vectors__primary_adapter__FastAPI as routes,
    )

    return routes


def _schemas() -> Any:
    from naas_abi.apps.nexus.apps.api.app.services.vectors.adapters.primary import (
        vectors__primary_adapter__schemas as schemas,
    )

    return schemas


def _access() -> Any:
    from naas_abi.apps.nexus.apps.api.app.services.vectors import access

    return access


def _service() -> Any:
    """The vectors service as the routes wire it (``get_vectors_service``)."""
    from naas_abi import ABIModule
    from naas_abi.apps.nexus.apps.api.app.services.vectors.adapters.secondary.chat_embeddings import (
        embed_with_chat_models,
    )
    from naas_abi.apps.nexus.apps.api.app.services.vectors.adapters.secondary.model_registry_catalog import (
        embedding_models_from_registry,
        query_instruction_from_registry,
    )
    from naas_abi.apps.nexus.apps.api.app.services.vectors.service import (
        VectorsService,
    )

    services = ABIModule.get_instance().engine.services
    store = services.vector_store if services.vector_store_available() else None
    return VectorsService(
        store,
        embed_with_chat_models,
        catalog=embedding_models_from_registry,
        instructions=query_instruction_from_registry,
    )


def _caller(user_id: str) -> Any:
    from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__schemas import (
        User,
    )

    return User.model_construct(id=user_id)


async def _guard(
    action: str,
    user: Any,
    workspace_id: str,
    *,
    collection: str = "",
    denied: str | None = None,
) -> None:
    """The route's ``guard``: ``action`` in the workspace, on the collection (or on the
    list, ``-``). Raises the route's ``AuthzDenied``."""
    from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ

    await AUTHZ.require(
        action,
        user=user,
        workspace=workspace_id,
        id=collection or "-",
        denied=denied,
    )


def _refusal(exc: Exception) -> dict[str, Any] | None:
    """A route's refusal (400, 403, 404, 409, 501, 502, 503) as the model reads it."""
    from fastapi import HTTPException
    from pydantic import ValidationError

    if isinstance(exc, ValidationError):
        problems = "; ".join(str(e.get("msg")) for e in exc.errors())
        return {"error": problems or str(exc), "status": 422}
    if not isinstance(exc, HTTPException):
        return None
    return {"error": str(exc.detail), "status": exc.status_code}


class _Unknown(Exception):
    """The model named nothing usable."""


Op = Callable[[Any, Any, str], Awaitable[Any]]


def _execute(op: Op) -> Any:
    """Run ``op(service, user, workspace_id)`` for this turn's user in this turn's
    workspace."""
    ctx = tool_context()
    if isinstance(ctx, dict):
        return ctx
    user_id, workspace_id = ctx

    async def _run(db: Any) -> Any:
        try:
            # The routes read conversation owners on this call's session: the tool
            # runs on a loop of its own, not the API's (``access.reading_on``).
            with _access().reading_on(db):
                return await op(_service(), _caller(user_id), workspace_id)
        except _Unknown as exc:
            return {"error": str(exc)}
        except Exception as exc:
            known = _refusal(exc)
            if known is None:
                raise
            return known

    return run_db(_run)


def _call(op: Op) -> Any:
    return guarded(_FEATURE, lambda: _execute(op))


def _collection(name: str) -> str:
    """The collection named, else the one open on the Vectors page."""
    wanted = (name or "").strip() or active_feature_resource_id(
        VECTOR_COLLECTION_RESOURCE_KIND
    )
    if not wanted:
        raise _Unknown(
            "No collection is open. Name the collection (see list_vector_collections)."
        )
    return wanted


# ---------------------------------------------------------------------------
# Rows
# ---------------------------------------------------------------------------


def _placement(placed: str | None, workspace_id: str) -> str:
    if placed is None:
        return "platform"
    return "this workspace" if placed == workspace_id else placed


def _collection_row(found: Any, workspace_id: str) -> dict[str, Any]:
    return {
        "name": found.name,
        "vectors": found.vectors,
        "dimension": found.dimension,
        "distance": found.distance,
        "placed_in": _placement(found.workspace_id, workspace_id),
        "embedding_model": found.embedding_model,
        "semantic_search": found.text_search,
        "keyword_search": found.keyword_search,
    }


def _metadata(value: dict[str, Any] | None) -> dict[str, Any]:
    """A vector's metadata, its long values clipped."""
    return {
        str(key): clip(item, _MAX_VALUE) if isinstance(item, str) else jsonable(item)
        for key, item in (value or {}).items()
    }


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------


def vectors_tools() -> list[BaseTool]:
    @tool
    def list_vector_collections(query: str = "") -> Any:
        """The vector collections you may see in this workspace, filtered by query (a
        part of the name). Each row: name, vectors (how many), dimension, distance,
        placed_in (this workspace, platform), embedding_model (the collection's, null
        when it has none), semantic_search and keyword_search (whether each works)."""

        async def op(service: Any, user: Any, workspace_id: str) -> Any:
            await _guard("ListVectorCollections", user, workspace_id)
            found = await _routes().list_collections(
                workspace_id, current_user=user, vectors=service
            )
            rows = [
                _collection_row(c, workspace_id)
                for c in found.collections
                if matches(query, c.name)
            ]
            return {"count": len(rows), "collections": rows}

        return _call(op)

    @tool
    def describe_vector_collection(collection: str = "") -> Any:
        """One collection (default: the one open on the page): vectors, dimension,
        distance, where it is placed, its embedding model, and whether semantic and
        keyword search work."""

        async def op(service: Any, user: Any, workspace_id: str) -> Any:
            name = _collection(collection)
            await _guard("GetVectorCollection", user, workspace_id, collection=name)
            found = await _routes().describe_collection(
                name, workspace_id, current_user=user, vectors=service
            )
            return _collection_row(found, workspace_id)

        return _call(op)

    @tool
    def list_embedding_models() -> Any:
        """The model registry's embedding models a collection may take (the default
        first): id, name, provider, dimension (null when it says none)."""

        async def op(service: Any, user: Any, workspace_id: str) -> Any:
            await _guard("ListVectorCollections", user, workspace_id)
            found = await _routes().list_embedding_models(workspace_id, vectors=service)
            return {"models": [jsonable(m) for m in found.models]}

        return _call(op)

    @tool
    def list_collection_vectors(
        collection: str = "", limit: int = 20, cursor: str = ""
    ) -> Any:
        """One page of a collection's vectors (default: the open collection): each id
        with its metadata. Pass `next_cursor` back as cursor for the next page."""
        size = max(1, min(int(limit or 20), _MAX_PAGE))

        async def op(service: Any, user: Any, workspace_id: str) -> Any:
            name = _collection(collection)
            await _guard("ListCollectionVectors", user, workspace_id, collection=name)
            page = await _routes().list_vectors(
                name,
                workspace_id,
                limit=size,
                cursor=cursor.strip() or None,
                include_vectors=False,
                current_user=user,
                vectors=service,
            )
            return {
                "collection": name,
                "count": len(page.vectors),
                "vectors": [
                    {"id": v.id, "metadata": _metadata(v.metadata)}
                    for v in page.vectors
                ],
                "next_cursor": page.next_cursor,
            }

        return _call(op)

    @tool
    def search_vector_collection(
        query: str,
        collection: str = "",
        mode: str = "semantic",
        k: int = 10,
        min_score: float | None = None,
        fields: list[str] | None = None,
        filters: dict[str, Any] | None = None,
    ) -> Any:
        """Search a collection (default: the open one).
        mode "semantic": the vectors nearest the text `query`, embedded with the
        collection's embedding model (refused when it records none); `min_score`
        keeps the nearer ones.
        mode "keyword": the vectors whose metadata text fields (`fields`, default
        "text") hold every word of `query`, narrowed by exact metadata `filters`
        ({key: value}); unranked (score 1); when the store supports it.
        mode "similar": the vectors nearest the stored vector whose id is `query`.
        Returns up to k hits: id, score, metadata."""
        wanted = (mode or "semantic").strip().lower()
        if wanted not in SEARCH_MODES:
            return {
                "error": f"Unknown mode {mode!r}. Use one of: {', '.join(SEARCH_MODES)}."
            }
        text = (query or "").strip()
        if not text:
            return {
                "error": "Give the text to search for (or a vector id for similar)."
            }
        size = max(1, min(int(k or 10), _MAX_K))

        async def op(service: Any, user: Any, workspace_id: str) -> Any:
            name = _collection(collection)
            await _guard("SearchVectorCollection", user, workspace_id, collection=name)
            if wanted == "semantic":
                body = {"text": text, "min_score": min_score}
            elif wanted == "keyword":
                body = {"keyword": text, "fields": fields or None, "filters": filters}
            else:
                body = {"id": text}
            request = _schemas().VectorSearchRequest(k=size, **body)
            found = await _routes().search_collection(
                name, request, workspace_id, current_user=user, vectors=service
            )
            return {
                "collection": name,
                "mode": wanted,
                "count": len(found.hits),
                "hits": [
                    {
                        "id": hit.id,
                        "score": round(hit.score, 4),
                        "metadata": _metadata(hit.metadata),
                    }
                    for hit in found.hits
                ],
            }

        return _call(op)

    @tool
    def create_vector_collection(
        name: str,
        embedding_model: str = "",
        dimension: int = 0,
        distance: str = "cosine",
    ) -> Any:
        """Create an empty collection placed in this workspace. Give an embedding_model
        (an id from list_embedding_models: the vector store records it with the
        collection, which takes its dimension, so semantic search works) or a dimension. distance: cosine,
        euclidean, l2, dot or l1. Workspace owners and admins only."""

        async def op(service: Any, user: Any, workspace_id: str) -> Any:
            access = _access()
            await _guard(
                "CreateVectorCollection",
                user,
                workspace_id,
                denied=access.WRITE_REFUSED,
            )
            request = _schemas().CreateVectorCollectionRequest(
                name=(name or "").strip(),
                embedding_model=embedding_model.strip() or None,
                dimension=dimension or None,
                distance=(distance or "cosine").strip().lower(),
            )
            created = await _routes().create_collection(
                request, workspace_id, current_user=user, vectors=service
            )
            return {"created": _collection_row(created, workspace_id)}

        return _call(op)

    @tool
    def set_vector_collection_model(collection: str, embedding_model: str = "") -> Any:
        """Set a collection's embedding model (an id from list_embedding_models, of the
        collection's dimension), or clear it with an empty embedding_model. A collection
        that has no model takes one; a recorded model changes or clears only while the
        collection holds no vector: on a filled one the store refuses (409, with the
        reason) and the collection is re-embedded into a new one instead. Only on a
        collection placed in this workspace, by its owners and admins."""

        async def op(service: Any, user: Any, workspace_id: str) -> Any:
            routes = _routes()
            name = _collection(collection)
            await _guard(
                "SetVectorCollectionModel",
                user,
                workspace_id,
                collection=name,
                denied=routes.MODEL_REFUSED,
            )
            request = _schemas().SetCollectionModelRequest(
                embedding_model=embedding_model.strip() or None
            )
            after = await routes.set_collection_model(
                name, request, workspace_id, current_user=user, vectors=service
            )
            return {"collection": _collection_row(after, workspace_id)}

        return _call(op)

    # A deletion cannot be undone (#908, C3): a turn that read untrusted content waits
    # for the user.
    @tool
    @needs_confirmation(
        lambda collection, ids: (
            f"Delete {len(ids or [])} vector(s) from the collection {collection}"
        )
    )
    def delete_collection_vectors(collection: str, ids: list[str]) -> Any:
        """Delete vectors by id from a collection placed in this workspace (the
        platform's are read-only here). Workspace owners and admins only. Returns the
        collection after."""
        wanted = [str(i).strip() for i in ids or () if str(i).strip()]
        if not wanted:
            return {"error": "Give the ids of the vectors to delete."}
        if len(wanted) > _MAX_DELETE:
            return {"error": f"At most {_MAX_DELETE} ids at a time."}

        async def op(service: Any, user: Any, workspace_id: str) -> Any:
            access = _access()
            name = _collection(collection)
            await _guard(
                "DeleteCollectionVectors",
                user,
                workspace_id,
                collection=name,
                denied=access.WRITE_REFUSED,
            )
            after = await _routes().delete_vectors(
                name,
                _schemas().DeleteVectorsRequest(ids=wanted),
                workspace_id,
                current_user=user,
                vectors=service,
            )
            return {
                "deleted": len(wanted),
                "collection": _collection_row(after, workspace_id),
            }

        return _call(op)

    @tool
    @needs_confirmation(
        lambda collection: (
            f"Delete the vector collection {collection} and every vector in it"
        )
    )
    def delete_vector_collection(collection: str) -> Any:
        """Drop a collection with every vector in it. Platform admins only; name the
        collection explicitly."""

        async def op(service: Any, user: Any, workspace_id: str) -> Any:
            access = _access()
            name = (collection or "").strip()
            if not name:
                raise _Unknown("Name the collection to delete.")
            await _guard(
                "DeleteVectorCollection",
                user,
                workspace_id,
                collection=name,
                denied=access.DELETE_REFUSED,
            )
            await _routes().delete_collection(
                name, workspace_id, current_user=user, vectors=service
            )
            return {"deleted": name}

        return _call(op)

    return [
        list_vector_collections,
        describe_vector_collection,
        list_embedding_models,
        list_collection_vectors,
        search_vector_collection,
        create_vector_collection,
        set_vector_collection_model,
        delete_collection_vectors,
        delete_vector_collection,
    ]
