import logging
import os
import threading
import uuid
from typing import Any, cast
from uuid import UUID

import numpy as np
from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    MatchValue,
    PointIdsList,
    PointStruct,
    PointVectors,
    UpdateStatus,
    VectorParams,
)

from ..IVectorStorePort import (
    DEFAULT_TEXT_FIELDS,
    CollectionInfo,
    IVectorStorePort,
    SearchResult,
    VectorDocument,
    VectorPage,
    check_collection_name,
    scan_text,
)

logger = logging.getLogger(__name__)


_METRIC_NAMES = {
    Distance.COSINE: "cosine",
    Distance.EUCLID: "euclidean",
    Distance.DOT: "dot",
    Distance.MANHATTAN: "l1",
}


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
    )


class QdrantInMemoryAdapter(IVectorStorePort):
    """Local Qdrant adapter.

    Uses embedded Qdrant mode for both ephemeral (`:memory:`) and durable
    filesystem-backed persistence.
    """

    def __init__(
        self,
        storage_path: str = ":memory:",
        timeout: int = 300,
    ) -> None:
        self.storage_path = storage_path
        self.timeout = timeout
        self.client: QdrantClient | None = None
        self._lock = threading.RLock()

    def initialize(self) -> None:
        with self._lock:
            if self.client is not None:
                return

            if self.storage_path == ":memory:":
                self.client = QdrantClient(location=":memory:", timeout=self.timeout)
                logger.info("Initialized in-memory local Qdrant")
                return

            os.makedirs(self.storage_path, exist_ok=True)
            self.client = QdrantClient(path=self.storage_path, timeout=self.timeout)
            logger.info("Initialized local Qdrant at %s", self.storage_path)

    def _require_initialized(self) -> QdrantClient:
        if self.client is None:
            raise RuntimeError("Adapter not initialized")
        return self.client

    @staticmethod
    def _point_id(vector_id: str) -> str:
        return str(uuid.uuid5(uuid.NAMESPACE_URL, vector_id))

    @staticmethod
    def _get_distance_metric(metric: str) -> Distance:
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
        **kwargs,
    ) -> None:
        check_collection_name(collection_name)
        with self._lock:
            client = self._require_initialized()
            client.create_collection(
                collection_name=collection_name,
                vectors_config=VectorParams(
                    size=dimension, distance=self._get_distance_metric(distance_metric)
                ),
                **kwargs,
            )

    def delete_collection(self, collection_name: str) -> None:
        check_collection_name(collection_name)
        with self._lock:
            client = self._require_initialized()
            client.delete_collection(collection_name=collection_name)

    def list_collections(self) -> list[str]:
        with self._lock:
            client = self._require_initialized()
            collections = client.get_collections()
            return [c.name for c in collections.collections]

    def store_vectors(
        self, collection_name: str, documents: list[VectorDocument]
    ) -> None:
        check_collection_name(collection_name)
        with self._lock:
            client = self._require_initialized()
            points = []
            for doc in documents:
                payload = {}
                if doc.metadata:
                    payload.update(doc.metadata)
                if doc.payload:
                    payload["payload"] = doc.payload
                payload["_abi_id"] = doc.id
                payload["_abi_vector"] = doc.vector.tolist()

                points.append(
                    PointStruct(
                        id=self._point_id(doc.id),
                        vector=doc.vector.tolist(),
                        payload=payload,
                    )
                )

            operation_info = client.upsert(
                collection_name=collection_name, points=points
            )
            if operation_info.status != UpdateStatus.COMPLETED:
                raise RuntimeError(f"Failed to store vectors: {operation_info}")

    def search(
        self,
        collection_name: str,
        query_vector: np.ndarray,
        k: int = 10,
        filter: dict[str, Any] | None = None,
        include_vectors: bool = False,
        include_metadata: bool = True,
    ) -> list[SearchResult]:
        check_collection_name(collection_name)
        with self._lock:
            client = self._require_initialized()

            search_filter = None
            if filter:
                conditions = [
                    FieldCondition(key=key, match=MatchValue(value=value))
                    for key, value in filter.items()
                ]
                if conditions:
                    search_filter = Filter(must=cast(Any, conditions))

            search_result = client.query_points(
                collection_name=collection_name,
                query=query_vector.tolist(),
                limit=k,
                query_filter=search_filter,
                with_vectors=include_vectors,
                with_payload=include_metadata,
            )

            return [
                SearchResult(
                    id=str(hit.payload.get("_abi_id", hit.id))
                    if hit.payload
                    else str(hit.id),
                    score=hit.score,
                    vector=(
                        np.array(hit.payload["_abi_vector"])
                        if include_vectors
                        and hit.payload
                        and "_abi_vector" in hit.payload
                        else (
                            np.array(hit.vector)
                            if include_vectors and hit.vector is not None
                            else None
                        )
                    ),
                    metadata={
                        k: v
                        for k, v in dict(hit.payload).items()
                        if k not in {"payload", "_abi_id", "_abi_vector"}
                    }
                    if hit.payload and include_metadata
                    else None,
                    payload=hit.payload.get("payload")
                    if hit.payload and "payload" in hit.payload
                    else None,
                )
                for hit in search_result.points
            ]

    def search_text(
        self,
        collection_name: str,
        query: str,
        fields: list[str] | None = None,
        k: int = 10,
        filter: dict[str, Any] | None = None,
        include_vectors: bool = False,
    ) -> list[SearchResult]:
        """A substring scan of the collection, in ``list_vectors`` order."""
        check_collection_name(collection_name)
        with self.list_vectors_stream(
            collection_name, include_vectors=include_vectors
        ) as documents:
            return scan_text(
                documents,
                query,
                list(fields or DEFAULT_TEXT_FIELDS),
                k,
                filter=filter,
                include_vectors=include_vectors,
            )

    def supports_text_search(self) -> bool:
        return True

    def get_vector(
        self, collection_name: str, vector_id: str, include_vector: bool = True
    ) -> VectorDocument | None:
        check_collection_name(collection_name)
        with self._lock:
            client = self._require_initialized()
            points = client.retrieve(
                collection_name=collection_name,
                ids=[self._point_id(vector_id)],
                with_vectors=include_vector,
                with_payload=True,
            )

            if not points:
                return None

            point = points[0]
            payload = dict(point.payload) if point.payload else {}
            vector_array = (
                np.array(payload["_abi_vector"])
                if include_vector and "_abi_vector" in payload
                else (
                    np.array(point.vector)
                    if include_vector and point.vector is not None
                    else np.array([])
                )
            )
            return VectorDocument(
                id=str(payload.get("_abi_id", vector_id)),
                vector=vector_array,
                metadata={
                    k: v
                    for k, v in payload.items()
                    if k not in {"payload", "_abi_id", "_abi_vector"}
                },
                payload=payload.get("payload"),
            )

    def update_vector(
        self,
        collection_name: str,
        vector_id: str,
        vector: np.ndarray | None = None,
        metadata: dict[str, Any] | None = None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        check_collection_name(collection_name)
        with self._lock:
            client = self._require_initialized()

            if vector is not None:
                client.update_vectors(
                    collection_name=collection_name,
                    points=[
                        PointVectors(
                            id=self._point_id(vector_id),
                            vector=vector.tolist(),
                        )
                    ],
                )

            if metadata is not None or payload is not None or vector is not None:
                new_payload = {}
                if metadata:
                    new_payload.update(metadata)
                if payload:
                    new_payload["payload"] = payload
                new_payload["_abi_id"] = vector_id
                if vector is not None:
                    new_payload["_abi_vector"] = vector.tolist()

                client.set_payload(
                    collection_name=collection_name,
                    payload=new_payload,
                    points=[self._point_id(vector_id)],
                )

    def delete_vectors(self, collection_name: str, vector_ids: list[str]) -> None:
        check_collection_name(collection_name)
        with self._lock:
            client = self._require_initialized()
            point_ids = cast(
                list[int | str | UUID],
                [self._point_id(vector_id) for vector_id in vector_ids],
            )
            client.delete(
                collection_name=collection_name,
                points_selector=PointIdsList(points=point_ids),
            )

    def count_vectors(self, collection_name: str) -> int:
        check_collection_name(collection_name)
        with self._lock:
            client = self._require_initialized()
            collection_info = client.get_collection(collection_name=collection_name)
            return collection_info.points_count or 0

    def list_vectors(
        self,
        collection_name: str,
        limit: int = 100,
        cursor: str | None = None,
        include_vectors: bool = False,
    ) -> VectorPage:
        """Documents in point-id order (Qdrant scroll); the cursor is a point id."""
        check_collection_name(collection_name)
        if limit <= 0:
            raise ValueError("limit must be a positive integer")
        with self._lock:
            client = self._require_initialized()
            points, next_offset = client.scroll(
                collection_name=collection_name,
                limit=limit,
                offset=cursor,
                with_payload=True,
                with_vectors=False,  # exact values are kept in the payload
            )
            documents = []
            for point in points:
                payload = dict(point.payload) if point.payload else {}
                documents.append(
                    VectorDocument(
                        id=str(payload.get("_abi_id", point.id)),
                        vector=np.array(payload["_abi_vector"])
                        if include_vectors and "_abi_vector" in payload
                        else np.array([]),
                        metadata={
                            k: v
                            for k, v in payload.items()
                            if k not in {"payload", "_abi_id", "_abi_vector"}
                        },
                        payload=payload.get("payload"),
                    )
                )
            return VectorPage(
                documents=documents,
                next_cursor=str(next_offset) if next_offset is not None else None,
            )

    def get_collection_info(self, collection_name: str) -> CollectionInfo:
        check_collection_name(collection_name)
        with self._lock:
            client = self._require_initialized()
            return _describe(
                collection_name, client.get_collection(collection_name=collection_name)
            )

    def close(self) -> None:
        with self._lock:
            if self.client is not None:
                self.client.close()
                self.client = None
