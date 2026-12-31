"""The work service's documents, on ABI's document service.

Only the secondary adapters of the work service use this module: domain code never imports it.

- **One namespace,** `naas_abi_core.services.work`, stored as the service (`WorkStore.on`).
- **Async.** The document service is sync: each call runs in a thread (`asyncio.to_thread`), which keeps the caller's
  `CallContext`.
- **The partition.** Each document holds its partition, set at create and never changed: its project, else its
  workspace, else its organisation, else the platform. `Partition.fields` gives the fields that a document holds: the
  named field (`project`, `workspace`, `organisation`) that finds filter on, and `_partition`, one value for every
  kind: the partition key of each collection (`CollectionSpec.partition_key`). A move to another partition is a
  create, then a delete, through `WorkStore.write`. Ids are unique in a collection across its partitions by
  construction (a platform counter, or the partition in the id): the SQL adapters refuse a write of an id that another
  partition holds (`PartitionMismatch`, `VersionConflict` for a create-only put). `unique` fields apply per partition.
- **Schemas.** Each document holds `_schema`, the shape number of its collection. A read upcasts an older shape at
  this boundary (`Collection.upcasts`), so a new field needs no migration. A shape newer than the code is refused.
- **CAS.** Each write can take `if_version` (0: create-only). It replaces in-process locks.
- **The atomic batch** (`WorkStore.batch`): writes of one partition and their change events, all or none.
- **The multi-document write** (`WorkStore.write`): every write of more than one document goes through it. It sends
  one batch when it can, else it writes one document at a time.
- **Counters** (`WorkStore.next_number`): one document per partition and name, moved on by CAS.
- **Change events** (`ChangeEvents`, `store/change_events.py`): with them, each write of a project's or a workspace's
  documents, and of an organisation's documents of one person, puts one event in its batch (a write of one document is
  a batch of one): in the document outbox, in the transaction of the writes. A collection whose documents are each one
  person's (a coordinator's, a Master's) names that person (`Collection.person`), so that only they hear it.
- **One view** (`one_view`): an operation that only reads asks for each document once, however many of its parts need
  it, and its parts may run side by side.
"""

from __future__ import annotations

import asyncio
import re
import threading
from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, TypeVar

from naas_abi_core.services.document.DocumentPort import (
    MAX_BATCH_BYTES,
    MAX_BATCH_ENTRIES,
    BatchOperation,
    CollectionSpec,
    DocumentError,
    DocumentNotFound,
    Event,
    FieldSpec,
    OrderBy,
    PartitionMismatch,
    Predicate,
    Value,
    VersionConflict,
    document_size,
    validate_batch,
    validate_portable_id,
)
from naas_abi_core.services.document.DocumentPort import Delete as PortDelete
from naas_abi_core.services.document.DocumentPort import Put as PortPut
from naas_abi_core.services.document.DocumentService import DocumentService
from naas_abi_core.services.work.store.change_events import Change, ChangeEvents

NAMESPACE = "naas_abi_core.services.work"
SCHEMA = "_schema"
PARTITION = "_partition"
STORE_FIELDS = (SCHEMA, PARTITION)
COUNTERS = "counters"
# The projects' collection (`DocumentProjectRepository`): a change event of a project's documents names its workspace.
PROJECTS = "projects"
MAX_ATTEMPTS = 20  # CAS attempts of a counter before it gives up


T = TypeVar("T")


class _View:
    """The reads of one operation, by what they ask, done or in progress."""

    def __init__(self) -> None:
        self.open = True
        self.reads: dict[Any, asyncio.Future[Any]] = {}


_VIEW: ContextVar[_View | None] = ContextVar("work_store_view", default=None)


