"""The work service's documents, on ABI's document service.

Only the secondary adapters of the work service use this module: domain code never imports it.

- **One namespace,** `naas_abi_core.services.work`, stored as the service (`WorkStore.on`).
- **Async.** The document service is sync: each call runs in a thread (`asyncio.to_thread`), which keeps the caller's
  `CallContext`.
- **The partition.** Each document holds its partition, set at create and never changed: its project, else its
  workspace, else its organisation, else the platform. `Partition.fields` gives the fields that a document holds: the
  named field (`project`, `workspace`, `organisation`) that finds filter on, and `_partition`, one value for every
  kind. A move to another partition is a create, then a delete, through `WorkStore.write`.
- **Schemas.** Each document holds `_schema`, the shape number of its collection. A read upcasts an older shape at
  this boundary (`Collection.upcasts`), so a new field needs no migration. A shape newer than the code is refused.
- **CAS.** Each write can take `if_version` (0: create-only). It replaces in-process locks.
- **The multi-document write** (`WorkStore.write`): every write of more than one document goes through it.
- **Counters** (`WorkStore.next_number`): one document per partition and name, moved on by CAS.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from naas_abi_core.services.document.DocumentPort import (
    CollectionSpec,
    DocumentNotFound,
    FieldSpec,
    OrderBy,
    Predicate,
    Value,
    VersionConflict,
)
from naas_abi_core.services.document.DocumentService import DocumentService

NAMESPACE = "naas_abi_core.services.work"
SCHEMA = "_schema"
PARTITION = "_partition"
STORE_FIELDS = (SCHEMA, PARTITION)
COUNTERS = "counters"
MAX_ATTEMPTS = 20  # CAS attempts of a counter before it gives up

PartitionKind = Literal["project", "workspace", "organisation", "platform"]
_KEY_TYPES: dict[str, Literal["int", "string"]] = {
    "project": "int",
    "workspace": "string",
    "organisation": "string",
}


class DocumentShapeError(RuntimeError):
    """A stored document has a shape this code can't read: a newer `_schema`, or a schema with no upcast."""


class CounterBusy(RuntimeError):
    """A counter lost its CAS too many times in a row."""


@dataclass(frozen=True)
class Partition:
    """Where a document lives. Its value is never changed once the document exists."""

    kind: PartitionKind
    key: int | str | None = None

    @classmethod
    def project(cls, project_id: int) -> Partition:
        return cls("project", project_id)

    @classmethod
    def workspace(cls, workspace_id: str) -> Partition:
        return cls("workspace", workspace_id)

    @classmethod
    def organisation(cls, organisation_id: str) -> Partition:
        return cls("organisation", organisation_id)

    @classmethod
    def platform(cls) -> Partition:
        return cls("platform")

    def __post_init__(self) -> None:
        if self.kind == "platform":
            if self.key is not None:
                raise ValueError("The platform partition has no key.")
        elif self.kind == "project":
            if isinstance(self.key, bool) or not isinstance(self.key, int):
                raise ValueError(
                    "A project partition's key is the project's number id."
                )
        elif (
            not isinstance(self.key, str)
            or not self.key
            or "/" in self.key
            or "\\" in self.key
        ):
            raise ValueError(
                f"A {self.kind} partition's key is a nonempty id without '/' or '\\'."
            )

    @property
    def value(self) -> str:
        """One string for every kind, `project:42` or `platform`: the future partition key of the document port."""
        return self.kind if self.key is None else f"{self.kind}:{self.key}"

    def fields(self) -> dict[str, Value]:
        named: dict[str, Value] = {} if self.key is None else {self.kind: self.key}
        return {**named, PARTITION: self.value}


