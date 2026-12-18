"""NATS RPC client adapter for the vector_store kernel domain.

Implements ``IVectorStorePort`` by calling out to a remote
``VectorStorePrimaryAdapterNATS`` over NATS request/reply -- see
``naas_abi_core/proto/vector_store/v1/vector_store.proto`` for the wire
contract and ``naas_abi_core/proto/README.md`` for why it lives there.

Shared connection, token, timeout, and reply handling live in
``naas_abi_core.engine.nats_rpc.NatsRPCClient``. Calls are never replayed
by the transport after failure; a timeout may hide a completed operation.

Auth (see ``naas_abi_core.engine.nats_auth``): the client's credentials
(the engine's own tokens, or a service key's) put an ES256 engine token on
the ``Nats-Auth-Token`` header of every request, renewed at half its
life. ``VectorStorePrimaryAdapterNATS`` must read the token
from that exact header -- both sides read ``AUTH_HEADER`` from
``vector_store_nats_contract``, a neutral module neither adapter owns, so
this file never has to import from the primary adapter's module (or vice
versa) just to agree on a header name.

This client targets the raw ``IVectorStorePort`` -- the same as every other
concrete adapter here (Qdrant, QdrantInMemory, SqliteVec) -- and is plugged
into ``VectorStoreService(adapter=...)`` exactly like them. The richer
domain methods (``ensure_collection``, ``add_documents``, ``search_similar``,
...) live entirely in ``VectorStoreService`` and stay unaffected by this
client except that each underlying port call now goes over the network.

``create_collection``'s ``**kwargs`` is deliberately not part of this wire
contract -- see the ``.proto`` file's header comment for why. If a caller
ever passes one, this client raises ``NotImplementedError`` rather than
silently dropping it (the same "reject explicitly, never silently degrade"
stance ``ObjectStorageSecondaryAdapterNATSClient`` takes on its two
streaming methods).

Keyword search (``search_text``, ``supports_text_search``) runs on the
engine's own store: ``supports_text_search`` asks the engine, which answers
from its adapter. An engine older than these subjects has nobody serving them:
``supports_text_search`` then answers False at once (no wait for a handover;
a timeout is False too), and ``search_text`` raises ``NotImplementedError``,
as it does when the engine's store answers ``UNIMPLEMENTED``.

A collection's embedding model travels with it: ``create_collection`` sends it,
``get_collection_info`` reads it (None when unset: nothing recorded, or an engine
older than the field, which also ignores it on create), and
``set_collection_embedding_model`` has its own subject; a refusal comes back as
``EmbeddingModelLockedError``, and an engine that does not serve the subject
raises ``NotImplementedError``. The engine never embeds.

``close()`` is a special case worth flagging up front: it does NOT invoke
the ``close`` RPC. See its docstring below -- in short, the adapter behind
``VectorStorePrimaryAdapterNATS`` is shared across every concurrent caller,
so one caller's ``close()`` must only release *that caller's* NATS
connection, never the shared store connection underneath the server.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import numpy as np
from naas_abi_core.engine.nats_auth import TokenSource
from naas_abi_core.engine.nats_rpc import NatsRPCClient, NatsRPCError
from naas_abi_core.proto.common.v1 import common_pb2
from naas_abi_core.proto.vector_store.v1 import vector_store_pb2
from naas_abi_core.services.iam.enforcement import raise_authorization_error
from naas_abi_core.services.vector_store.adapters.vector_store_nats_codec import (
    document_to_pb,
    object_to_pb,
    pb_to_document,
    pb_to_search_result,
    vector_to_pb,
)
from naas_abi_core.services.vector_store.adapters.vector_store_nats_contract import (
    AUTH_HEADER,
    SUBJECT_PREFIX,
    TRANSFER_PREFIX,
)
from naas_abi_core.services.vector_store.adapters.vector_store_stream_codec import (
    decode_frame,
)
from naas_abi_core.services.vector_store.IVectorStorePort import (
    CollectionInfo,
    CollectionNotFoundError,
    EmbeddingModelLockedError,
    IVectorStorePort,
    SearchResult,
    VectorDocument,
    VectorPage,
)
from nats.errors import NoRespondersError


def _raise_for_error(error: common_pb2.CallError) -> None:
    """Raise the exception matching ``error.code``.

    ``IVectorStorePort`` declares no typed exceptions of its own -- see
    ``VectorStorePrimaryAdapterNATS``'s module docstring -- so unlike
    ``ObjectStorageSecondaryAdapterNATSClient._raise_for_error`` there is no
    known-domain-exception branch here: every server-reported failure other
    than an auth failure surfaces as a plain ``RuntimeError`` carrying the
    wire code, matching what an in-process adapter failure would look like
    to ``VectorStoreService`` (a bare exception it republishes as a
    ``VectorStoreError`` event and reraises). The exceptions are the outcomes
    of authorization, a missing collection, an invalid argument and what the
    engine's store cannot do (``UNIMPLEMENTED``, ``NotImplementedError``).
    """
    raise_authorization_error(error.code, error.message)
    if error.code == "COLLECTION_NOT_FOUND":
        raise CollectionNotFoundError("", message=error.message)
    if error.code == "INVALID_ARGUMENT":
        raise ValueError(error.message)
    if error.code == "EMBEDDING_MODEL_LOCKED":
        raise EmbeddingModelLockedError("", message=error.message)
    if error.code == "UNIMPLEMENTED":
        raise NotImplementedError(error.message)
    raise RuntimeError(f"vector_store NATS RPC failed ({error.code}): {error.message}")


class VectorStoreSecondaryAdapterNATSClient(NatsRPCClient, IVectorStorePort):
    """Calls a remote ``VectorStorePrimaryAdapterNATS`` over NATS RPC."""

    def __init__(
        self,
        nats_url: str,
        credentials: TokenSource,
        timeout_seconds: float = 10.0,
    ) -> None:
        super().__init__(
            nats_url,
            credentials,
            timeout_seconds,
            auth_header=AUTH_HEADER,
        )

    def close(self) -> None:
        """Release this client's transport; never close the shared remote store."""
        super().close()

    # ------------------------------------------------------------------
    # IVectorStorePort.
    # ------------------------------------------------------------------

    def initialize(self) -> None:
        request = vector_store_pb2.InitializeRequest(context=self._context())
        response = self._call(
            f"{SUBJECT_PREFIX}.initialize", request, vector_store_pb2.InitializeResponse
        )
        if response.HasField("error"):
            _raise_for_error(response.error)

    def create_collection(
        self,
        collection_name: str,
        dimension: int,
        distance_metric: str = "cosine",
        embedding_model: str | None = None,
        **kwargs: Any,
    ) -> None:
        if kwargs:
            raise NotImplementedError(
                "VectorStoreSecondaryAdapterNATSClient.create_collection does not "
                "support adapter-specific kwargs: they are out of scope for the v1 "
                f"vector_store NATS RPC contract. Got: {sorted(kwargs)}"
            )
        request = vector_store_pb2.CreateCollectionRequest(
            context=self._context(),
            collection_name=collection_name,
            dimension=dimension,
            distance_metric=distance_metric,
            embedding_model=embedding_model,
        )
        response = self._call(
            f"{SUBJECT_PREFIX}.create_collection",
            request,
            vector_store_pb2.CreateCollectionResponse,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)

    def set_collection_embedding_model(
        self,
        collection_name: str,
        embedding_model: str | None,
        correct: bool = False,
    ) -> None:
        """Set on the engine's store; ``NotImplementedError`` when no engine serves
        the subject (an older one). An engine older than ``correct`` ignores it, and
        refuses a locked model as before."""
        request = vector_store_pb2.SetCollectionEmbeddingModelRequest(
            context=self._context(),
            collection_name=collection_name,
            embedding_model=embedding_model,
            correct=correct,
        )
        try:
            response = self._call(
                f"{SUBJECT_PREFIX}.set_collection_embedding_model",
                request,
                vector_store_pb2.SetCollectionEmbeddingModelResponse,
            )
        except NoRespondersError as exc:
            raise NotImplementedError(
                "The vector_store engine does not serve set_collection_embedding_model"
            ) from exc
        if response.HasField("error"):
            _raise_for_error(response.error)

    def delete_collection(self, collection_name: str) -> None:
        request = vector_store_pb2.DeleteCollectionRequest(
            context=self._context(), collection_name=collection_name
        )
        response = self._call(
            f"{SUBJECT_PREFIX}.delete_collection",
            request,
            vector_store_pb2.DeleteCollectionResponse,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)

    def list_collections(self) -> list[str]:
        request = vector_store_pb2.ListCollectionsRequest(context=self._context())
        response = self._call(
            f"{SUBJECT_PREFIX}.list_collections",
            request,
            vector_store_pb2.ListCollectionsResponse,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)
        return list(response.collections.names)

    def store_vectors(
        self, collection_name: str, documents: list[VectorDocument]
    ) -> None:
        request = vector_store_pb2.StoreVectorsRequest(
            context=self._context(),
            collection_name=collection_name,
            documents=[document_to_pb(doc) for doc in documents],
        )
        response = self._call(
            f"{SUBJECT_PREFIX}.store_vectors",
            request,
            vector_store_pb2.StoreVectorsResponse,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)

    def search(
        self,
        collection_name: str,
        query_vector: np.ndarray,
        k: int = 10,
        filter: dict[str, Any] | None = None,
        include_vectors: bool = False,
        include_metadata: bool = True,
    ) -> list[SearchResult]:
        request = vector_store_pb2.SearchRequest(
            context=self._context(),
            collection_name=collection_name,
            query_vector=[float(v) for v in query_vector.tolist()],
            k=k,
            filter=object_to_pb(filter),
            include_vectors=include_vectors,
            include_metadata=include_metadata,
        )
        response = self._call(
            f"{SUBJECT_PREFIX}.search", request, vector_store_pb2.SearchResponse
        )
        if response.HasField("error"):
            _raise_for_error(response.error)
        return [pb_to_search_result(result) for result in response.results.results]

    def search_text(
        self,
        collection_name: str,
        query: str,
        fields: list[str] | None = None,
        k: int = 10,
        filter: dict[str, Any] | None = None,
        include_vectors: bool = False,
    ) -> list[SearchResult]:
        """Keyword search on the engine's store. ``NotImplementedError`` when that
        store cannot, or when no engine serves the subject (an older one)."""
        request = vector_store_pb2.SearchTextRequest(
            context=self._context(),
            collection_name=collection_name,
            query=query,
            fields=list(fields or ()),
            k=k,
            filter=object_to_pb(filter),
            include_vectors=include_vectors,
        )
        try:
            response = self._call(
                f"{SUBJECT_PREFIX}.search_text",
                request,
                vector_store_pb2.SearchTextResponse,
            )
        except NoRespondersError as exc:
            raise NotImplementedError(
                "The vector_store engine does not serve keyword search"
            ) from exc
        if response.HasField("error"):
            _raise_for_error(response.error)
        return [pb_to_search_result(result) for result in response.results.results]

    def supports_text_search(self) -> bool:
        """Whether the engine's store searches by keyword, as the engine answers.
        False when nobody serves the subject (an engine older than it: asked once,
        not retried through a handover) or nobody answers in time."""
        request = vector_store_pb2.SupportsTextSearchRequest(context=self._context())
        try:
            response = self._call(
                f"{SUBJECT_PREFIX}.supports_text_search",
                request,
                vector_store_pb2.SupportsTextSearchResponse,
                retry_no_responders=False,
            )
        except (NoRespondersError, TimeoutError):
            return False
        if response.HasField("error"):
            _raise_for_error(response.error)
        return response.supported

    def get_vector(
        self, collection_name: str, vector_id: str, include_vector: bool = True
    ) -> VectorDocument | None:
        request = vector_store_pb2.GetVectorRequest(
            context=self._context(),
            collection_name=collection_name,
            vector_id=vector_id,
            include_vector=include_vector,
        )
        response = self._call(
            f"{SUBJECT_PREFIX}.get_vector", request, vector_store_pb2.GetVectorResponse
        )
        if response.HasField("error"):
            _raise_for_error(response.error)
        if not response.found.HasField("document"):
            return None
        return pb_to_document(response.found.document)

    def update_vector(
        self,
        collection_name: str,
        vector_id: str,
        vector: np.ndarray | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        request = vector_store_pb2.UpdateVectorRequest(
            context=self._context(),
            collection_name=collection_name,
            vector_id=vector_id,
            vector=vector_to_pb(vector),
            metadata=object_to_pb(metadata),
        )
        response = self._call(
            f"{SUBJECT_PREFIX}.update_vector",
            request,
            vector_store_pb2.UpdateVectorResponse,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)

    def delete_vectors(self, collection_name: str, vector_ids: list[str]) -> None:
        request = vector_store_pb2.DeleteVectorsRequest(
            context=self._context(),
            collection_name=collection_name,
            vector_ids=vector_ids,
        )
        response = self._call(
            f"{SUBJECT_PREFIX}.delete_vectors",
            request,
            vector_store_pb2.DeleteVectorsResponse,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)

    def count_vectors(self, collection_name: str) -> int:
        request = vector_store_pb2.CountVectorsRequest(
            context=self._context(), collection_name=collection_name
        )
        response = self._call(
            f"{SUBJECT_PREFIX}.count_vectors",
            request,
            vector_store_pb2.CountVectorsResponse,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)
        return response.count

    def list_vectors(
        self,
        collection_name: str,
        limit: int = 100,
        cursor: str | None = None,
        include_vectors: bool = False,
    ) -> VectorPage:
        request = vector_store_pb2.ListVectorsRequest(
            context=self._context(),
            collection_name=collection_name,
            limit=limit,
            cursor=cursor,
            include_vectors=include_vectors,
        )
        response = self._call(
            f"{SUBJECT_PREFIX}.list_vectors",
            request,
            vector_store_pb2.ListVectorsResponse,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)
        page = response.page
        return VectorPage(
            documents=[pb_to_document(document) for document in page.documents],
            next_cursor=page.next_cursor if page.HasField("next_cursor") else None,
        )

    @contextmanager
    def list_vectors_stream(
        self, collection_name: str, *, include_vectors: bool = False
    ) -> Iterator[Iterator[VectorDocument]]:
        """Documents fetched as the caller iterates, over a transfer stream.
        Leaving the block closes the session."""
        request = vector_store_pb2.ListVectorsRequest(
            collection_name=collection_name, include_vectors=include_vectors
        )
        with self._transfer_stream(
            TRANSFER_PREFIX,
            "list_vectors",
            request.SerializeToString(),
            _raise_for_error,
        ) as frames:
            if frames is None:
                raise NatsRPCError(
                    "UNAVAILABLE", "No vector_store engine streams listings"
                )
            yield (
                pb_to_document(document)
                for frame in frames
                for document in decode_frame(frame)
            )

    def get_collection_info(self, collection_name: str) -> CollectionInfo:
        request = vector_store_pb2.GetCollectionInfoRequest(
            context=self._context(), collection_name=collection_name
        )
        response = self._call(
            f"{SUBJECT_PREFIX}.get_collection_info",
            request,
            vector_store_pb2.GetCollectionInfoResponse,
        )
        if response.HasField("error"):
            _raise_for_error(response.error)
        info = response.info
        return CollectionInfo(
            name=info.name,
            dimension=info.dimension if info.HasField("dimension") else None,
            distance_metric=info.distance_metric
            if info.HasField("distance_metric")
            else None,
            size=info.size,
            embedding_model=info.embedding_model
            if info.HasField("embedding_model")
            else None,
        )

    # Note: `close()` (IVectorStorePort's close, not a network call) is
    # defined once already, up in the connection-lifecycle section above --
    # see that method's docstring for why this client never sends the
    # `close` RPC itself.