@contextmanager
def one_view() -> Iterator[None]:
    """While entered, a read (`WorkStore.get`, `all`) that this operation made already is not made again: every part of
    a page asks for the task it shows, and each read is a round trip. Reads asked for side by side share one too.

    For an operation that only reads, and for its time only: work that it started and that goes on after it reads the
    store again. A write forgets the reads, and so does `WorkStore.look_again`.

    An operation that waits for a lock (`TaskBoard.view`: for the change in progress) reads nothing before it holds it,
    nor side by side with it: what it read then is from before that change, and the view would give it after."""
    if (outer := _VIEW.get()) is not None and outer.open:
        yield  # a part of a larger one
        return
    view = _View()
    token = _VIEW.set(view)
    try:
        yield
    finally:
        view.open = False
        view.reads.clear()
        _VIEW.reset(token)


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
        else:
            try:
                valid = isinstance(self.key, str) and bool(
                    validate_portable_id(self.key)
                )
            except ValueError:
                valid = False
            if not valid:
                raise ValueError(
                    f"A {self.kind} partition's key is a nonempty id of printable ASCII, without a space, '/', '\\', "
                    "'?', '#' or '%': it goes in document ids."
                )

    @classmethod
    def parse(cls, value: str) -> Partition:
        """The partition of a `value` (`project:42`, `workspace:w1`, `platform`)."""
        kind, _, key = value.partition(":")
        if kind == "platform" and not key:
            return cls.platform()
        if kind == "project" and re.fullmatch(r"-?[0-9]+", key):
            return cls.project(int(key))
        if kind == "workspace" and key:
            return cls.workspace(key)
        if kind == "organisation" and key:
            return cls.organisation(key)
        raise ValueError(f"{value!r} is not a partition of the work service.")

    @property
    def value(self) -> str:
        """One string for every kind, `project:42` or `platform`: the partition value of the document port."""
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
    # The person a document is of, from its id and the data a put writes (None for a delete), or None: a change
    # event names that person with the document, and only they hear it. None for a collection of no one person.
    person: Callable[[str, Mapping[str, Any] | None], str | None] | None = None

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
            partition_key=PARTITION,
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
    """A document as a read gives it: in the current shape, without `_schema` and `_partition`, and the partition it
    lives in."""

    id: str
    data: dict[str, Any]
    version: int
    created_at: datetime
    updated_at: datetime
    partition: Partition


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
    """Delete the document, which lives in `partition` (a batch refuses a document of another partition); with
    `if_version`, only that version of it. With `must_exist`, a document that is gone is refused (`VersionConflict`),
    not counted as done: the last write of a move, whose old document another process may have deleted."""

    collection: Collection
    id: str
    partition: Partition
    if_version: int | None = None
    must_exist: bool = False


Write = Put | Delete


COUNTER = Collection(COUNTERS, None, (FieldSpec(name="value", type="int"),))


