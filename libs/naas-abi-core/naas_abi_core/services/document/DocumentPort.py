"""Portable document storage: top-level AND predicates, per-document atomicity,
and atomic batches inside one partition."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from datetime import datetime
from typing import Literal, Protocol, TypeAlias, runtime_checkable

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

Value: TypeAlias = (
    str
    | int
    | float
    | bool
    | None
    | datetime
    | bytes
    | list["Value"]
    | dict[str, "Value"]
)
Operator = Literal[
    "eq", "ne", "lt", "lte", "gt", "gte", "in", "nin", "contains", "exists"
]
Predicate: TypeAlias = tuple[str, Operator, Value]
OrderBy: TypeAlias = tuple[str, Literal["asc", "desc"]] | None
MAX_PAGE_SIZE = 1000
MAX_IN_VALUES = 500
# A partition value: a nonempty string of at most this many UTF-8 bytes.
MAX_PARTITION_BYTES = 1024
# A batch: one partition, at most this many entries (operations and events
# together) and this many bytes of UTF-8 JSON (ids, documents, event types
# and payloads). The limits are those of the strictest supported backend
# (a transactional batch in one partition key), so a batch that passes here
# passes there too.
MAX_BATCH_ENTRIES = 100
MAX_BATCH_BYTES = 2 * 1024 * 1024
MAX_EVENT_TYPE_LENGTH = 200
MAX_EVENT_PAYLOAD_BYTES = 64 * 1024
# A compound index: at most this many equality fields, then one sort field.
# With the document id as the last key, that is 8 paths: the limit of the
# strictest supported backend (a composite index of 8 paths).
MAX_INDEX_EQUAL_FIELDS = 6
# The declared types a compound index field can have: one scalar type, so a
# sort means the same on every backend. Bytes sort by their stored form on
# some backends, not by byte value; json has no single type.
INDEX_FIELD_TYPES = ("string", "int", "float", "bool", "datetime")


class DocumentError(Exception):
    """A domain failure. ``index`` is the position of the failed operation
    when it comes from a batch, else None."""

    index: int | None = None

    def __init__(self, *args: object, index: int | None = None):
        super().__init__(*args)
        self.index = index


class DocumentNotFound(DocumentError):
    pass


class CollectionNotFound(DocumentError):
    pass


class VersionConflict(DocumentError):
    pass


class UniqueViolation(DocumentError):
    pass


class PartitionMismatch(DocumentError):
    """A write would move a document to another partition, or a batch names a
    document of another partition. A document never changes partition: a
    move is a create in the new partition and a delete in the old one."""


class DocumentStorageError(RuntimeError):
    """Backend I/O, availability, locking, or transaction failure.

    The outcome of a failed write can be unknown; do not replay blindly.
    """


class DocumentAdapterError(RuntimeError):
    """The adapter sent the backend a malformed query: a code defect, not a
    transient condition. Unlike DocumentStorageError, retrying will fail
    identically; this is not meant to be caught for recovery.
    """


def validate_name(value: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise ValueError("Names must be nonempty strings without NUL characters")
    value.encode("utf-8")
    return value


def validate_partition(value: object) -> str:
    """A partition value: a nonempty string of at most 1,024 UTF-8 bytes."""
    if (
        not isinstance(value, str)
        or not value
        or "\x00" in value
        or len(value.encode("utf-8")) > MAX_PARTITION_BYTES
    ):
        raise ValueError(
            f"A partition value must be a nonempty string of at most {MAX_PARTITION_BYTES} UTF-8 bytes"
        )
    return value


class FieldSpec(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    type: Literal["string", "int", "float", "bool", "datetime", "bytes", "json"]
    indexed: bool = False
    unique: bool = False

    @field_validator("name")
    @classmethod
    def valid_name(cls, value: str) -> str:
        return validate_name(value)


class IndexSpec(BaseModel):
    """A compound index: one or more equality fields, then one sort field.

    It serves a ``find`` with an ``eq`` on each ``equal`` field, ordered by
    ``sort`` (for example one board column: ``equal=("project", "stage")``,
    ``sort="rank"``), and a ``count`` with those ``eq``. It is not unique, and
    the order of the fields is part of the index."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    equal: tuple[str, ...]
    sort: str

    @model_validator(mode="after")
    def valid_fields(self) -> IndexSpec:
        if not 1 <= len(self.equal) <= MAX_INDEX_EQUAL_FIELDS or len(
            set(self.equal)
        ) != len(self.equal):
            raise ValueError(
                f"An index needs 1 to {MAX_INDEX_EQUAL_FIELDS} distinct equality fields"
            )
        for name in self.equal:
            validate_name(name)
        validate_name(self.sort)
        if self.sort in self.equal:
            raise ValueError(
                f"The sort field {self.sort!r} of an index cannot be one of its equality fields"
            )
        return self

    @property
    def fields(self) -> tuple[str, ...]:
        """The index keys in order: the equality fields, then the sort field."""
        return (*self.equal, self.sort)


