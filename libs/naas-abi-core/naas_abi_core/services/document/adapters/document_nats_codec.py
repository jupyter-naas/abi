"""Document domain/protobuf mapping, shared by the two transport adapters."""

from __future__ import annotations

from datetime import datetime
from typing import Literal, cast

from naas_abi_core.services.document.DocumentPort import (
    BatchOperation,
    CollectionNotFound,
    CollectionSpec,
    Delete,
    Document,
    DocumentAdapterError,
    DocumentNotFound,
    DocumentStorageError,
    Event,
    FieldSpec,
    IndexSpec,
    Operator,
    OrderBy,
    PartitionMismatch,
    Predicate,
    Put,
    UniqueViolation,
    VersionConflict,
)
from naas_abi_proto.document.v1 import document_pb2 as pb
from naas_abi_proto.document.values import (
    decode_data,
    decode_value,
    encode_data,
    encode_value,
)

# The first class an error is an instance of names its code: a
# ``DocumentTimeoutError`` is a ``DocumentStorageError`` too.
ERRORS = {
    "DEADLINE_EXCEEDED": TimeoutError,
    "DOCUMENT_NOT_FOUND": DocumentNotFound,
    "COLLECTION_NOT_FOUND": CollectionNotFound,
    "VERSION_CONFLICT": VersionConflict,
    "UNIQUE_VIOLATION": UniqueViolation,
    "PARTITION_MISMATCH": PartitionMismatch,
    "STORAGE_ERROR": DocumentStorageError,
    "ADAPTER_ERROR": DocumentAdapterError,
    "INVALID_ARGUMENT": ValueError,
    "PERMISSION_DENIED": PermissionError,
}


def encode_spec(spec: CollectionSpec) -> pb.CollectionSpec:
    return pb.CollectionSpec(
        name=spec.name,
        fields=[pb.FieldSpec(**f.model_dump()) for f in spec.fields],
        unique_together=[pb.UniqueGroup(fields=g) for g in spec.unique_together],
        partition_key=spec.partition_key,
        indexes=[pb.IndexSpec(equal=i.equal, sort=i.sort) for i in spec.indexes],
    )


def decode_spec(spec: pb.CollectionSpec) -> CollectionSpec:
    return CollectionSpec(
        name=spec.name,
        fields=tuple(
            FieldSpec.model_validate(
                {
                    "name": f.name,
                    "type": f.type,
                    "indexed": f.indexed,
                    "unique": f.unique,
                }
            )
            for f in spec.fields
        ),
        unique_together=tuple(tuple(g.fields) for g in spec.unique_together),
        partition_key=spec.partition_key if spec.HasField("partition_key") else None,
        indexes=tuple(
            IndexSpec(equal=tuple(i.equal), sort=i.sort) for i in spec.indexes
        ),
    )


def encode_document(doc: Document) -> pb.Document:
    return pb.Document(
        id=doc.id,
        data=encode_data(doc.data),
        created_at=doc.created_at.isoformat(),
        updated_at=doc.updated_at.isoformat(),
        version=doc.version,
    )


def decode_document(doc: pb.Document) -> Document:
    return Document(
        doc.id,
        decode_data(doc.data),
        datetime.fromisoformat(doc.created_at),
        datetime.fromisoformat(doc.updated_at),
        doc.version,
    )


def encode_where(where) -> list[pb.Predicate]:
    return [
        pb.Predicate(field=f, operator=o, value=encode_value(v)) for f, o, v in where
    ]


def decode_where(where) -> tuple[Predicate, ...]:
    return tuple(
        (p.field, cast(Operator, p.operator), decode_value(p.value)) for p in where
    )


def encode_order(order_by: OrderBy) -> pb.OrderBy | None:
    return pb.OrderBy(field=order_by[0], direction=order_by[1]) if order_by else None


def decode_order(request) -> OrderBy:
    return (
        cast(OrderBy, (request.order_by.field, request.order_by.direction))
        if request.HasField("order_by")
        else None
    )


def encode_operation(operation: BatchOperation) -> pb.BatchOperation:
    if isinstance(operation, Put):
        return pb.BatchOperation(
            put=pb.BatchPut(
                collection=operation.collection,
                id=operation.id,
                data=encode_data(operation.data),
                if_version=operation.if_version,
            )
        )
    return pb.BatchOperation(
        delete=pb.BatchDelete(
            collection=operation.collection,
            id=operation.id,
            if_version=operation.if_version,
        )
    )


def decode_operation(operation: pb.BatchOperation) -> BatchOperation:
    kind = operation.WhichOneof("operation")
    if kind == "put":
        put = operation.put
        return Put(
            put.collection,
            put.id,
            decode_data(put.data),
            put.if_version if put.HasField("if_version") else None,
        )
    if kind == "delete":
        delete = operation.delete
        return Delete(
            delete.collection,
            delete.id,
            delete.if_version if delete.HasField("if_version") else None,
        )
    raise ValueError("A batch operation must be a put or a delete")


def encode_event(event: Event) -> pb.BatchEvent:
    return pb.BatchEvent(
        type=event.type, payload=encode_data(event.payload), delivery=event.delivery
    )


def decode_event(event: pb.BatchEvent) -> Event:
    return Event(
        event.type,
        decode_data(event.payload),
        cast(Literal["publish", "enqueue"], event.delivery),
    )
