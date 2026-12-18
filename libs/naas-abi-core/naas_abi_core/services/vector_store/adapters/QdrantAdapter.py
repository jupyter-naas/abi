import logging
from typing import Any, cast
from uuid import UUID

import numpy as np
from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    MatchText,
    MatchValue,
    PointIdsList,
    PointStruct,
    PointVectors,
    TextIndexParams,
    TextIndexType,
    TokenizerType,
    UpdateStatus,
    VectorParams,
)

from ..IVectorStorePort import (
    DEFAULT_TEXT_FIELDS,
    EMBEDDING_MODEL_KEY,
    CollectionInfo,
    IVectorStorePort,
    SearchResult,
    VectorDocument,
    VectorPage,
    check_collection_name,
    field_paths,
    metadata_from_stored,
    must_write_embedding_model,
)

logger = logging.getLogger(__name__)


_METRIC_NAMES = {
    Distance.COSINE: "cosine",
    Distance.EUCLID: "euclidean",
    Distance.DOT: "dot",
    Distance.MANHATTAN: "l1",
}


def qdrant_filter(filter: dict[str, Any] | None) -> Filter | None:
    """Exact values, each looked up at the point's top level or in a legacy nested
    payload (``field_paths``)."""
    if not filter:
        return None
    return Filter(
        must=cast(
            Any,
            [
                Filter(
                    should=cast(
                        Any,
                        [
                            FieldCondition(key=path, match=MatchValue(value=value))
                            for path in field_paths(key)
                        ],
                    )
                )
                for key, value in filter.items()
            ],
        )
    )


def recorded_model(info: Any) -> str | None:
    """The embedding model a collection's metadata records (``EMBEDDING_MODEL_KEY``);
    None when it has no metadata, no such key, or a null there (cleared)."""
    metadata = getattr(info.config, "metadata", None) or {}
    model = metadata.get(EMBEDDING_MODEL_KEY)
    return model if isinstance(model, str) and model else None


def creation_metadata(
    kwargs: dict[str, Any], embedding_model: str | None
) -> dict[str, Any]:
    """The ``metadata`` argument to create with: the caller's ``metadata`` keyword
    (taken out of ``kwargs``), with the model's key when there is one. Empty when there
    is neither, so a collection without a model is created as before (and with a
    qdrant-client older than collection metadata)."""
    metadata = dict(kwargs.pop("metadata", None) or {})
    if embedding_model is not None:
        metadata[EMBEDDING_MODEL_KEY] = embedding_model
    return {"metadata": metadata} if metadata else {}


def set_model(
    client: QdrantClient,
    collection_name: str,
    embedding_model: str | None,
    correct: bool = False,
) -> None:
    """``set_collection_embedding_model`` on a Qdrant collection: its metadata's key,
    merged by ``update_collection`` (the other keys stay); None is stored as null."""
    current = recorded_model(client.get_collection(collection_name=collection_name))
    size = client.count(collection_name=collection_name, exact=True).count
    if must_write_embedding_model(
        collection_name, current, embedding_model, size, correct
    ):
        client.update_collection(
            collection_name=collection_name,
            metadata={EMBEDDING_MODEL_KEY: embedding_model},
        )


def _describe(collection_name: str, info: Any) -> CollectionInfo:
    """Dimension and metric of a single-vector collection (named vectors: unknown)."""
    params = info.config.params.vectors
    dimension = getattr(params, "size", None)
    distance = getattr(params, "distance", None)
    return CollectionInfo(
        name=collection_name,
        dimension=int(dimension) if dimension is not None else None,
        distance_metric=_METRIC_NAMES.get(distance) if distance is not None else None,
        size=int(info.points_count or 0),
        embedding_model=recorded_model(info),
    )