class CollectionSpec(BaseModel):
    """Optional type declarations and additive index/uniqueness constraints."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    fields: tuple[FieldSpec, ...] = ()
    unique_together: tuple[tuple[str, ...], ...] = ()
    # The data field that holds each document's partition value. Set only
    # when ensure_collection creates the collection; it never changes.
    partition_key: str | None = None
    # Compound indexes (see IndexSpec). Declarations add up: an index is
    # never removed, and the same index declared again does nothing.
    indexes: tuple[IndexSpec, ...] = ()

    @field_validator("name")
    @classmethod
    def valid_name(cls, value: str) -> str:
        return validate_name(value)

    @field_validator("partition_key")
    @classmethod
    def valid_partition_key(cls, value: str | None) -> str | None:
        return None if value is None else validate_name(value)

    @model_validator(mode="after")
    def valid_fields(self) -> CollectionSpec:
        names = [field.name for field in self.fields]
        if len(names) != len(set(names)):
            raise ValueError("Duplicate field declarations")
        for declared in self.fields:
            if declared.name == self.partition_key and declared.type != "string":
                raise ValueError(
                    f"The partition key {declared.name!r} must have type string"
                )
        for group in self.unique_together:
            if not group or len(group) != len(set(group)):
                raise ValueError(
                    "unique_together must contain nonempty groups of distinct fields"
                )
            for name in group:
                validate_name(name)
        for index in self.indexes:
            if index.sort == self.partition_key:
                raise ValueError(
                    f"The partition key {index.sort!r} cannot be the sort field of an index"
                )
        return self


def validate_indexes(spec: CollectionSpec) -> None:
    """The rules a collection's compound indexes follow once its declarations
    are merged: each field of an index is declared with a type of
    ``INDEX_FIELD_TYPES``, and the partition key is never a sort field."""
    types = {field.name: field.type for field in spec.fields}
    for index in spec.indexes:
        for name in index.fields:
            if types.get(name) not in INDEX_FIELD_TYPES:
                raise ValueError(
                    f"Index field {name!r} of {spec.name!r} needs a declared type: one of {', '.join(INDEX_FIELD_TYPES)}"
                )
        if index.sort == spec.partition_key:
            raise ValueError(
                f"The partition key {index.sort!r} cannot be the sort field of an index"
            )


def spec_json(spec: CollectionSpec) -> str:
    """The catalog form of a spec. A collection without a partition key, or
    without compound indexes, keeps the form it had before they existed."""
    return spec.model_dump_json(
        exclude_none=True, exclude=None if spec.indexes else {"indexes"}
    )


@dataclass(frozen=True)
class Document:
    id: str
    data: dict[str, Value]
    created_at: datetime
    updated_at: datetime
    version: int


@dataclass(frozen=True)
class Page:
    """One page of ``find``. Only ``cursor is None`` means the end: a page cut
    by ``max_bytes`` can be short and still have a next page."""

    items: list[Document]
    cursor: str | None


def validate_value(value: Value) -> None:
    if value is None or type(value) in (bool, bytes):
        return
    if type(value) is str:
        if "\x00" in value:
            raise ValueError("Document strings cannot contain NUL characters")
        value.encode("utf-8")
    elif type(value) is int:
        if not -(2**63) <= value < 2**63:
            raise ValueError("Document integers must fit in signed 64 bits")
    elif type(value) is float:
        if not math.isfinite(value):
            raise ValueError("Document floats must be finite")
    elif isinstance(value, datetime):
        if value.utcoffset() is None:
            raise ValueError("Document datetimes must be timezone-aware")
    elif isinstance(value, list):
        for item in value:
            validate_value(item)
    elif isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError("Document keys must be strings")  # noqa: TRY004 - uniform payload validation error
            validate_value(key)
            validate_value(item)
    else:
        raise ValueError(f"Unsupported document value type: {type(value).__name__}")


def validate_data(data: dict[str, Value], spec: CollectionSpec | None = None) -> None:
    if not isinstance(data, dict):
        raise ValueError("Document data must be a dictionary")  # noqa: TRY004 - uniform payload validation error
    validate_value(data)
    if spec is None:
        return
    types: dict[str, tuple[type, ...]] = {
        "string": (str,),
        "int": (int,),
        "float": (float, int),
        "bool": (bool,),
        "datetime": (datetime,),
        "bytes": (bytes,),
    }
    for field in spec.fields:
        value = data.get(field.name)
        if (
            value is not None
            and field.type != "json"
            and type(value) not in types[field.type]
        ):
            raise ValueError(f"Field {field.name!r} must have type {field.type}")


def partition_of(data: dict[str, Value], spec: CollectionSpec) -> str:
    """The partition of ``data`` in a collection of ``spec``: '' when the
    collection has no partition key. ``ValueError`` when the value is missing
    or invalid."""
    if spec.partition_key is None:
        return ""
    value = data.get(spec.partition_key)
    try:
        return validate_partition(value)
    except ValueError as exc:
        raise ValueError(
            f"Field {spec.partition_key!r} holds the partition of {spec.name!r}: {exc}"
        ) from None


def validate_version(version: int | None) -> None:
    if version is not None and (type(version) is not int or version < 0):
        raise ValueError("if_version must be a nonnegative integer or None")


def validate_max_bytes(max_bytes: int | None) -> None:
    if max_bytes is not None and (type(max_bytes) is not int or max_bytes < 1):
        raise ValueError("max_bytes must be a positive integer or None")


def validate_query(
    where: Iterable[Predicate], order_by: OrderBy = None, limit: int = 100
) -> tuple[Predicate, ...]:
    """Return a validated snapshot, safe to reuse after consuming an iterator."""
    if type(limit) is not int or not 1 <= limit <= MAX_PAGE_SIZE:
        raise ValueError(f"Page size must be an integer between 1 and {MAX_PAGE_SIZE}")
    predicates = tuple(where)
    if order_by is not None:
        if len(order_by) != 2 or order_by[1] not in ("asc", "desc"):
            raise ValueError("order_by must be (field, 'asc'|'desc')")
        validate_name(order_by[0])
    for predicate in predicates:
        if len(predicate) != 3:
            raise ValueError("Predicates must contain (field, operator, value)")
        field, operator, value = predicate
        validate_name(field)
        if operator not in (
            "eq",
            "ne",
            "lt",
            "lte",
            "gt",
            "gte",
            "in",
            "nin",
            "contains",
            "exists",
        ):
            raise ValueError(f"Unsupported predicate operator: {operator}")
        validate_value(value)
        if operator == "exists" and type(value) is not bool:
            raise ValueError("exists requires a boolean")
        if operator in ("in", "nin"):
            if not isinstance(value, list):
                raise ValueError("in/nin require a list")
            if len(value) > MAX_IN_VALUES:
                raise ValueError(f"in/nin lists cannot exceed {MAX_IN_VALUES} values")
        if operator in ("lt", "lte", "gt", "gte") and (
            value is None or isinstance(value, (list, dict))
        ):
            raise ValueError("Range predicates require a non-null scalar")
    return predicates


@runtime_checkable
class IDocumentAdapter(Protocol):
    def close(self) -> None:
        """Release adapter resources; subsequent use is invalid."""
        ...

    def ensure_collection(self, namespace: str, spec: CollectionSpec) -> None: ...
    def drop_collection(self, namespace: str, collection: str) -> None: ...
    def collections(self, namespace: str) -> list[str]: ...
    def collection_spec(self, namespace: str, collection: str) -> CollectionSpec:
        """The collection's declared fields and unique groups, as merged by
        every ``ensure_collection``. Raises ``CollectionNotFound``."""
        ...

    def namespaces(self) -> list[str]:
        """Namespaces holding at least one collection, sorted (platform administration)."""
        ...

    def put(
        self,
        namespace: str,
        collection: str,
        id: str,
        data: dict[str, Value],
        if_version: int | None,
    ) -> Document: ...
    def get(self, namespace: str, collection: str, id: str) -> Document: ...
    def delete(
        self, namespace: str, collection: str, id: str, if_version: int | None
    ) -> None: ...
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
        """At most ``limit`` items. With ``max_bytes``, the page stops before
        the item that would take its estimated size (stored document plus a
        small overhead) past it, always holding at least one item; a cut page
        carries a cursor."""
        ...

    def count(
        self, namespace: str, collection: str, where: Sequence[Predicate]
    ) -> int: ...

    def batch(
        self,
        namespace: str,
        partition: str,
        operations: Sequence[BatchOperation],
        events: Sequence[Event],
    ) -> list[Document | None]:
        """Apply ``operations`` and append ``events`` to the outbox, all or
        none, in one partition (see ``validate_batch``). The result is in the
        order of the operations: a ``Document`` for a put, None for a delete.
        A failure has the single call's type and names the operation
        (``index``)."""
        ...


# The methods every adapter implements (the boot check names the missing ones).
ADAPTER_METHODS: tuple[str, ...] = tuple(
    sorted(
        name
        for name, member in vars(IDocumentAdapter).items()
        if callable(member) and not name.startswith("_")
    )
)


def missing_adapter_methods(adapter: object) -> list[str]:
    """The ``IDocumentAdapter`` methods ``adapter`` lacks (for example
    ``batch``, for an adapter written before batches)."""
    return [
        name for name in ADAPTER_METHODS if not callable(getattr(adapter, name, None))
    ]


@dataclass(frozen=True)
class Put:
    """A batch put: the meaning of ``put`` (``if_version`` None, 0 or a version)."""

    collection: str
    id: str
    data: dict[str, Value]
    if_version: int | None = None


@dataclass(frozen=True)
class Delete:
    """A batch delete: the meaning of ``delete``. Without a version, a missing
    document is no error."""

    collection: str
    id: str
    if_version: int | None = None


BatchOperation: TypeAlias = Put | Delete
Delivery = Literal["publish", "enqueue"]


@dataclass(frozen=True)
class Event:
    """A change event written to the outbox in the batch's transaction.

    ``payload`` reaches every subscriber of the namespace's outbox topic, and
    the bus checks no permission: hold ids, versions and small facts there,
    never document content or secret values. ``delivery`` is ``publish``
    (fan-out to live subscribers) or ``enqueue`` (durable, one consumer).
    """

    type: str
    payload: dict[str, Value] = dataclass_field(default_factory=dict)
    delivery: Delivery = "publish"


def _json_size(value: Value) -> int:
    from naas_abi_core.services.document.adapters.secondary.document_codec import (
        encode,
    )

    return len(
        json.dumps(
            encode(value), ensure_ascii=False, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
    )


def validate_event(event: Event) -> Event:
    if not isinstance(event, Event):
        raise ValueError("Batch events must be Event values")  # noqa: TRY004 - uniform payload validation error
    if (
        not isinstance(event.type, str)
        or not event.type
        or len(event.type) > MAX_EVENT_TYPE_LENGTH
        or "\x00" in event.type
    ):
        raise ValueError(
            f"An event type must be a nonempty string of at most {MAX_EVENT_TYPE_LENGTH} characters"
        )
    validate_data(event.payload)
    if _json_size(event.payload) > MAX_EVENT_PAYLOAD_BYTES:
        raise ValueError(
            f"An event payload cannot exceed {MAX_EVENT_PAYLOAD_BYTES} bytes of JSON"
        )
    if event.delivery not in ("publish", "enqueue"):
        raise ValueError("An event delivery must be 'publish' or 'enqueue'")
    return event


def validate_batch(
    partition: str,
    operations: Iterable[BatchOperation],
    events: Iterable[Event] = (),
) -> tuple[tuple[BatchOperation, ...], tuple[Event, ...]]:
    """The checks a batch passes before any I/O; a validated snapshot.

    At least one document operation; at most ``MAX_BATCH_ENTRIES`` entries
    (operations and events) and ``MAX_BATCH_BYTES`` of JSON; each document
    (collection, id) at most once. The partition key of each collection, and
    the partition of each document, are checked in the transaction.
    """
    validate_partition(partition)
    operations = tuple(operations)
    events = tuple(events)
    if not operations:
        raise ValueError("A batch needs at least one document operation")
    if len(operations) + len(events) > MAX_BATCH_ENTRIES:
        raise ValueError(
            f"A batch holds at most {MAX_BATCH_ENTRIES} entries (operations and events)"
        )
    seen: set[tuple[str, str]] = set()
    size = 0
    for index, operation in enumerate(operations):
        if not isinstance(operation, (Put, Delete)):
            raise ValueError(f"Batch operation {index} must be a Put or a Delete")  # noqa: TRY004 - uniform payload validation error
        validate_name(operation.collection)
        validate_name(operation.id)
        validate_version(operation.if_version)
        key = (operation.collection, operation.id)
        if key in seen:
            raise ValueError(
                f"Batch operation {index}: document {operation.collection}/{operation.id} appears more than once"
            )
        seen.add(key)
        size += len(operation.collection.encode()) + len(operation.id.encode())
        if isinstance(operation, Put):
            validate_data(operation.data)
            size += _json_size(operation.data)
    for event in events:
        validate_event(event)
        size += len(event.type.encode()) + _json_size(event.payload)
    if size > MAX_BATCH_BYTES:
        raise ValueError(f"A batch cannot exceed {MAX_BATCH_BYTES} bytes of JSON")
    return operations, events


# --- Outbox --------------------------------------------------------------------

# One topic prefix per delivery: on NATS a work queue (JetStream) and fan-out
# (Core NATS) on the same subjects would each also receive the other's.
OUTBOX_TOPIC_PREFIX = "abi.document.outbox"
OUTBOX_QUEUE_TOPIC_PREFIX = "abi.document.outbox_queue"
_ROUTE_SAFE = re.compile(r"[A-Za-z0-9_-]")
_MAX_ROUTE_TOKEN = 100


def _route_token(value: str) -> str:
    """One topic/routing-key segment that every bus adapter accepts: no '.',
    no wildcard, no whitespace, at most 100 ASCII characters. Other bytes
    become ``~XX``; a longer result becomes ``~~`` and its SHA-256. The
    mapping is one-to-one (``~`` itself is escaped)."""
    token = "".join(
        char
        if _ROUTE_SAFE.fullmatch(char)
        else "".join(f"~{byte:02X}" for byte in char.encode("utf-8"))
        for char in value
    )
    if len(token) > _MAX_ROUTE_TOKEN:
        return "~~" + hashlib.sha256(value.encode("utf-8")).hexdigest()
    return token


def outbox_topic(namespace: str, delivery: Delivery = "publish") -> str:
    """The bus topic of a namespace's change events of one delivery:
    ``subscribe`` to the ``publish`` topic, ``dequeue`` from the ``enqueue``
    one. Use routing key ``#`` for every partition, or
    ``outbox_route(ns, p)[1]`` for one."""
    prefix = OUTBOX_QUEUE_TOPIC_PREFIX if delivery == "enqueue" else OUTBOX_TOPIC_PREFIX
    return f"{prefix}.{_route_token(validate_name(namespace))}"


def outbox_route(
    namespace: str, partition: str, delivery: Delivery = "publish"
) -> tuple[str, str]:
    """``(topic, routing_key)`` of a partition's change events."""
    return outbox_topic(namespace, delivery), _route_token(
        validate_partition(partition)
    )