@dataclass(frozen=True)
class Collection:
    """A collection of the work service: its document fields, the kind of partition its documents live in (None: any,
    as counters), its current shape number and the upcasts from older shapes (`upcasts[n]` turns shape n into n + 1)."""

    name: str
    partition: PartitionKind | None
    fields: tuple[FieldSpec, ...] = ()
    unique_together: tuple[tuple[str, ...], ...] = ()
    schema: int = 1
    upcasts: Mapping[int, Callable[[dict[str, Any]], dict[str, Any]]] = field(
        default_factory=dict
    )

    def __post_init__(self) -> None:
        if self.schema < 1:
            raise ValueError("A collection's schema starts at 1.")
        if missing := [n for n in range(1, self.schema) if n not in self.upcasts]:
            raise ValueError(f"{self.name} has no upcast from schema {missing[0]}.")

    @property
    def spec(self) -> CollectionSpec:
        declared = {spec.name for spec in self.fields}
        own = [
            FieldSpec(name=PARTITION, type="string", indexed=True),
            FieldSpec(name=SCHEMA, type="int"),
        ]
        if self.partition in _KEY_TYPES:
            own.append(
                FieldSpec(
                    name=self.partition, type=_KEY_TYPES[self.partition], indexed=True
                )
            )
        return CollectionSpec(
            name=self.name,
            fields=(*self.fields, *(spec for spec in own if spec.name not in declared)),
            unique_together=self.unique_together,
        )

    def stored(
        self, partition: Partition, data: Mapping[str, Value]
    ) -> dict[str, Value]:
        """The data as it is written: with its shape number and partition fields."""
        if self.partition is not None and partition.kind != self.partition:
            raise ValueError(
                f"{self.name} documents live in a {self.partition} partition, not {partition.value}."
            )
        if taken := [key for key in STORE_FIELDS if key in data]:
            raise ValueError(
                f"{self.name} data names {taken[0]}, which the store sets."
            )
        if (
            partition.key is not None
            and partition.kind in data
            and data[partition.kind] != partition.key
        ):
            raise ValueError(
                f"{self.name} data names another {partition.kind} than its partition, {partition.value}."
            )
        return {**data, **partition.fields(), SCHEMA: self.schema}

    def upcast(self, document_id: str, data: Mapping[str, Value]) -> dict[str, Any]:
        """The data in the current shape, without the store's own fields."""
        shape = data.get(SCHEMA, 1)
        if not isinstance(shape, int) or isinstance(shape, bool) or shape < 1:
            raise DocumentShapeError(
                f"{self.name}/{document_id} has no readable {SCHEMA}."
            )
        if shape > self.schema:
            raise DocumentShapeError(
                f"{self.name}/{document_id} has shape {shape}, newer than this code's {self.schema}: update the service."
            )
        current = {key: value for key, value in data.items() if key not in STORE_FIELDS}
        for step in range(shape, self.schema):
            current = self.upcasts[step](current)
        return current


@dataclass(frozen=True)
class Stored:
    """A document as a read gives it: in the current shape, without `_schema` and `_partition`."""

    id: str
    data: dict[str, Any]
    version: int
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class Put:
    """Write `data` as the whole document. `if_version`: None writes whatever is there, 0 creates only, n replaces
    version n only."""

    collection: Collection
    id: str
    partition: Partition
    data: Mapping[str, Value]
    if_version: int | None = None


@dataclass(frozen=True)
class Delete:
    """Delete the document; with `if_version`, only that version of it. With `must_exist`, a document that is gone is
    refused (`VersionConflict`) in `WorkStore.write`, not counted as done: the last write of a move, whose old document
    another process may have deleted."""

    collection: Collection
    id: str
    if_version: int | None = None
    must_exist: bool = False


Write = Put | Delete


COUNTER = Collection(COUNTERS, None, (FieldSpec(name="value", type="int"),))


