"""Document port client with explicit namespaces and no operation replay."""

from collections.abc import Sequence

from naas_abi_core.engine.nats_aggregation import (
    decode_aggregation,
    encode_groupings,
)
from naas_abi_core.engine.nats_rpc import NatsRPCClient
from naas_abi_core.services.document.adapters.document_nats_codec import (
    ERRORS,
    decode_document,
    decode_spec,
    encode_event,
    encode_operation,
    encode_order,
    encode_spec,
    encode_where,
)
from naas_abi_core.services.document.DocumentPort import (
    BatchOperation,
    CollectionSpec,
    Document,
    DocumentStorageError,
    DocumentWrite,
    Event,
    OrderBy,
    Page,
    Predicate,
    Value,
    validate_batch,
    validate_version,
    validate_writes,
)
from naas_abi_core.services.iam.enforcement import raise_authorization_error
from naas_abi_core.utils.aggregation import Aggregation, Grouping
from naas_abi_proto.document.v1 import document_pb2 as pb
from naas_abi_proto.document.values import encode_data


class DocumentSecondaryAdapterNATSClient(NatsRPCClient):
    def close(self) -> None:
        super().close()
        self._document_closed = True

    def _request(self, operation, request, response_type):
        if getattr(self, "_document_closed", False):
            raise DocumentStorageError("Document client is closed")
        request.context.CopyFrom(self._context())
        response = self._call(
            f"abi.svc.document.v1.{operation}", request, response_type
        )
        if response.HasField("error"):
            raise_authorization_error(response.error.code, response.error.message)
            error = ERRORS.get(response.error.code, RuntimeError)(
                response.error.message
            )
            if "failed_index" in response.DESCRIPTOR.fields_by_name and (
                response.HasField("failed_index")
            ):
                error.index = response.failed_index  # type: ignore[attr-defined]
                prefix = f"Batch operation {response.failed_index}: "
                if not response.error.message.startswith(prefix):
                    # Codes whose message is the code alone (VERSION_CONFLICT...).
                    error.args = (prefix + response.error.message,)
            raise error
        return response

    def ensure_collection(self, namespace: str, spec: CollectionSpec) -> None:
        self._request(
            "ensure_collection",
            pb.EnsureCollectionRequest(namespace=namespace, spec=encode_spec(spec)),
            pb.EnsureCollectionResponse,
        )

    def drop_collection(self, namespace: str, collection: str) -> None:
        self._request(
            "drop_collection",
            pb.DropCollectionRequest(namespace=namespace, collection=collection),
            pb.DropCollectionResponse,
        )

    def collection_spec(self, namespace: str, collection: str) -> CollectionSpec:
        return decode_spec(
            self._request(
                "collection_spec",
                pb.CollectionSpecRequest(namespace=namespace, collection=collection),
                pb.CollectionSpecResponse,
            ).spec
        )

    def collections(self, namespace: str) -> list[str]:
        return list(
            self._request(
                "collections",
                pb.CollectionsRequest(namespace=namespace),
                pb.CollectionsResponse,
            ).collections
        )

    def namespaces(self) -> list[str]:
        """Needs a platform service identity on the server (PermissionError otherwise)."""
        return list(
            self._request(
                "namespaces", pb.NamespacesRequest(), pb.NamespacesResponse
            ).namespaces
        )

    def put(
        self,
        namespace: str,
        collection: str,
        id: str,
        data: dict[str, Value],
        if_version: int | None,
    ) -> Document:
        validate_version(if_version)
        return decode_document(
            self._request(
                "put",
                pb.PutRequest(
                    namespace=namespace,
                    collection=collection,
                    id=id,
                    data=encode_data(data),
                    if_version=if_version,
                ),
                pb.PutResponse,
            ).document
        )

    def put_batch(self, namespace: str, writes: Sequence[DocumentWrite]) -> list[int]:
        """One request for the whole batch (RPC overflow past the broker
        limit); the engine applies it in one transaction."""
        writes = validate_writes(writes, data=False)
        if not writes:
            return []
        return list(
            self._request(
                "put_batch",
                pb.PutBatchRequest(
                    namespace=namespace,
                    writes=[
                        pb.BatchWrite(
                            collection=write.collection,
                            id=write.id,
                            data=encode_data(write.data),
                            if_version=write.if_version,
                        )
                        for write in writes
                    ],
                ),
                pb.PutBatchResponse,
            ).versions
        )

    def get(self, namespace: str, collection: str, id: str) -> Document:
        return decode_document(
            self._request(
                "get",
                pb.GetRequest(namespace=namespace, collection=collection, id=id),
                pb.GetResponse,
            ).document
        )

    def delete(
        self, namespace: str, collection: str, id: str, if_version: int | None
    ) -> None:
        validate_version(if_version)
        self._request(
            "delete",
            pb.DeleteRequest(
                namespace=namespace, collection=collection, id=id, if_version=if_version
            ),
            pb.DeleteResponse,
        )

    def find(
        self,
        namespace: str,
        collection: str,
        where: Sequence[Predicate],
        order_by: OrderBy,
        limit: int,
        cursor: str | None,
        *,
        max_bytes: int | None = None,
    ) -> Page:
        response = self._request(
            "find",
            pb.FindRequest(
                namespace=namespace,
                collection=collection,
                where=encode_where(where),
                order_by=encode_order(order_by),
                limit=limit,
                cursor=cursor,
                max_bytes=max_bytes,
            ),
            pb.FindResponse,
        )
        return Page(
            [decode_document(d) for d in response.items],
            response.cursor if response.HasField("cursor") else None,
        )

    def count(self, namespace: str, collection: str, where: Sequence[Predicate]) -> int:
        return self._request(
            "count",
            pb.CountRequest(
                namespace=namespace, collection=collection, where=encode_where(where)
            ),
            pb.CountResponse,
        ).count

    def aggregate(
        self,
        namespace: str,
        collection: str,
        where: Sequence[Predicate],
        groupings: Sequence[Grouping],
        order_by: OrderBy,
        limit: int | None,
    ) -> Aggregation:
        return decode_aggregation(
            self._request(
                "aggregate",
                pb.AggregateRequest(
                    namespace=namespace,
                    collection=collection,
                    where=encode_where(where),
                    groupings=encode_groupings(groupings),
                    order_by=encode_order(order_by),
                    limit=limit,
                ),
                pb.AggregateResponse,
            ).aggregation
        )

    def batch(
        self,
        namespace: str,
        partition: str,
        operations: Sequence[BatchOperation],
        events: Sequence[Event],
    ) -> list[Document | None]:
        # The limits hold before any I/O; the server checks them again.
        operations, events = validate_batch(partition, operations, events)
        response = self._request(
            "batch",
            pb.BatchRequest(
                namespace=namespace,
                partition=partition,
                operations=[encode_operation(o) for o in operations],
                events=[encode_event(e) for e in events],
            ),
            pb.BatchResponse,
        )
        return [
            decode_document(r.document) if r.HasField("document") else None
            for r in response.results
        ]