class QdrantAdapter(IVectorStorePort):
    def __init__(
        self,
        host: str = "localhost",
        port: int = 6333,
        api_key: str | None = None,
        https: bool = False,
        timeout: int = 300,
    ):
        self.host = host
        self.port = port
        self.api_key = api_key
        self.https = https
        self.timeout = timeout
        self.client: QdrantClient | None = None

    def initialize(self) -> None:
        if self.client is None:
            self.client = QdrantClient(
                host=self.host,
                port=self.port,
                api_key=self.api_key,
                https=self.https,
                timeout=self.timeout,
            )
            logger.info(f"Connected to Qdrant at {self.host}:{self.port}")

    def _get_distance_metric(self, metric: str) -> Distance:
        metric_map = {
            "cosine": Distance.COSINE,
            "euclidean": Distance.EUCLID,
            "dot": Distance.DOT,
        }
        return metric_map.get(metric.lower(), Distance.COSINE)

    def create_collection(
        self,
        collection_name: str,
        dimension: int,
        distance_metric: str = "cosine",
        embedding_model: str | None = None,
        **kwargs,
    ) -> None:
        """The embedding model is kept in the collection's metadata."""
        check_collection_name(collection_name)  # also a URL path segment
        if not self.client:
            raise RuntimeError("Adapter not initialized")

        # Takes the caller's metadata keyword out of kwargs.
        metadata = creation_metadata(kwargs, embedding_model)
        self.client.create_collection(
            collection_name=collection_name,
            vectors_config=VectorParams(
                size=dimension, distance=self._get_distance_metric(distance_metric)
            ),
            **metadata,
            **kwargs,
        )
        logger.info(f"Created collection: {collection_name}")

    def set_collection_embedding_model(
        self,
        collection_name: str,
        embedding_model: str | None,
        correct: bool = False,
    ) -> None:
        check_collection_name(collection_name)  # also a URL path segment
        if not self.client:
            raise RuntimeError("Adapter not initialized")
        set_model(self.client, collection_name, embedding_model, correct)

    def delete_collection(self, collection_name: str) -> None:
        check_collection_name(collection_name)  # also a URL path segment
        if not self.client:
            raise RuntimeError("Adapter not initialized")

        self.client.delete_collection(collection_name=collection_name)
        logger.info(f"Deleted collection: {collection_name}")

    def list_collections(self) -> list[str]:
        if not self.client:
            raise RuntimeError("Adapter not initialized")

        collections = self.client.get_collections()
        return [c.name for c in collections.collections]

    def store_vectors(
        self, collection_name: str, documents: list[VectorDocument]
    ) -> None:
        check_collection_name(collection_name)  # also a URL path segment
        if not self.client:
            raise RuntimeError("Adapter not initialized")

        # The metadata is the point's payload, as it is.
        points = [
            PointStruct(
                id=doc.id,
                vector=doc.vector.tolist(),
                payload=dict(doc.metadata) if doc.metadata else None,
            )
            for doc in documents
        ]

        operation_info = self.client.upsert(
            collection_name=collection_name, points=points
        )

        if operation_info.status != UpdateStatus.COMPLETED:
            raise RuntimeError(f"Failed to store vectors: {operation_info}")

        logger.debug(f"Stored {len(documents)} vectors in {collection_name}")

    def search(
        self,
        collection_name: str,
        query_vector: np.ndarray,
        k: int = 10,
        filter: dict[str, Any] | None = None,
        include_vectors: bool = False,
        include_metadata: bool = True,
    ) -> list[SearchResult]:
        check_collection_name(collection_name)  # also a URL path segment
        if not self.client:
            raise RuntimeError("Adapter not initialized")

        search_result = self.client.query_points(
            collection_name=collection_name,
            query=query_vector.tolist(),
            limit=k,
            query_filter=qdrant_filter(filter),
            with_vectors=include_vectors,
            with_payload=include_metadata,
        )

        results = []
        for hit in search_result.points:
            result = SearchResult(
                id=str(hit.id),
                score=hit.score,
                vector=np.array(hit.vector) if hit.vector else None,
                metadata=metadata_from_stored(hit.payload)
                if hit.payload and include_metadata
                else None,
            )
            results.append(result)

        return results

    def _ensure_text_indexes(self, collection_name: str, keys: list[str]) -> None:
        """A full-text payload index on each key no index covers yet, so that
        ``MatchText`` matches words, case ignored (unindexed, it is a case-sensitive
        substring match). Idempotent; a key indexed otherwise is left as it is. A key
        no point holds costs nothing."""
        assert self.client is not None
        indexed = self.client.get_collection(
            collection_name=collection_name
        ).payload_schema
        for key in keys:
            if key in (indexed or {}):
                continue
            self.client.create_payload_index(
                collection_name=collection_name,
                field_name=key,
                field_schema=TextIndexParams(
                    type=TextIndexType.TEXT,
                    tokenizer=TokenizerType.WORD,
                    lowercase=True,
                ),
                wait=True,
            )
            logger.info(f"Created a full-text index on {collection_name}.{key}")

    def search_text(
        self,
        collection_name: str,
        query: str,
        fields: list[str] | None = None,
        k: int = 10,
        filter: dict[str, Any] | None = None,
        include_vectors: bool = False,
    ) -> list[SearchResult]:
        """``MatchText`` on each field (a full-text index made when missing), exact
        ``MatchValue`` for the filter; the first ``k`` points, unranked."""
        check_collection_name(collection_name)  # also a URL path segment
        if not self.client:
            raise RuntimeError("Adapter not initialized")

        text_keys = [
            path
            for field in (fields or DEFAULT_TEXT_FIELDS)
            for path in field_paths(field)
        ]
        self._ensure_text_indexes(collection_name, text_keys)
        exact = qdrant_filter(filter)
        should = [
            FieldCondition(key=path, match=MatchText(text=query)) for path in text_keys
        ]
        points, _ = self.client.scroll(
            collection_name=collection_name,
            scroll_filter=Filter(
                must=exact.must if exact else None, should=cast(Any, should)
            ),
            limit=k,
            with_payload=True,
            with_vectors=include_vectors,
        )
        results = []
        for point in points:
            vector = point.vector if include_vectors else None
            results.append(
                SearchResult(
                    id=str(point.id),
                    score=1.0,
                    vector=np.array(vector) if isinstance(vector, list) else None,
                    metadata=metadata_from_stored(point.payload),
                )
            )
        return results

    def supports_text_search(self) -> bool:
        return True

    def get_vector(
        self, collection_name: str, vector_id: str, include_vector: bool = True
    ) -> VectorDocument | None:
        check_collection_name(collection_name)  # also a URL path segment
        if not self.client:
            raise RuntimeError("Adapter not initialized")

        points = self.client.retrieve(
            collection_name=collection_name,
            ids=[vector_id],
            with_vectors=include_vector,
            with_payload=True,
        )

        if not points:
            return None

        point = points[0]
        vector_array = np.array(point.vector) if point.vector else np.array([])
        return VectorDocument(
            id=str(point.id),
            vector=vector_array,
            metadata=metadata_from_stored(point.payload),
        )

    def update_vector(
        self,
        collection_name: str,
        vector_id: str,
        vector: np.ndarray | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        check_collection_name(collection_name)  # also a URL path segment
        if not self.client:
            raise RuntimeError("Adapter not initialized")

        if vector is not None:
            self.client.update_vectors(
                collection_name=collection_name,
                points=[PointVectors(id=vector_id, vector=vector.tolist())],
            )

        if metadata is not None:
            # Sets the given keys, keeps the others (Qdrant ``set_payload``).
            self.client.set_payload(
                collection_name=collection_name,
                payload=dict(metadata),
                points=[vector_id],
            )

    def delete_vectors(self, collection_name: str, vector_ids: list) -> None:
        check_collection_name(collection_name)  # also a URL path segment
        if not self.client:
            raise RuntimeError("Adapter not initialized")

        point_ids = cast(list[int | str | UUID], vector_ids)

        # Cast to satisfy mypy: list[str] is compatible with list[int | str | UUID | PointId]
        self.client.delete(
            collection_name=collection_name,
            points_selector=PointIdsList(points=point_ids),
        )
        logger.debug(f"Deleted {len(vector_ids)} vectors from {collection_name}")

    def count_vectors(self, collection_name: str) -> int:
        check_collection_name(collection_name)  # also a URL path segment
        if not self.client:
            raise RuntimeError("Adapter not initialized")

        # Exact: ``indexed_vectors_count`` stays 0 below the indexing threshold, and
        # ``points_count`` is an estimate while segments are optimized.
        return self.client.count(collection_name=collection_name, exact=True).count

    def list_vectors(
        self,
        collection_name: str,
        limit: int = 100,
        cursor: str | None = None,
        include_vectors: bool = False,
    ) -> VectorPage:
        """Documents in point-id order (Qdrant scroll); the cursor is a point id."""
        check_collection_name(collection_name)  # also a URL path segment
        if not self.client:
            raise RuntimeError("Adapter not initialized")
        if limit <= 0:
            raise ValueError("limit must be a positive integer")

        # Point ids are unsigned integers or UUIDs; the cursor carries either as text.
        offset: int | str | None = (
            int(cursor) if cursor is not None and cursor.isdigit() else cursor
        )
        points, next_offset = self.client.scroll(
            collection_name=collection_name,
            limit=limit,
            offset=offset,
            with_payload=True,
            with_vectors=include_vectors,
        )
        documents = []
        for point in points:
            vector = point.vector if include_vectors else None
            documents.append(
                VectorDocument(
                    id=str(point.id),
                    vector=np.array(vector)
                    if isinstance(vector, list)
                    else np.array([]),
                    metadata=metadata_from_stored(point.payload),
                )
            )
        return VectorPage(
            documents=documents,
            next_cursor=str(next_offset) if next_offset is not None else None,
        )

    def get_collection_info(self, collection_name: str) -> CollectionInfo:
        check_collection_name(collection_name)  # also a URL path segment
        if not self.client:
            raise RuntimeError("Adapter not initialized")

        return _describe(
            collection_name, self.client.get_collection(collection_name=collection_name)
        )

    def close(self) -> None:
        if self.client:
            self.client.close()
            self.client = None
            logger.info("Closed connection to Qdrant")