class WorkStore:
    """The work service's documents, for its secondary adapters. `documents` is bound to the work namespace."""

    def __init__(self, documents: DocumentService) -> None:
        self._documents = documents
        self._ensured: set[str] = set()
        self._ensuring = threading.Lock()

    @classmethod
    def on(cls, root: DocumentService) -> WorkStore:
        """The store on the engine's document root: the work namespace, used as the service itself."""
        from naas_abi_core.services.iam.enforcement import own_storage

        return cls(own_storage(root.for_namespace(NAMESPACE)))

    @property
    def documents(self) -> DocumentService:
        return self._documents

    # One document

    async def ensure(self, *collections: Collection) -> None:
        """Declares each collection once per store: its fields, indexes and unique keys."""
        await asyncio.to_thread(self._ensure, collections)

    async def get(self, collection: Collection, document_id: str) -> Stored | None:
        return await asyncio.to_thread(self._get, collection, document_id)

    async def put(
        self,
        collection: Collection,
        document_id: str,
        partition: Partition,
        data: Mapping[str, Value],
        *,
        if_version: int | None = None,
    ) -> int:
        """The new version. Raises `VersionConflict` when `if_version` does not match, `UniqueViolation` when a unique
        field is taken."""
        return await asyncio.to_thread(
            self._put, Put(collection, document_id, partition, data, if_version)
        )

    async def delete(
        self, collection: Collection, document_id: str, *, if_version: int | None = None
    ) -> None:
        """Without a version, deleting a document that is gone does nothing."""
        await asyncio.to_thread(
            self._delete, Delete(collection, document_id, if_version)
        )

    # Many documents

    async def find(
        self,
        collection: Collection,
        where: Sequence[Predicate] = (),
        *,
        order_by: OrderBy = None,
        limit: int = 100,
        cursor: str | None = None,
    ) -> tuple[list[Stored], str | None]:
        """One page and the cursor of the next one (None: the last page)."""
        return await asyncio.to_thread(
            self._find, collection, tuple(where), order_by, limit, cursor
        )

    async def all(
        self,
        collection: Collection,
        where: Sequence[Predicate] = (),
        *,
        order_by: OrderBy = None,
    ) -> list[Stored]:
        """Every matching document, read page by page."""
        return await asyncio.to_thread(self._all, collection, tuple(where), order_by)

    async def count(
        self, collection: Collection, where: Sequence[Predicate] = ()
    ) -> int:
        return await asyncio.to_thread(self._count, collection, tuple(where))

    async def write(self, writes: Sequence[Write]) -> list[int | None]:
        """The multi-document write: every write of more than one document in the work service goes through here.

        The document port commits each document alone. So this writes one document at a time, in the order given, and
        stops at the first refusal: the documents before it stay written. The caller orders the writes so that each
        prefix is a state that readers accept (a task's body before its card, an event before the task moves), and so
        that a repeat of the same writes after a stop completes them. Each write is safe to repeat:

        - a put without a version replaces what is there;
        - a put with a version (0 included) whose check fails counts as done when the document holds exactly this
          data already: an earlier attempt wrote it;
        - a delete of a document that is gone counts as done, except with `must_exist`: then it is refused.

        When the document port has an atomic batch per partition, this function writes the batch, all of it or none,
        and its callers do not change.

        Returns the new version of each put, and None for each delete, in order.
        """
        return await asyncio.to_thread(self._write, tuple(writes))

    # Counters

    async def number(self, partition: Partition, name: str) -> int:
        """The counter's current value; 0 before its first number."""
        stored = await self.get(COUNTER, _counter_id(partition, name))
        return int(stored.data["value"]) if stored else 0

    async def next_number(self, partition: Partition, name: str) -> int:
        """The counter's next value, from 1: each call gets its own, across processes."""
        return await asyncio.to_thread(
            self._move_counter, partition, name, lambda value: value + 1
        )

    async def raise_number(self, partition: Partition, name: str, at_least: int) -> int:
        """Moves the counter to `at_least` when it is lower (never down): the value it has then."""
        return await asyncio.to_thread(
            self._move_counter, partition, name, lambda value: max(value, at_least)
        )

    # In the thread

    def _ensure(self, collections: Sequence[Collection]) -> None:
        with self._ensuring:
            for collection in collections:
                if collection.name not in self._ensured:
                    self._documents.ensure_collection(collection.spec)
                    self._ensured.add(collection.name)

    def _get(self, collection: Collection, document_id: str) -> Stored | None:
        self._ensure((collection,))
        try:
            document = self._documents.get(collection.name, document_id)
        except DocumentNotFound:
            return None
        return _stored(collection, document)

    def _put(self, put: Put) -> int:
        self._ensure((put.collection,))
        data = put.collection.stored(put.partition, put.data)
        return self._documents.put(
            put.collection.name, put.id, data, if_version=put.if_version
        ).version

    def _delete(self, delete: Delete) -> None:
        self._ensure((delete.collection,))
        self._documents.delete(
            delete.collection.name, delete.id, if_version=delete.if_version
        )

    def _find(
        self,
        collection: Collection,
        where: tuple[Predicate, ...],
        order_by: OrderBy,
        limit: int,
        cursor: str | None,
    ) -> tuple[list[Stored], str | None]:
        self._ensure((collection,))
        page = self._documents.find(
            collection.name, where=where, order_by=order_by, limit=limit, cursor=cursor
        )
        return [_stored(collection, document) for document in page.items], page.cursor

    def _all(
        self, collection: Collection, where: tuple[Predicate, ...], order_by: OrderBy
    ) -> list[Stored]:
        self._ensure((collection,))
        documents = self._documents.iterate(
            collection.name, where=where, order_by=order_by
        )
        return [_stored(collection, document) for document in documents]

    def _count(self, collection: Collection, where: tuple[Predicate, ...]) -> int:
        self._ensure((collection,))
        return self._documents.count(collection.name, where)

    def _write(self, writes: tuple[Write, ...]) -> list[int | None]:
        self._ensure(tuple(write.collection for write in writes))
        versions: list[int | None] = []
        for write in writes:
            if isinstance(write, Delete):
                self._delete_once(write)
                versions.append(None)
            else:
                versions.append(self._put_once(write))
        return versions

    def _put_once(self, put: Put) -> int:
        data = put.collection.stored(put.partition, put.data)
        try:
            return self._documents.put(
                put.collection.name, put.id, data, if_version=put.if_version
            ).version
        except VersionConflict:
            try:
                there = self._documents.get(put.collection.name, put.id)
            except DocumentNotFound:
                raise VersionConflict(
                    f"{put.collection.name}/{put.id} is gone"
                ) from None
            if there.data == data:
                return there.version
            raise

    def _delete_once(self, delete: Delete) -> None:
        if (
            delete.must_exist
            and delete.if_version is None
            and not self._documents.exists(delete.collection.name, delete.id)
        ):
            raise VersionConflict(f"{delete.collection.name}/{delete.id} is gone")
        try:
            self._documents.delete(
                delete.collection.name, delete.id, if_version=delete.if_version
            )
        except VersionConflict:
            if delete.must_exist or self._documents.exists(
                delete.collection.name, delete.id
            ):
                raise

    def _move_counter(
        self, partition: Partition, name: str, move: Callable[[int], int]
    ) -> int:
        self._ensure((COUNTER,))
        document_id = _counter_id(partition, name)
        for _ in range(MAX_ATTEMPTS):
            try:
                there = self._documents.get(COUNTERS, document_id)
            except DocumentNotFound:
                value, version = 0, 0
            else:
                value, version = (
                    int(_stored(COUNTER, there).data["value"]),
                    there.version,
                )
            moved = move(value)
            if moved == value and version:
                return value
            try:
                self._documents.put(
                    COUNTERS,
                    document_id,
                    COUNTER.stored(partition, {"value": moved}),
                    if_version=version,
                )
            except VersionConflict:
                continue
            return moved
        raise CounterBusy(
            f"The counter {document_id} changed {MAX_ATTEMPTS} times while it was moved: try again."
        )


def _counter_id(partition: Partition, name: str) -> str:
    return f"{partition.value}:{name}"


def _stored(collection: Collection, document: Any) -> Stored:
    return Stored(
        document.id,
        collection.upcast(document.id, document.data),
        document.version,
        document.created_at,
        document.updated_at,
    )