class WorkStore:
    """The work service's documents, for its secondary adapters. `documents` is bound to the work namespace."""

    def __init__(
        self, documents: DocumentService, events: ChangeEvents | None = None
    ) -> None:
        """`events`: the change event of each write of a partition, in the write's batch; None: no event."""
        self._documents = documents
        self._events = events
        self._ensured: set[str] = set()
        self._ensuring = threading.Lock()
        self._workspaces: dict[int, str] = {}  # a project's workspace never changes

    @classmethod
    def on(cls, root: DocumentService, events: ChangeEvents | None = None) -> WorkStore:
        """The store on the engine's document root: the work namespace, used as the service itself."""
        from naas_abi_core.services.iam.enforcement import own_storage

        return cls(own_storage(root.for_namespace(NAMESPACE)), events)

    @property
    def documents(self) -> DocumentService:
        return self._documents

    # One document

    async def ensure(self, *collections: Collection) -> None:
        """Declares each collection once per store: its fields, indexes and unique keys."""
        await asyncio.to_thread(self._ensure, collections)

    async def get(self, collection: Collection, document_id: str) -> Stored | None:
        return await self._once(
            (collection.name, document_id),
            lambda: asyncio.to_thread(self._get, collection, document_id),
        )

    @staticmethod
    def look_again() -> None:
        """Forgets what this operation read (`one_view`): for a reader that saw two reads disagree."""
        if (view := _VIEW.get()) is not None:
            view.reads.clear()

    async def _change(self, write: Callable[..., T], *args: Any) -> T:
        """A write, in a thread. What this operation read before it, or while it ran, is not kept (`one_view`)."""
        try:
            return await asyncio.to_thread(write, *args)
        finally:
            self.look_again()

    async def _once(self, asked: Any, read: Callable[[], Awaitable[T]]) -> T:
        """The read, or this operation's own of the same thing (`one_view`). A read that failed is not kept."""
        view = _VIEW.get()
        if view is None or not view.open:
            return await read()
        key = (id(self), asked)
        shared = view.reads.get(key)
        if shared is None:
            shared = view.reads[key] = asyncio.ensure_future(read())
        try:
            return await shared
        except BaseException:
            if view.reads.get(key) is shared:
                del view.reads[key]
            raise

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
        return await self._change(
            self._put, Put(collection, document_id, partition, data, if_version)
        )

    async def delete(
        self, collection: Collection, document_id: str, *, if_version: int | None = None
    ) -> None:
        """Without a version, deleting a document that is gone does nothing."""
        await self._change(self._delete, collection, document_id, if_version)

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
        found = await self._once(
            (collection.name, repr((tuple(where), order_by))),
            lambda: asyncio.to_thread(self._all, collection, tuple(where), order_by),
        )
        return list(found)

    def read_all(
        self, collection: Collection, where: Sequence[Predicate] = ()
    ) -> list[Stored]:
        """`all`, in the caller's own thread: for a sync service that asks the work service (`source_control`)."""
        return self._all(collection, tuple(where), None)

    async def count(
        self, collection: Collection, where: Sequence[Predicate] = ()
    ) -> int:
        return await asyncio.to_thread(self._count, collection, tuple(where))

    async def batch(
        self,
        partition: Partition,
        writes: Sequence[Write],
        events: Sequence[Event] = (),
    ) -> list[int | None]:
        """The atomic batch: `writes` in one partition and `events` for the outbox, all or none, in one call of the
        document port's `batch`.

        - Each write is in `partition`; at most `MAX_BATCH_ENTRIES` entries (writes and events) and `MAX_BATCH_BYTES`
          of JSON; each document at most once; a `must_exist` delete with `if_version`. Else `ValueError`, before any
          I/O. `WorkStore.write` writes across partitions, and past the limits, one document at a time.
        - A refusal raises the port's exception (`VersionConflict`, `UniqueViolation`, `PartitionMismatch`), with
          `index` the position of the refused write in `writes`, and writes nothing.
        - Safe to repeat, as `WorkStore.write` (a reply that was lost): when a write is refused because it holds its
          result already, each write that holds its result is dropped and the others are sent again as one batch,
          with the events. When every write holds its result, the batch returns the versions and the events are not
          sent again: the port takes no batch without a write. So give events that the writes make sure of: data that
          only this change writes (its op id in it), so that writes that hold their result mean that this change's
          batch, events included, committed. Data that another writer can write the same, with other events or none,
          can lose this call's events.

        With change events, the change event of the writes is one more entry of the batch.

        Returns the new version of each put, and None for each delete, in order.
        """
        writes, events = tuple(writes), tuple(events)
        return await self._change(self._batch, partition, writes, events)

    async def write(self, writes: Sequence[Write]) -> list[int | None]:
        """The multi-document write: every write of more than one document in the work service goes through here.

        When there are several writes, in one partition, that fit one batch (`MAX_BATCH_ENTRIES`, `MAX_BATCH_BYTES`,
        each document once) and have no `must_exist` delete, they go as one batch (`WorkStore.batch`): all of them or
        none, and a refusal writes nothing. Else this writes one document at a time (one write alone is atomic), in
        the order given, and stops at the first refusal: the documents before it stay written. A move to another
        partition is such a write: the port has no transaction across partitions.

        So the caller still orders the writes so that each prefix is a state that readers accept (a task's body before
        its card, an event before the task moves), and so that a repeat of the same writes after a stop completes
        them. Two calls are never one batch: a stop between them leaves the first one written. Each write is safe to
        repeat:

        - a put without a version replaces what is there;
        - a put with a version (0 included) whose check fails counts as done when the document holds exactly this
          data already: an earlier attempt wrote it;
        - a delete of a document that is gone counts as done, except with `must_exist`: then it is refused.

        A refusal raises the port's exception, with `index` the position of the refused write in `writes`.

        Returns the new version of each put, and None for each delete, in order.
        """
        return await self._change(self._write, tuple(writes))

    # Counters

    async def number(self, partition: Partition, name: str) -> int:
        """The counter's current value; 0 before its first number."""
        stored = await self.get(COUNTER, _counter_id(partition, name))
        return int(stored.data["value"]) if stored else 0

    async def next_number(self, partition: Partition, name: str) -> int:
        """The counter's next value, from 1: each call gets its own, across processes."""
        return await self._change(
            self._move_counter, partition, name, lambda value: value + 1
        )

    async def raise_number(self, partition: Partition, name: str, at_least: int) -> int:
        """Moves the counter to `at_least` when it is lower (never down): the value it has then."""
        return await self._change(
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
        event = self._change_event(put.partition, (put,))
        if event is None:
            return self._documents.put(
                put.collection.name, put.id, data, if_version=put.if_version
            ).version
        [document] = self._documents.batch(
            put.partition.value,
            [PortPut(put.collection.name, put.id, data, put.if_version)],
            events=[event],
        )
        assert document is not None  # a put's result
        return document.version

    def _delete(
        self, collection: Collection, document_id: str, if_version: int | None
    ) -> None:
        self._ensure((collection,))
        if self._events is not None:
            # The event names the document's partition: read it first. One that is gone changes nothing.
            try:
                there = self._documents.get(collection.name, document_id)
            except DocumentNotFound:
                there = None
            if there is not None:
                partition = _stored(collection, there).partition
                event = self._change_event(
                    partition, (Delete(collection, document_id, partition, if_version),)
                )
                if event is not None:
                    self._documents.batch(
                        partition.value,
                        [PortDelete(collection.name, document_id, if_version)],
                        events=[event],
                    )
                    return
        self._documents.delete(collection.name, document_id, if_version=if_version)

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

    def _batch(
        self, partition: Partition, writes: tuple[Write, ...], events: tuple[Event, ...]
    ) -> list[int | None]:
        for position, write in enumerate(writes):
            if write.partition != partition:
                raise ValueError(
                    f"Batch write {position} ({write.collection.name}/{write.id}) is in {write.partition.value}, not "
                    f"{partition.value}: a batch writes one partition. WorkStore.write writes across partitions, one "
                    "document at a time."
                )
            if (
                isinstance(write, Delete)
                and write.must_exist
                and write.if_version is None
            ):
                raise ValueError(
                    f"Batch write {position} ({write.collection.name}/{write.id}) must find its document: give it "
                    "if_version, as a batch deletes a document that is gone without an error."
                )
        operations = _operations(writes)
        change = self._change_event(partition, writes)
        if change is not None:
            events = (*events, change)
        validate_batch(partition.value, operations, events)
        self._ensure(tuple(write.collection for write in writes))
        return self._send(partition, writes, operations, events)

    def _write(self, writes: tuple[Write, ...]) -> list[int | None]:
        if not writes:
            return []
        operations = _operations(writes)
        partitions = {write.partition for write in writes}
        self._ensure(tuple(write.collection for write in writes))
        if (
            len(writes) > 1
            and len(partitions) == 1
            and not any(isinstance(w, Delete) and w.must_exist for w in writes)
        ):
            [partition] = partitions
            event = self._change_event(partition, writes)
            events = () if event is None else (event,)
            if _fits(operations, events):
                return self._send(partition, writes, operations, events)
        # One document at a time: the event of each partition goes with its last write there.
        last = {write.partition: position for position, write in enumerate(writes)}
        events_at = {
            position: self._change_event(
                partition, [w for w in writes if w.partition == partition]
            )
            for partition, position in last.items()
        }
        versions: list[int | None] = []
        for position, write in enumerate(writes):
            event = events_at.get(position)
            try:
                if isinstance(write, Delete):
                    self._delete_once(write, event)
                    versions.append(None)
                else:
                    versions.append(self._put_once(write, event))
            except DocumentError as refused:
                raise _at(refused, position)
        return versions

    def _change_event(
        self, partition: Partition, writes: Sequence[Write]
    ) -> Event | None:
        """The change event of `writes` in `partition`, None without change events or for writes that tell no
        reader anything."""
        if self._events is None:
            return None
        return self._events.event(
            partition,
            self._workspace_of(partition),
            [_change(write) for write in writes],
        )

    def _workspace_of(self, partition: Partition) -> str | None:
        """The workspace of a partition: its own, or its project's (read once, then kept); None for another kind, or
        a project that is not stored."""
        if partition.kind == "workspace":
            return str(partition.key)
        if partition.kind != "project" or not isinstance(partition.key, int):
            return None
        found = self._workspaces.get(partition.key)
        if found is None:
            try:
                project = self._documents.get(PROJECTS, str(partition.key))
            except DocumentError:
                return None
            workspace = project.data.get("workspace")
            if not isinstance(workspace, str):
                return None
            found = self._workspaces[partition.key] = workspace
        return found

    def _send(
        self,
        partition: Partition,
        writes: tuple[Write, ...],
        operations: tuple[BatchOperation, ...],
        events: tuple[Event, ...],
    ) -> list[int | None]:
        """One batch; on a refusal of a write that holds its result already, the writes that do not, again."""
        versions: dict[int, int | None] = {}
        pending = list(range(len(writes)))
        while pending:
            try:
                documents = self._documents.batch(
                    partition.value,
                    [operations[position] for position in pending],
                    events=events,
                )
            except DocumentError as refused:
                index = refused.index
                if index is None or not 0 <= index < len(pending):
                    raise
                position = pending[index]
                if not isinstance(refused, VersionConflict):
                    raise _at(refused, position)
                done = self._holds(writes[position], operations[position])
                if done is None:
                    raise _at(refused, position)
                versions[position] = done.version
                rest = []
                for other in pending:
                    if other == position:
                        continue
                    done = self._holds(writes[other], operations[other])
                    if done is None:
                        rest.append(other)
                    else:
                        versions[other] = done.version
                pending = rest
                continue
            for position, document in zip(pending, documents, strict=True):
                versions[position] = None if document is None else document.version
            pending = []
        return [versions[position] for position in range(len(writes))]

    def _holds(self, write: Write, operation: BatchOperation) -> _Done | None:
        """Whether the write holds its result already, and its version: a put whose data is there, a delete whose
        document is gone (not with `must_exist`). None: it does not."""
        try:
            there = self._documents.get(write.collection.name, write.id)
        except DocumentNotFound:
            if isinstance(write, Delete) and not write.must_exist:
                return _Done(None)
            return None
        if isinstance(operation, PortPut) and there.data == operation.data:
            return _Done(there.version)
        return None

    def _put_once(self, put: Put, event: Event | None = None) -> int:
        data = put.collection.stored(put.partition, put.data)
        try:
            if event is None:
                return self._documents.put(
                    put.collection.name, put.id, data, if_version=put.if_version
                ).version
            [document] = self._documents.batch(
                put.partition.value,
                [PortPut(put.collection.name, put.id, data, put.if_version)],
                events=[event],
            )
            assert document is not None  # a put's result
            return document.version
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

    def _delete_once(self, delete: Delete, event: Event | None = None) -> None:
        """Deletes the document, as a batch would: one of another partition is refused (`PartitionMismatch`), one that
        is gone counts as done (except with `must_exist`). It reads the document first, then deletes the version
        read (or the caller's): another write in between makes it read again."""
        name = f"{delete.collection.name}/{delete.id}"
        for _ in range(MAX_ATTEMPTS):
            try:
                there = self._documents.get(delete.collection.name, delete.id)
            except DocumentNotFound:
                if delete.must_exist:
                    raise VersionConflict(f"{name} is gone") from None
                return
            held = there.data.get(PARTITION)
            if held != delete.partition.value:
                raise PartitionMismatch(
                    f"{name} is in {held!r}, not {delete.partition.value!r}"
                )
            if delete.if_version is not None and there.version != delete.if_version:
                raise VersionConflict(
                    f"{name} is at version {there.version}, not {delete.if_version}"
                )
            try:
                if event is None:
                    self._documents.delete(
                        delete.collection.name, delete.id, if_version=there.version
                    )
                else:
                    self._documents.batch(
                        delete.partition.value,
                        [PortDelete(delete.collection.name, delete.id, there.version)],
                        events=[event],
                    )
            except VersionConflict:
                if delete.if_version is not None:
                    if delete.must_exist or self._documents.exists(
                        delete.collection.name, delete.id
                    ):
                        raise
                    return
                continue  # changed or deleted since it was read: read it again
            return
        raise VersionConflict(
            f"{name} changed {MAX_ATTEMPTS} times while it was deleted: try again."
        )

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


@dataclass(frozen=True)
class _Done:
    """A write that holds its result already: the version of a put, None for a delete."""

    version: int | None


def _operations(writes: Sequence[Write]) -> tuple[BatchOperation, ...]:
    """The document port's batch operations of `writes`: each put's data as it is written."""
    return tuple(
        PortDelete(write.collection.name, write.id, write.if_version)
        if isinstance(write, Delete)
        else PortPut(
            write.collection.name,
            write.id,
            write.collection.stored(write.partition, write.data),
            write.if_version,
        )
        for write in writes
    )


def _change(write: Write) -> Change:
    """What a write changes: a delete, or a put and the version it makes when it names the one it replaces; and the
    person the document is of, when its collection names one."""
    person = _person(write)
    if isinstance(write, Delete):
        return Change(write.collection.name, write.id, deleted=True, person=person)
    version = None if write.if_version is None else write.if_version + 1
    return Change(write.collection.name, write.id, version, person=person)


def _person(write: Write) -> str | None:
    of = write.collection.person
    if of is None:
        return None
    try:
        found = of(write.id, None if isinstance(write, Delete) else write.data)
    except Exception:  # noqa: BLE001 - a document of no known person: no one hears it
        return None
    return found if isinstance(found, str) and found else None


def _fits(operations: Sequence[BatchOperation], events: Sequence[Event] = ()) -> bool:
    """Whether the operations and the events fit one batch: at most `MAX_BATCH_ENTRIES` entries, `MAX_BATCH_BYTES` of
    JSON (measured as the port measures it), each document once."""
    if len(operations) + len(events) > MAX_BATCH_ENTRIES:
        return False
    if len({(o.collection, o.id) for o in operations}) < len(operations):
        return False
    # An event counts as the port counts it: its type and the JSON of its payload.
    size = sum(document_size(e.type, dict(e.payload)) for e in events)
    for operation in operations:
        size += len(operation.collection.encode())
        if isinstance(operation, PortPut):
            size += document_size(operation.id, operation.data)
        else:
            size += len(operation.id.encode())
        if size > MAX_BATCH_BYTES:
            return False
    return True


_BATCH_OPERATION = re.compile(r"^Batch operation \d+")


def _at(refused: DocumentError, position: int) -> DocumentError:
    """The port's refusal, named after the position of the refused write in the caller's writes."""
    if refused.index != position:
        refused.index = position
        message = str(refused)
        refused.args = (
            _BATCH_OPERATION.sub(f"Batch operation {position}", message)
            if _BATCH_OPERATION.match(message)
            else f"Write {position}: {message}",
        )
    return refused


def _stored(collection: Collection, document: Any) -> Stored:
    try:
        partition = Partition.parse(document.data[PARTITION])
    except (KeyError, TypeError, ValueError):
        raise DocumentShapeError(
            f"{collection.name}/{document.id} has no readable {PARTITION}."
        ) from None
    return Stored(
        document.id,
        collection.upcast(document.id, document.data),
        document.version,
        document.created_at,
        document.updated_at,
        partition,
    )
