"""NATS RPC primary adapter for the vector_store kernel domain.

Exposes the ``VectorStoreService`` as a NATS micro-service (see
``naas_abi_core/proto/vector_store/v1/vector_store.proto`` for the wire
contract and ``naas_abi_core/proto/README.md`` for why it lives there). This
is the server side; the matching client is
``VectorStoreSecondaryAdapterNATSClient``.

Auth (see ``naas_abi_core.engine.nats_auth``): every incoming request
must carry an engine token, verified against the JWKS, in the ``Nats-Auth-Token`` header
(``AUTH_HEADER``, imported from ``vector_store_nats_contract`` below -- that's
a neutral module neither adapter owns, so this file and the client's don't
depend on each other; see that module's docstring for why).

The wire contract is the port's (``IVectorStorePort``): a remote
``VectorStoreService`` backed by ``VectorStoreSecondaryAdapterNATSClient``
composes its richer methods (``ensure_collection``, ``add_documents``, ...)
from these calls. Every endpoint goes through this engine's
``VectorStoreService`` through its port-shaped methods (``create_collection``,
``store_documents``, ``search``, ``search_text``, ``update_vector``,
``delete_vectors``, ``list_vectors``, ...), which take the port's arguments as given, so the wire
contract is the port's while a check in the domain service covers remote
callers too. The service emits the mutation audit events, once: a
remote facade stays unwired for events.

``create_collection``'s ``**kwargs`` is deliberately not part of this
contract -- see the ``.proto`` file's header comment -- so the endpoint below
never passes any.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from functools import partial
from typing import Any, TypeVar

import nats
import nats.micro
import numpy as np
from google.protobuf.message import DecodeError, Message
from naas_abi_core import logger
from naas_abi_core.engine.nats_auth import TokenVerifier
from naas_abi_core.engine.nats_dispatch import DomainRPCDispatcher
from naas_abi_core.engine.nats_rpc import (
    RequestPayloadError,
    authenticate_request,
    request_payload,
    respond_protobuf,
)
from naas_abi_core.engine.nats_tracing import TracedService, add_traced_service
from naas_abi_core.engine.nats_transfer import (
    ServiceWithTransfers,
    TransferHost,
    thread_frames,
)
from naas_abi_core.proto.common.v1 import common_pb2
from naas_abi_core.proto.vector_store.v1 import vector_store_pb2
from naas_abi_core.services.iam.enforcement import authorization_error_code
from naas_abi_core.services.iam.IAMPorts import (
    PermissionDeniedError,
    ResourceNotFoundError,
)
from naas_abi_core.services.vector_store.adapters.vector_store_nats_codec import (
    document_to_pb,
    pb_to_document,
    pb_to_metadata,
    pb_to_object,
    pb_to_vector,
    search_result_to_pb,
)
from naas_abi_core.services.vector_store.adapters.vector_store_nats_contract import (
    AUTH_HEADER,
    SERVICE_NAME,
    SERVICE_VERSION,
    SUBJECT_PREFIX,
    TRANSFER_PREFIX,
)
from naas_abi_core.services.vector_store.adapters.vector_store_stream_codec import (
    document_frames,
)
from naas_abi_core.services.vector_store.IVectorStorePort import (
    CollectionNotFoundError,
    EmbeddingModelLockedError,
    InvalidCollectionNameError,
    InvalidEmbeddingModelError,
    IVectorStorePort,
)
from naas_abi_core.services.vector_store.VectorStoreService import VectorStoreService
from nats.micro.request import Request

__all__ = [
    "AUTH_HEADER",
    "SERVICE_NAME",
    "SERVICE_VERSION",
    "SUBJECT_PREFIX",
    "VectorStorePrimaryAdapterNATS",
]

_RequestT = TypeVar("_RequestT", bound=Message)
_ResponseT = TypeVar("_ResponseT", bound=Message)


class VectorStorePrimaryAdapterNATS(ServiceWithTransfers):
    """Serves the ``VectorStoreService`` over NATS RPC (request/reply).

    Registers one NATS micro-service endpoint per ``IVectorStorePort``
    method. Each endpoint authenticates the caller via ``Nats-Auth-Token``
    before doing anything else, then decodes the Protobuf request, calls the
    service as that caller (its ``CallContext``), and encodes a Protobuf
    response. Errors -- auth failures, anything unexpected -- are always
    reported as a normal response carrying a populated ``CallError``, never
    as a crashed handler or a raw NATS-level error.

    Besides authorization, a missing collection and an invalid name or
    embedding model (``INVALID_ARGUMENT``), a refused change of a filled
    collection's embedding model maps to ``EMBEDDING_MODEL_LOCKED``, a store
    that cannot do what is asked (``NotImplementedError``, e.g. ``search_text``
    on a backend without keyword search) to ``UNIMPLEMENTED``; every
    other failure maps to ``INTERNAL``.
    """

    def __init__(
        self,
        service: VectorStoreService | IVectorStorePort,
        verifier: TokenVerifier,
    ) -> None:
        # A bare port (tests) is served through a VectorStoreService of its own.
        self._adapter = (
            service
            if isinstance(service, VectorStoreService)
            else VectorStoreService(service)
        )
        self._verifier = verifier
        self._dispatch = DomainRPCDispatcher(SERVICE_NAME)
        self._service: TracedService | None = None
        self._transfer = TransferHost(
            TRANSFER_PREFIX,
            verifier,
            self._transfer_frames,
            operations=("list_vectors",),
            chunk_bytes=1024 * 1024,
            error_mapper=self._transfer_error,
        )

    @staticmethod
    def _transfer_error(exc: Exception) -> tuple[str, str] | None:
        if isinstance(exc, CollectionNotFoundError):
            return "COLLECTION_NOT_FOUND", str(exc)
        return None

    async def start(self, nc: nats.NATS) -> None:
        """Register the ``vector_store`` NATS service on ``nc``.

        ``nc`` must already be connected -- this adapter never manages the
        connection lifecycle itself, only the service/endpoints layered on
        top of it. Calling this more than once is a no-op.
        """
        if self._service is not None:
            return

        service = await add_traced_service(
            nc,
            name=SERVICE_NAME,
            version=SERVICE_VERSION,
            description="ABI kernel vector_store domain, exposed over NATS RPC (v1).",
        )
        await service.add_endpoint(
            name="initialize",
            subject=f"{SUBJECT_PREFIX}.initialize",
            handler=self._handle_initialize,
        )
        await service.add_endpoint(
            name="create_collection",
            subject=f"{SUBJECT_PREFIX}.create_collection",
            handler=self._handle_create_collection,
        )
        await service.add_endpoint(
            name="set_collection_embedding_model",
            subject=f"{SUBJECT_PREFIX}.set_collection_embedding_model",
            handler=self._handle_set_collection_embedding_model,
        )
        await service.add_endpoint(
            name="delete_collection",
            subject=f"{SUBJECT_PREFIX}.delete_collection",
            handler=self._handle_delete_collection,
        )
        await service.add_endpoint(
            name="list_collections",
            subject=f"{SUBJECT_PREFIX}.list_collections",
            handler=self._handle_list_collections,
        )
        await service.add_endpoint(
            name="store_vectors",
            subject=f"{SUBJECT_PREFIX}.store_vectors",
            handler=self._handle_store_vectors,
        )
        await service.add_endpoint(
            name="search",
            subject=f"{SUBJECT_PREFIX}.search",
            handler=self._handle_search,
        )
        await service.add_endpoint(
            name="search_text",
            subject=f"{SUBJECT_PREFIX}.search_text",
            handler=self._handle_search_text,
        )
        await service.add_endpoint(
            name="supports_text_search",
            subject=f"{SUBJECT_PREFIX}.supports_text_search",
            handler=self._handle_supports_text_search,
        )
        await service.add_endpoint(
            name="get_vector",
            subject=f"{SUBJECT_PREFIX}.get_vector",
            handler=self._handle_get_vector,
        )
        await service.add_endpoint(
            name="update_vector",
            subject=f"{SUBJECT_PREFIX}.update_vector",
            handler=self._handle_update_vector,
        )
        await service.add_endpoint(
            name="delete_vectors",
            subject=f"{SUBJECT_PREFIX}.delete_vectors",
            handler=self._handle_delete_vectors,
        )
        await service.add_endpoint(
            name="count_vectors",
            subject=f"{SUBJECT_PREFIX}.count_vectors",
            handler=self._handle_count_vectors,
        )
        await service.add_endpoint(
            name="list_vectors",
            subject=f"{SUBJECT_PREFIX}.list_vectors",
            handler=self._handle_list_vectors,
        )
        await service.add_endpoint(
            name="get_collection_info",
            subject=f"{SUBJECT_PREFIX}.get_collection_info",
            handler=self._handle_get_collection_info,
        )
        await service.add_endpoint(
            name="close",
            subject=f"{SUBJECT_PREFIX}.close",
            handler=self._handle_close,
        )
        self._service = service
        await self._transfer.start(nc)

    # ------------------------------------------------------------------
    # Streamed listing: one transfer session per stream, produced on its own
    # thread one frame at a time (vector_store_stream_codec.py).
    # ------------------------------------------------------------------

    def _transfer_frames(
        self, operation: str, metadata: bytes, source: Any
    ) -> AsyncIterator[bytes]:
        request = vector_store_pb2.ListVectorsRequest.FromString(metadata)
        return thread_frames(partial(self._produce_listing, request))

    def _produce_listing(
        self,
        request: vector_store_pb2.ListVectorsRequest,
        emit: Callable[[bytes], bool],
    ) -> None:
        with self._adapter.list_documents_stream(
            request.collection_name, include_vectors=request.include_vectors
        ) as documents:
            for frame in document_frames(
                document_to_pb(document) for document in documents
            ):
                if not emit(frame):
                    return

    # ------------------------------------------------------------------
    # Shared request handling: auth, decode, dispatch, encode.
    # ------------------------------------------------------------------

    async def _handle(
        self,
        request: Request,
        request_cls: type[_RequestT],
        response_cls: Callable[..., _ResponseT],
        call: Callable[[_RequestT], _ResponseT],
    ) -> None:
        caller = await authenticate_request(request, self._verifier, response_cls)
        if caller is None:
            return

        parsed_request = request_cls()
        try:
            parsed_request.ParseFromString(await request_payload(request))
        except RequestPayloadError as exc:
            await self._respond_error(
                request, response_cls, exc.code, exc.message, retryable=False
            )
            return
        except DecodeError:
            await self._respond_error(
                request,
                response_cls,
                "INVALID_ARGUMENT",
                "invalid protobuf request",
                retryable=False,
            )
            return

        try:
            # The adapter port is synchronous and may block for seconds (network
            # round trips, slow backends). Every primary shares ONE event loop and
            # ONE connection (nats_runtime), so run the call on a worker thread:
            # inline it would stall every other endpoint of every service in the
            # process, plus nats-py's own PING/PONG handling.
            response = await self._dispatch.call(call, parsed_request, caller)
        except (PermissionDeniedError, ResourceNotFoundError) as exc:
            # The caller's authorization outcome, decided by the domain.
            await self._respond_error(
                request,
                response_cls,
                authorization_error_code(exc) or "PERMISSION_DENIED",
                str(exc),
                retryable=False,
            )
            return
        except CollectionNotFoundError as exc:
            await self._respond_error(
                request,
                response_cls,
                "COLLECTION_NOT_FOUND",
                str(exc),
                retryable=False,
            )
            return
        except (InvalidCollectionNameError, InvalidEmbeddingModelError) as exc:
            await self._respond_error(
                request, response_cls, "INVALID_ARGUMENT", str(exc), retryable=False
            )
            return
        except EmbeddingModelLockedError as exc:
            await self._respond_error(
                request,
                response_cls,
                "EMBEDDING_MODEL_LOCKED",
                str(exc),
                retryable=False,
            )
            return
        except NotImplementedError as exc:
            # The engine's store cannot do it (e.g. keyword search): say so.
            await self._respond_error(
                request,
                response_cls,
                "UNIMPLEMENTED",
                str(exc) or "not supported by this vector store",
                retryable=False,
            )
            return
        except Exception:  # noqa: BLE001 - a handler must never crash the service
            logger.opt(exception=True).error(
                f"VectorStorePrimaryAdapterNATS: unexpected error handling {request.subject!r}"
            )
            await self._respond_error(
                request, response_cls, "INTERNAL", "internal error", retryable=True
            )
            return

        await respond_protobuf(request, response, response_cls)

    @staticmethod
    async def _respond_error(
        request: Request,
        response_cls: Callable[..., Message],
        code: str,
        message: str,
        *,
        retryable: bool,
    ) -> None:
        response = response_cls(
            error=common_pb2.CallError(code=code, message=message, retryable=retryable)
        )
        await respond_protobuf(request, response, response_cls)

    # ------------------------------------------------------------------
    # Endpoint handlers -- one per IVectorStorePort method.
    # ------------------------------------------------------------------

    async def _handle_initialize(self, request: Request) -> None:
        await self._handle(
            request,
            vector_store_pb2.InitializeRequest,
            vector_store_pb2.InitializeResponse,
            self._call_initialize,
        )

    def _call_initialize(
        self, req: vector_store_pb2.InitializeRequest
    ) -> vector_store_pb2.InitializeResponse:
        self._adapter.initialize()
        return vector_store_pb2.InitializeResponse()

    async def _handle_create_collection(self, request: Request) -> None:
        await self._handle(
            request,
            vector_store_pb2.CreateCollectionRequest,
            vector_store_pb2.CreateCollectionResponse,
            self._call_create_collection,
        )

    def _call_create_collection(
        self, req: vector_store_pb2.CreateCollectionRequest
    ) -> vector_store_pb2.CreateCollectionResponse:
        self._adapter.create_collection(
            req.collection_name,
            req.dimension,
            req.distance_metric,
            embedding_model=req.embedding_model
            if req.HasField("embedding_model")
            else None,
        )
        return vector_store_pb2.CreateCollectionResponse()

    async def _handle_set_collection_embedding_model(self, request: Request) -> None:
        await self._handle(
            request,
            vector_store_pb2.SetCollectionEmbeddingModelRequest,
            vector_store_pb2.SetCollectionEmbeddingModelResponse,
            self._call_set_collection_embedding_model,
        )

    def _call_set_collection_embedding_model(
        self, req: vector_store_pb2.SetCollectionEmbeddingModelRequest
    ) -> vector_store_pb2.SetCollectionEmbeddingModelResponse:
        # Checked as ``CreateCollection`` on the collection by the service.
        self._adapter.set_collection_embedding_model(
            req.collection_name,
            req.embedding_model if req.HasField("embedding_model") else None,
            req.correct,
        )
        return vector_store_pb2.SetCollectionEmbeddingModelResponse()

    async def _handle_delete_collection(self, request: Request) -> None:
        await self._handle(
            request,
            vector_store_pb2.DeleteCollectionRequest,
            vector_store_pb2.DeleteCollectionResponse,
            self._call_delete_collection,
        )

    def _call_delete_collection(
        self, req: vector_store_pb2.DeleteCollectionRequest
    ) -> vector_store_pb2.DeleteCollectionResponse:
        self._adapter.delete_collection(req.collection_name)
        return vector_store_pb2.DeleteCollectionResponse()

    async def _handle_list_collections(self, request: Request) -> None:
        await self._handle(
            request,
            vector_store_pb2.ListCollectionsRequest,
            vector_store_pb2.ListCollectionsResponse,
            self._call_list_collections,
        )

    def _call_list_collections(
        self, req: vector_store_pb2.ListCollectionsRequest
    ) -> vector_store_pb2.ListCollectionsResponse:
        names = self._adapter.list_collections()
        return vector_store_pb2.ListCollectionsResponse(
            collections=vector_store_pb2.CollectionNames(names=names)
        )

    async def _handle_store_vectors(self, request: Request) -> None:
        await self._handle(
            request,
            vector_store_pb2.StoreVectorsRequest,
            vector_store_pb2.StoreVectorsResponse,
            self._call_store_vectors,
        )

    def _call_store_vectors(
        self, req: vector_store_pb2.StoreVectorsRequest
    ) -> vector_store_pb2.StoreVectorsResponse:
        documents = [pb_to_document(doc) for doc in req.documents]
        self._adapter.store_documents(req.collection_name, documents)
        return vector_store_pb2.StoreVectorsResponse()

    async def _handle_search(self, request: Request) -> None:
        await self._handle(
            request,
            vector_store_pb2.SearchRequest,
            vector_store_pb2.SearchResponse,
            self._call_search,
        )

    def _call_search(
        self, req: vector_store_pb2.SearchRequest
    ) -> vector_store_pb2.SearchResponse:
        query_vector = np.array(list(req.query_vector), dtype=np.float32)
        results = self._adapter.search(
            req.collection_name,
            query_vector,
            k=req.k,
            filter=pb_to_object(req, "filter"),
            include_vectors=req.include_vectors,
            include_metadata=req.include_metadata,
        )
        return vector_store_pb2.SearchResponse(
            results=vector_store_pb2.SearchResultList(
                results=[search_result_to_pb(result) for result in results]
            )
        )

    async def _handle_search_text(self, request: Request) -> None:
        await self._handle(
            request,
            vector_store_pb2.SearchTextRequest,
            vector_store_pb2.SearchTextResponse,
            self._call_search_text,
        )

    def _call_search_text(
        self, req: vector_store_pb2.SearchTextRequest
    ) -> vector_store_pb2.SearchTextResponse:
        # Checked as ``search`` (``Search`` on the collection) by the service.
        results = self._adapter.search_text(
            req.collection_name,
            req.query,
            fields=list(req.fields) or None,
            k=req.k,
            filter=pb_to_object(req, "filter"),
            include_vectors=req.include_vectors,
        )
        return vector_store_pb2.SearchTextResponse(
            results=vector_store_pb2.SearchResultList(
                results=[search_result_to_pb(result) for result in results]
            )
        )

    async def _handle_supports_text_search(self, request: Request) -> None:
        await self._handle(
            request,
            vector_store_pb2.SupportsTextSearchRequest,
            vector_store_pb2.SupportsTextSearchResponse,
            self._call_supports_text_search,
        )

    def _call_supports_text_search(
        self, req: vector_store_pb2.SupportsTextSearchRequest
    ) -> vector_store_pb2.SupportsTextSearchResponse:
        # The engine's own store answers: a capability, no resource to check.
        return vector_store_pb2.SupportsTextSearchResponse(
            supported=bool(self._adapter.supports_text_search())
        )

    async def _handle_get_vector(self, request: Request) -> None:
        await self._handle(
            request,
            vector_store_pb2.GetVectorRequest,
            vector_store_pb2.GetVectorResponse,
            self._call_get_vector,
        )

    def _call_get_vector(
        self, req: vector_store_pb2.GetVectorRequest
    ) -> vector_store_pb2.GetVectorResponse:
        document = self._adapter.get_document(
            req.collection_name, req.vector_id, req.include_vector
        )
        return vector_store_pb2.GetVectorResponse(
            found=vector_store_pb2.VectorDocumentOrNone(
                document=document_to_pb(document) if document is not None else None
            )
        )

    async def _handle_update_vector(self, request: Request) -> None:
        await self._handle(
            request,
            vector_store_pb2.UpdateVectorRequest,
            vector_store_pb2.UpdateVectorResponse,
            self._call_update_vector,
        )

    def _call_update_vector(
        self, req: vector_store_pb2.UpdateVectorRequest
    ) -> vector_store_pb2.UpdateVectorResponse:
        self._adapter.update_vector(
            req.collection_name,
            req.vector_id,
            vector=pb_to_vector(req.vector) if req.HasField("vector") else None,
            metadata=pb_to_metadata(req),
        )
        return vector_store_pb2.UpdateVectorResponse()

    async def _handle_delete_vectors(self, request: Request) -> None:
        await self._handle(
            request,
            vector_store_pb2.DeleteVectorsRequest,
            vector_store_pb2.DeleteVectorsResponse,
            self._call_delete_vectors,
        )

    def _call_delete_vectors(
        self, req: vector_store_pb2.DeleteVectorsRequest
    ) -> vector_store_pb2.DeleteVectorsResponse:
        self._adapter.delete_vectors(req.collection_name, list(req.vector_ids))
        return vector_store_pb2.DeleteVectorsResponse()

    async def _handle_count_vectors(self, request: Request) -> None:
        await self._handle(
            request,
            vector_store_pb2.CountVectorsRequest,
            vector_store_pb2.CountVectorsResponse,
            self._call_count_vectors,
        )

    def _call_count_vectors(
        self, req: vector_store_pb2.CountVectorsRequest
    ) -> vector_store_pb2.CountVectorsResponse:
        count = self._adapter.get_collection_size(req.collection_name)
        return vector_store_pb2.CountVectorsResponse(count=count)

    async def _handle_list_vectors(self, request: Request) -> None:
        await self._handle(
            request,
            vector_store_pb2.ListVectorsRequest,
            vector_store_pb2.ListVectorsResponse,
            self._call_list_vectors,
        )

    def _call_list_vectors(
        self, req: vector_store_pb2.ListVectorsRequest
    ) -> vector_store_pb2.ListVectorsResponse:
        page = self._adapter.list_vectors(
            req.collection_name,
            limit=req.limit or 100,
            cursor=req.cursor if req.HasField("cursor") else None,
            include_vectors=req.include_vectors,
        )
        return vector_store_pb2.ListVectorsResponse(
            page=vector_store_pb2.VectorPage(
                documents=[document_to_pb(document) for document in page.documents],
                next_cursor=page.next_cursor,
            )
        )

    async def _handle_get_collection_info(self, request: Request) -> None:
        await self._handle(
            request,
            vector_store_pb2.GetCollectionInfoRequest,
            vector_store_pb2.GetCollectionInfoResponse,
            self._call_get_collection_info,
        )

    def _call_get_collection_info(
        self, req: vector_store_pb2.GetCollectionInfoRequest
    ) -> vector_store_pb2.GetCollectionInfoResponse:
        info = self._adapter.get_collection_info(req.collection_name)
        return vector_store_pb2.GetCollectionInfoResponse(
            info=vector_store_pb2.CollectionInfo(
                name=info.name,
                dimension=info.dimension,
                distance_metric=info.distance_metric,
                size=info.size,
                embedding_model=info.embedding_model,
            )
        )

    async def _handle_close(self, request: Request) -> None:
        await self._handle(
            request,
            vector_store_pb2.CloseRequest,
            vector_store_pb2.CloseResponse,
            self._call_close,
        )

    def _call_close(
        self, req: vector_store_pb2.CloseRequest
    ) -> vector_store_pb2.CloseResponse:
        self._adapter.close()
        return vector_store_pb2.CloseResponse()
