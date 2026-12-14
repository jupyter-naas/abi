"""The workspace's vector collections over the engine's ``VectorStoreService``.

Every call goes through the kernel service in the caller's call context, so the
kernel's IAM decides it too: a collection the caller may not see is
``CollectionNotFoundError``, a change it may not make ``PermissionDeniedError``.
Which collections a workspace shows (its own, those its offer does not close) is
``access.py``'s, decided before these calls.

Search takes a vector, a stored vector's id ("more like this"), a text embedded with
the collection's model (semantic), or keywords (the store's ``search_text``).

A collection's embedding model is an attribute of the collection, held by the store
(ADR ``20261203_vector_collection_model_in_core``): read with its info
(``CollectionInfo.embedding_model``), recorded when it is created, and set through the
store (``set_collection_embedding_model``): a first model on a collection that has none;
a recorded one changes or clears only while the collection holds no vector, else the
store raises ``EmbeddingModelLockedError``. None: the collection has no
model, and no semantic search. The store never embeds: a semantic search embeds the text
here, with the collection's model, by the ``Embedder`` given (a port: the chat domain's
embeddings in production), as the model expects a query (``query_instructions``): the
template the model registry declares for the model (``QueryInstructionLookup``, a port,
next to the ``Embedder``), else the rule by name (Qwen3-Embedding takes an instruction).
The models a collection may take are the registry's (``EmbeddingModelCatalog``, a port
too).
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Iterable, Sequence
from dataclasses import replace
from typing import Any

import numpy as np
from naas_abi.apps.nexus.apps.api.app.services.vectors.query_instructions import query_text
from naas_abi.apps.nexus.apps.api.app.services.vectors.vectors__schema import (
    EmbeddingFailedError,
    EmbeddingModel,
    ModelDimensionMismatchError,
    QueryInstruction,
    RegistryEmbeddingModel,
    UnknownEmbeddingModelError,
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
# The embedding models of the model registry.
EmbeddingModelCatalog = Callable[[], list[RegistryEmbeddingModel]]
# How the model registry says a model (by its registry id) expects a search query; None
# when it declares no template.
QueryInstructionLookup = Callable[[str], QueryInstruction | None]

NO_EMBEDDING_MODEL = (
    "Collection {name} records no embedding model: search it by vector or by a vector's id"
)
NO_DIMENSION = "Give the dimension of the collection's vectors, or a model that says it"
NO_MODEL_DIMENSION = (
    "Neither collection {name} nor its embedding model {model} says the dimension of the "
    "vectors: search it by vector or by a vector's id"
)


class VectorsService:
    def __init__(
        self,
        vector_store: VectorStoreService | None,
        embed: Embedder | None = None,
        *,
        catalog: EmbeddingModelCatalog | None = None,
        instructions: QueryInstructionLookup | None = None,
    ):
        self._store = vector_store
        self._embed = embed
        # Without it, a query takes the instruction its model's name says (if any).
        self._instructions = instructions
        self._catalog = catalog

    # -- reads ------------------------------------------------------------------------

    def names(self) -> list[str]:
        """The collections the caller may list (the kernel filters), A to Z."""
        return sorted(self._require_store().list_collections())

    def info(self, name: str, *, workspace_id: str | None = None) -> VectorCollectionData:
        """Dimension, distance, number of vectors and embedding model, as the store
        records them; ``workspace_id`` is its placement."""
        found = self._require_store().get_collection_info(check_collection_name(name))
        return VectorCollectionData(
            name=found.name or name,
            dimension=found.dimension,
            distance=found.distance_metric,
            vectors=found.size,
            workspace_id=workspace_id,
            embedding_model=found.embedding_model,
        )

    def keyword_search(self) -> bool:
        """Whether the store searches collections by keyword (``search_text``)."""
        store = self._require_store()
        try:
            return bool(store.supports_text_search())
        except Exception:  # noqa: BLE001 - a store that cannot say cannot do it
            return False

    async def describe(self, name: str, *, workspace_id: str | None = None) -> VectorCollectionData:
        """``info``, and whether it can be searched by keyword."""
        data = await asyncio.to_thread(self.info, name, workspace_id=workspace_id)
        return await self._with_search(data)

    async def describe_many(
        self, collections: Iterable[tuple[str, str | None]]
    ) -> list[VectorCollectionData]:
        """``describe`` of each ``(name, workspace it is placed in)``; one dropped since
        it was listed is left out."""
        wanted = list(collections)

        def infos() -> list[VectorCollectionData]:
            found = []
            for name, placed in wanted:
                try:
                    found.append(self.info(name, workspace_id=placed))
                except CollectionNotFoundError:
                    continue
            return found

        found = await asyncio.to_thread(infos)
        return [await self._with_search(data) for data in found]

    async def _with_search(self, data: VectorCollectionData) -> VectorCollectionData:
        return replace(data, keyword_search=await asyncio.to_thread(self.keyword_search))

    # -- the model registry's embedding models ---------------------------------------

    def embedding_models(self) -> list[RegistryEmbeddingModel]:
        """The registry's embedding models: the default one first, then by name."""
        found = list(self._catalog()) if self._catalog else []
        return sorted(found, key=lambda m: (not m.default, m.name.lower(), m.id))

    def _registry_model(self, model_id: str) -> RegistryEmbeddingModel:
        for model in self.embedding_models():
            if model.id == model_id:
                return model
        raise UnknownEmbeddingModelError(model_id)

    async def set_model(
        self, name: str, model_id: str | None, *, correct: bool = False
    ) -> VectorCollectionData:
        """Set the collection's embedding model (a registry id), or clear it (None),
        through the store. A model whose dimension is not the collection's is refused
        (``ModelDimensionMismatchError``); one that says none takes the collection's. The
        store's rule applies: a first model on a collection that has none; a recorded one
        changes or clears only while the collection holds no vector, else
        ``EmbeddingModelLockedError`` (re-embed into a new collection), unless
        ``correct`` (a wrong record corrected, the vectors left as they are); the model
        it records already is no change."""
        info = await asyncio.to_thread(self.info, name)
        if model_id is not None:
            model = self._registry_model(model_id)
            if (
                model.dimension is not None
                and info.dimension is not None
                and model.dimension != info.dimension
            ):
                raise ModelDimensionMismatchError(model.id, model.dimension, info.dimension)
        await asyncio.to_thread(
            self._require_store().set_collection_embedding_model, name, model_id, correct
        )
        return await self.describe(name)

    def query_model(self, info: VectorCollectionData) -> EmbeddingModel | None:
        """The model a text query of the collection is embedded with: the collection's,
        of the collection's dimension (else the one the registry says); None when it has
        no model."""
        if not info.embedding_model:
            return None
        size = info.dimension
        if size is None:
            known = {m.id: m for m in self.embedding_models()}.get(info.embedding_model)
            size = known.dimension if known else None
        if size is None:
            raise VectorRequestError(
                NO_MODEL_DIMENSION.format(name=info.name, model=info.embedding_model)
            )
        return EmbeddingModel(name=info.embedding_model, dimension=size)

    def page(
        self,
        name: str,
        *,
        limit: int = 50,
        cursor: str | None = None,
        include_vectors: bool = False,
    ) -> VectorPageData:
        """One page of the collection's vectors and their metadata; pass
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

    async def search_by_text(
        self,
        name: str,
        text: str,
        *,
        k: int = 10,
        include_vectors: bool = False,
        min_score: float | None = None,
    ) -> list[VectorHitData]:
        """Semantic search: the vectors nearest ``text`` embedded with the collection's
        model (as it expects a query), by its distance, at least ``min_score``; a collection
        with no model refuses (``VectorRequestError``)."""
        info = await asyncio.to_thread(self.info, name)
        model = await asyncio.to_thread(self.query_model, info)
        if model is None or self._embed is None:
            raise VectorRequestError(NO_EMBEDDING_MODEL.format(name=name))
        embed = self._embed
        declared = (
            await asyncio.to_thread(self._instructions, model.name) if self._instructions else None
        )
        try:
            query = np.asarray(
                await asyncio.to_thread(embed, query_text(text, model.name, declared), model),
                dtype=np.float32,
            )
        except Exception as exc:  # noqa: BLE001 - a provider's failure, said as such
            raise EmbeddingFailedError(
                f"The embedding model {model.name} could not embed the query"
            ) from exc
        if info.dimension is not None and query.size != info.dimension:
            raise EmbeddingFailedError(
                f"The embedding model {model.name} answered {query.size} components; "
                f"{name} holds vectors of {info.dimension}"
            )
        return await asyncio.to_thread(
            self._search,
            name,
            query,
            k=k,
            include_vectors=include_vectors,
            min_score=min_score,
        )

    def search_by_keyword(
        self,
        name: str,
        text: str,
        *,
        fields: Sequence[str] | None = None,
        filters: dict[str, Any] | None = None,
        k: int = 10,
        include_vectors: bool = False,
    ) -> list[VectorHitData]:
        """Keyword search: the vectors whose text fields (``text`` by default) hold
        every word of ``text``, narrowed by exact ``filters``; unranked.
        ``NotImplementedError`` when the store cannot."""
        hits = self._require_store().search_text(
            check_collection_name(name),
            text,
            fields=list(fields) if fields else None,
            k=k,
            filter=filters or None,
            include_vectors=include_vectors,
        )
        return [_hit(hit, include_vectors) for hit in hits]

    def _search(
        self,
        name: str,
        query: np.ndarray,
        *,
        k: int,
        include_vectors: bool,
        min_score: float | None = None,
    ) -> list[VectorHitData]:
        hits = self._require_store().search_similar(
            name,
            query,
            k=k,
            score_threshold=min_score,
            include_vectors=include_vectors,
            include_metadata=True,
        )
        return [_hit(hit, include_vectors) for hit in hits]

    # -- writes -----------------------------------------------------------------------

    async def create(
        self,
        name: str,
        *,
        dimension: int | None = None,
        distance: str = "cosine",
        embedding_model: str | None = None,
    ) -> VectorCollectionData:
        """A new, empty collection, placed in the container of the call (the
        workspace's). With ``embedding_model`` (a registry id), the store records it with
        the collection, which takes its dimension (``ModelDimensionMismatchError`` when ``dimension`` says
        otherwise). ``VectorCollectionExistsError`` when the name is taken, whether the
        caller sees that collection or not."""
        model = self._registry_model(embedding_model) if embedding_model else None
        if model is not None and model.dimension is not None:
            if dimension is not None and dimension != model.dimension:
                raise ModelDimensionMismatchError(model.id, model.dimension, dimension)
            dimension = model.dimension
        if dimension is None:
            raise VectorRequestError(NO_DIMENSION)
        await asyncio.to_thread(
            self._create, name, dimension, distance, model.id if model else None
        )
        return await self.describe(name)

    def _create(
        self, name: str, dimension: int, distance: str, embedding_model: str | None
    ) -> None:
        store = self._require_store()
        check_collection_name(name)
        if name in store.list_collections():
            raise VectorCollectionExistsError(name)
        try:
            # Idempotent and placement-aware: an existing collection the caller does not
            # see is refused by the kernel, never taken over.
            store.ensure_collection(name, dimension, distance, embedding_model=embedding_model)
        except CollectionNotFoundError as exc:
            raise VectorCollectionExistsError(name) from exc

    async def delete(self, name: str) -> None:
        """Drop the collection and every vector in it (its model goes with it)."""
        await asyncio.to_thread(
            self._require_store().delete_collection, check_collection_name(name)
        )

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
    """A metadata as plain JSON (numpy values, datetimes as strings)."""
    if value is None:
        return None
    return json.loads(json.dumps(value, default=str))


def _document(document: VectorDocument, include_vectors: bool) -> VectorDocumentData:
    return VectorDocumentData(
        id=str(document.id),
        metadata=_jsonable(document.metadata) or {},
        vector=_floats(document.vector) if include_vectors else None,
    )


def _hit(hit: SearchResult, include_vectors: bool) -> VectorHitData:
    return VectorHitData(
        id=str(hit.id),
        score=float(hit.score),
        metadata=_jsonable(hit.metadata),
        vector=_floats(hit.vector) if include_vectors else None,
    )


__all__ = [
    "NO_DIMENSION",
    "NO_EMBEDDING_MODEL",
    "NO_MODEL_DIMENSION",
    "Embedder",
    "EmbeddingModelCatalog",
    "QueryInstructionLookup",
    "VectorsService",
]
