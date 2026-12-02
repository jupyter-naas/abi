"""The workspace's vector collections over the engine's ``VectorStoreService``.

Every call goes through the kernel service in the caller's call context, so the
kernel's IAM decides it too: a collection the caller may not see is
``CollectionNotFoundError``, a change it may not make ``PermissionDeniedError``.
Which collections a workspace shows (its own, those its offer does not close) is
``access.py``'s, decided before these calls.

Search takes a vector, a stored vector's id ("more like this"), or a text when the
collection records the model its vectors were embedded with: the first vector's
``metadata.embedding_model`` (and ``embedding_dimension``), as a conversation's file
index writes them. The text is embedded by the ``Embedder`` given (a port: the chat
domain's embeddings in production).
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from typing import Any

import numpy as np
from naas_abi.apps.nexus.apps.api.app.services.vectors.vectors__schema import (
    EmbeddingFailedError,
    EmbeddingModel,
    VectorCollectionData,
    VectorCollectionExistsError,
    VectorDocumentData,
    VectorHitData,
    VectorNotFoundError,
    VectorPageData,
    VectorRequestError,
    VectorServiceUnavailableError,
)
from naas_abi_core.services.vector_store.IVectorStorePort import (
    CollectionNotFoundError,
    SearchResult,
    VectorDocument,
    check_collection_name,
)
from naas_abi_core.services.vector_store.VectorStoreService import VectorStoreService

# Embeds a query text with a collection's model.
Embedder = Callable[[str, EmbeddingModel], np.ndarray]

NO_EMBEDDING_MODEL = (
    "Collection {name} records no embedding model: search it by vector or by a vector's id"
)


class VectorsService:
    def __init__(self, vector_store: VectorStoreService | None, embed: Embedder | None = None):
        self._store = vector_store
        self._embed = embed

    # -- reads ------------------------------------------------------------------------

    def names(self) -> list[str]:
        """The collections the caller may list (the kernel filters), A to Z."""
        return sorted(self._require_store().list_collections())

    def info(self, name: str, *, workspace_id: str | None = None) -> VectorCollectionData:
        """Dimension, distance and number of vectors; ``workspace_id`` is its placement."""
        found = self._require_store().get_collection_info(check_collection_name(name))
        return VectorCollectionData(
            name=found.name or name,
            dimension=found.dimension,
            distance=found.distance_metric,
            vectors=found.size,
            workspace_id=workspace_id,
        )

    def describe(self, name: str, *, workspace_id: str | None = None) -> VectorCollectionData:
        """``info`` with the embedding model the collection records, if any."""
        data = self.info(name, workspace_id=workspace_id)
        model = self.embedding_model(name, dimension=data.dimension)
        if model is None:
            return data
        return VectorCollectionData(
            name=data.name,
            dimension=data.dimension,
            distance=data.distance,
            vectors=data.vectors,
            workspace_id=data.workspace_id,
            embedding_model=model.name,
        )

    def embedding_model(self, name: str, *, dimension: int | None = None) -> EmbeddingModel | None:
        """The model the collection's first vector records (``metadata.embedding_model``),
        with its dimension (``metadata.embedding_dimension``, else the collection's);
        None when it records none."""
        page = self._require_store().list_documents(name, limit=1)
        if not page.documents:
            return None
        metadata = page.documents[0].metadata or {}
        model = metadata.get("embedding_model")
        if not isinstance(model, str) or not model.strip():
            return None
        recorded = metadata.get("embedding_dimension")
        size = recorded if isinstance(recorded, int) and recorded > 0 else dimension
        if size is None:
            return None
        return EmbeddingModel(name=model.strip(), dimension=size)

    def page(
        self,
        name: str,
        *,
        limit: int = 50,
        cursor: str | None = None,
        include_vectors: bool = False,
    ) -> VectorPageData:
        """One page of the collection's vectors, payload and metadata; pass
        ``next_cursor`` back for the next one (None: the last)."""
        found = self._require_store().list_documents(
            check_collection_name(name),
            limit=limit,
            cursor=cursor,
            include_vectors=include_vectors,
        )
        return VectorPageData(
            documents=[_document(d, include_vectors) for d in found.documents],
            next_cursor=found.next_cursor,
        )

    # -- search -----------------------------------------------------------------------

    def search_by_vector(
        self, name: str, vector: Sequence[float], *, k: int = 10, include_vectors: bool = False
    ) -> list[VectorHitData]:
        store = self._require_store()
        info = store.get_collection_info(check_collection_name(name))
        if info.dimension is not None and len(vector) != info.dimension:
            raise VectorRequestError(
                f"The vector has {len(vector)} components; {name} holds vectors of {info.dimension}"
            )
        query = np.asarray(vector, dtype=np.float32)
        return self._search(name, query, k=k, include_vectors=include_vectors)

    def search_by_id(
        self, name: str, vector_id: str, *, k: int = 10, include_vectors: bool = False
    ) -> list[VectorHitData]:
        """The vectors nearest a stored one ("more like this"), itself left out."""
        store = self._require_store()
        document = store.get_document(check_collection_name(name), vector_id, include_vector=True)
        if document is None:
            # A missing collection answers as one (404), before a missing vector.
            store.get_collection_info(name)
            raise VectorNotFoundError(name, vector_id)
        query = np.asarray(document.vector, dtype=np.float32)
        if query.size == 0:
            raise VectorRequestError(f"Vector {vector_id!r} of {name} has no stored vector")
        hits = self._search(name, query, k=k + 1, include_vectors=include_vectors)
        return [hit for hit in hits if hit.id != vector_id][:k]

    def search_by_text(
        self, name: str, text: str, *, k: int = 10, include_vectors: bool = False
    ) -> list[VectorHitData]:
        """The vectors nearest ``text`` embedded with the collection's model; a
        collection that records none refuses (``VectorRequestError``)."""
        info = self._require_store().get_collection_info(check_collection_name(name))
        model = self.embedding_model(name, dimension=info.dimension)
        if model is None or self._embed is None:
            raise VectorRequestError(NO_EMBEDDING_MODEL.format(name=name))
        try:
            query = np.asarray(self._embed(text, model), dtype=np.float32)
        except Exception as exc:  # noqa: BLE001 - a provider's failure, said as such
            raise EmbeddingFailedError(
                f"The embedding model {model.name} could not embed the query"
            ) from exc
        if info.dimension is not None and query.size != info.dimension:
            raise EmbeddingFailedError(
                f"The embedding model {model.name} answered {query.size} components; "
                f"{name} holds vectors of {info.dimension}"
            )
        return self._search(name, query, k=k, include_vectors=include_vectors)

    def _search(
        self, name: str, query: np.ndarray, *, k: int, include_vectors: bool
    ) -> list[VectorHitData]:
        hits = self._require_store().search_similar(
            name, query, k=k, include_vectors=include_vectors, include_metadata=True
        )
        return [_hit(hit, include_vectors) for hit in hits]

    # -- writes -----------------------------------------------------------------------

    def create(
        self, name: str, *, dimension: int, distance: str = "cosine"
    ) -> VectorCollectionData:
        """A new, empty collection, placed in the container of the call (the
        workspace's). ``VectorCollectionExistsError`` when the name is taken, whether
        the caller sees that collection or not."""
        store = self._require_store()
        check_collection_name(name)
        if name in store.list_collections():
            raise VectorCollectionExistsError(name)
        try:
            # Idempotent and placement-aware: an existing collection the caller does not
            # see is refused by the kernel, never taken over.
            store.ensure_collection(name, dimension, distance)
        except CollectionNotFoundError as exc:
            raise VectorCollectionExistsError(name) from exc
        return self.info(name)

    def delete(self, name: str) -> None:
        """Drop the collection and every vector in it."""
        self._require_store().delete_collection(check_collection_name(name))

    def delete_vectors(self, name: str, ids: Sequence[str]) -> VectorCollectionData:
        """Delete the vectors of ``ids``; answers the collection after."""
        store = self._require_store()
        store.delete_documents(check_collection_name(name), list(dict.fromkeys(ids)))
        return self.info(name)

    def _require_store(self) -> VectorStoreService:
        if self._store is None:
            raise VectorServiceUnavailableError()
        return self._store


def _floats(vector: Any) -> list[float] | None:
    array = np.asarray(vector, dtype=np.float64).ravel() if vector is not None else None
    if array is None or array.size == 0:
        return None
    return [float(v) for v in array]


def _jsonable(value: dict[str, Any] | None) -> dict[str, Any] | None:
    """A metadata or payload as plain JSON (numpy values, datetimes as strings)."""
    if value is None:
        return None
    return json.loads(json.dumps(value, default=str))


def _document(document: VectorDocument, include_vectors: bool) -> VectorDocumentData:
    return VectorDocumentData(
        id=str(document.id),
        metadata=_jsonable(document.metadata) or {},
        payload=_jsonable(document.payload),
        vector=_floats(document.vector) if include_vectors else None,
    )


def _hit(hit: SearchResult, include_vectors: bool) -> VectorHitData:
    return VectorHitData(
        id=str(hit.id),
        score=float(hit.score),
        metadata=_jsonable(hit.metadata),
        payload=_jsonable(hit.payload),
        vector=_floats(hit.vector) if include_vectors else None,
    )


__all__ = ["NO_EMBEDDING_MODEL", "Embedder", "VectorsService"]