@dataclass(frozen=True)
class OutboxEvent:
    """An event in the outbox, and the envelope the relay sends on the bus.
    ``seq`` increases strictly, in commit order, per (namespace, partition)."""

    namespace: str
    partition: str
    seq: int
    type: str
    payload: dict[str, Value]
    delivery: Delivery
    created_at: datetime

    def envelope(self) -> bytes:
        """The bus payload: the document codec's tagged JSON."""
        from naas_abi_core.services.document.adapters.secondary.document_codec import (
            dumps,
            encode,
        )

        return dumps(
            encode(
                {
                    "namespace": self.namespace,
                    "partition": self.partition,
                    "seq": self.seq,
                    "type": self.type,
                    "payload": self.payload,
                    "delivery": self.delivery,
                    "created_at": self.created_at,
                }
            )
        ).encode("ascii")

    @classmethod
    def from_envelope(cls, payload: bytes) -> OutboxEvent:
        """Read a bus payload the relay sent (subscribers use it)."""
        from naas_abi_core.services.document.adapters.secondary.document_codec import (
            decode,
        )

        data = decode(json.loads(payload))
        assert isinstance(data, dict)
        return cls(
            namespace=data["namespace"],  # type: ignore[arg-type]
            partition=data["partition"],  # type: ignore[arg-type]
            seq=data["seq"],  # type: ignore[arg-type]
            type=data["type"],  # type: ignore[arg-type]
            payload=data["payload"],  # type: ignore[arg-type]
            delivery=data["delivery"],  # type: ignore[arg-type]
            created_at=data["created_at"],  # type: ignore[arg-type]
        )


@runtime_checkable
class IDocumentOutbox(Protocol):
    """The storage side of the outbox, for the relay only: an adapter that
    owns the storage implements it (not a remote client). It is not part of
    the module-facing port, and the outbox is not a collection."""

    def outbox_partitions(
        self, limit: int, after: tuple[str, str] | None = None
    ) -> list[tuple[str, str]]:
        """At most ``limit`` (namespace, partition) pairs holding events, in
        order, after the pair ``after`` (a page by key)."""
        ...

    def outbox_events(
        self, namespace: str, partition: str, limit: int
    ) -> list[OutboxEvent]:
        """The partition's oldest ``limit`` events, in ``seq`` order."""
        ...

    def delete_outbox_events(
        self, namespace: str, partition: str, through_seq: int
    ) -> None:
        """Delete the partition's events up to ``through_seq`` (sent)."""
        ...

    def add_outbox_listener(self, callback: Callable[[], None]) -> None:
        """Call ``callback`` after each batch with events commits here."""
        ...

    def remove_outbox_listener(self, callback: Callable[[], None]) -> None:
        """Stop calling ``callback``; no error when it is not registered."""
        ...
