"""What the coordinators' document adapters share.

- **One organisation per adapter.** Each adapter is built with the organisation it serves: every document holds it in
  the indexed field `organisation`, every read filters on it, and a document of another organisation is never read.
- **The partition.** A coordinator's documents live in its partition: its project's, its workspace's or its
  organisation's (`partition_of`). A document of a task lives in its project's, else the platform's.
- **Ids.** A coordinator's own document is named after its key (`key_text`), a thread's after its chat (`chat_id`).
  A numbered one (an entry, a reason, a thread, a request, a proposal) takes the next number of its organisation's
  counter (`WorkStore.next_number(Partition.organisation(...), name)`) and is named `<organisation>:<number>`: two
  organisations count apart, and their ids never meet.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, TypeVar

from naas_abi_core.services.document.DocumentPort import (
    MAX_IN_VALUES,
    FieldSpec,
    Predicate,
    Value,
    VersionConflict,
)
from naas_abi_core.services.work.coordinators.domain.models import (
    CoordinatorKey,
    Kind,
    key_of,
    key_text,
    valid_person,
)
from naas_abi_core.services.work.store.documents import (
    Collection,
    Delete,
    Partition,
    Stored,
    WorkStore,
    Write,
)

ORGANISATION = FieldSpec(name="organisation", type="string", indexed=True)
KEY = FieldSpec(name="key", type="string", indexed=True)
THREAD = FieldSpec(name="thread", type="int", indexed=True)
NUMBER = FieldSpec(name="number", type="int", indexed=True)
STATE = FieldSpec(name="state", type="string", indexed=True)
SAVE_ATTEMPTS = 20  # CAS attempts of one change before it gives up
PAGE = 1000  # the most documents one `find` reads
_PLAIN_ID = re.compile(r"[A-Za-z0-9._:-]{1,200}")
_THREAD = re.compile(r":thread:[0-9]+$")

T = TypeVar("T")


class CoordinatorsBusy(RuntimeError):
    """A document changed too many times in a row while one change was saved."""


def partition_of(key: CoordinatorKey) -> Partition:
    """Where a coordinator's documents live: its project's, its workspace's or its organisation's partition."""
    if key.kind is Kind.PROJECT:
        return Partition.project(key.project_id)
    if key.kind is Kind.WORKSPACE:
        return Partition.workspace(str(key.id))
    return Partition.organisation(str(key.id))


def project_partition(project_id: int | None) -> Partition:
    """Where a document of a task lives: its project's partition, else the platform's."""
    return Partition.platform() if project_id is None else Partition.project(project_id)


def chat_id(key: CoordinatorKey, thread: int | None = None) -> str:
    """A coordinator's main chat (`project:3`) or one of its threads (`project:3:thread:7`), as a document id."""
    return key_text(key) + (f":thread:{thread}" if thread is not None else "")


def person_of(document_id: str, data: Mapping[str, Any] | None) -> str | None:
    """The person a coordinator's document is of (`Collection.person`): its `key` field's, else its id's when the id is
    a key's text or a chat's (`chat_id`); None for neither (a numbered document's delete)."""
    text = data.get("key") if data is not None else None
    if not isinstance(text, str):
        text = _THREAD.sub("", document_id)
    try:
        person = key_of(text).person
    except ValueError:
        return None
    return person if valid_person(person) else None


def person_field(document_id: str, data: Mapping[str, Any] | None) -> str | None:
    """The person a document names in its `person` field (`Collection.person`); None for a delete."""
    person = data.get("person") if data is not None else None
    return person if valid_person(person) else None


def plain_id(text: str) -> str:
    """`text` as a document id: kept when it is short ASCII without `/`, else `h:` and its SHA-256."""
    if _PLAIN_ID.fullmatch(text):
        return text
    return "h:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def utc(at: datetime | None) -> datetime | None:
    return None if at is None else at.astimezone(UTC)


def iso(at: datetime) -> str:
    """A time inside a JSON value: ISO 8601, in UTC."""
    return at.astimezone(UTC).isoformat()


def from_iso(text: str) -> datetime:
    return datetime.fromisoformat(text).astimezone(UTC)


def chunks(values: Sequence[T], size: int = MAX_IN_VALUES) -> Iterable[Sequence[T]]:
    for start in range(0, len(values), size):
        yield values[start : start + size]


class OrganisationDocuments:
    """The documents of one organisation in the work service's store: what every coordinators' document adapter is
    built on."""

    def __init__(self, store: WorkStore, organisation_id: str) -> None:
        Partition.organisation(organisation_id)  # refuses an id no partition takes
        self._store = store
        self._organisation = organisation_id

    @property
    def organisation(self) -> str:
        return self._organisation

    def numbered(self, number: int) -> str:
        """The id of a numbered document of this organisation."""
        return f"{self._organisation}:{number}"

    async def next_number(self, name: str) -> int:
        return await self._store.next_number(
            Partition.organisation(self._organisation), name
        )

    def owned(self, data: dict[str, Value]) -> dict[str, Value]:
        """The data with this organisation in it."""
        return {**data, "organisation": self._organisation}

    def where(self, *predicates: Predicate) -> list[Predicate]:
        return [("organisation", "eq", self._organisation), *predicates]

    async def get(self, collection: Collection, document_id: str) -> Stored | None:
        """The document when it is this organisation's; None otherwise."""
        stored = await self._store.get(collection, document_id)
        if stored is None or stored.data.get("organisation") != self._organisation:
            return None
        return stored

    async def all(
        self,
        collection: Collection,
        *predicates: Predicate,
        order_by: tuple[str, Any] | None = None,
    ) -> list[Stored]:
        return await self._store.all(
            collection, self.where(*predicates), order_by=order_by
        )

    async def first(
        self,
        collection: Collection,
        *predicates: Predicate,
        order_by: tuple[str, Any],
        limit: int,
    ) -> list[Stored]:
        """The first `limit` matching documents in that order (at most `PAGE`)."""
        if limit < 1:
            return []
        page, _ = await self._store.find(
            collection,
            self.where(*predicates),
            order_by=order_by,
            limit=min(limit, PAGE),
        )
        return page

    async def put(
        self,
        collection: Collection,
        document_id: str,
        partition: Partition,
        data: dict[str, Value],
        *,
        if_version: int | None = None,
    ) -> int:
        """Writes the document whole: whatever is there, or with `if_version` only that version (0: create-only)."""
        return await self._store.put(
            collection, document_id, partition, self.owned(data), if_version=if_version
        )

    async def write(self, writes: Sequence[Write]) -> None:
        """Several writes, through the multi-document write."""
        if writes:
            await self._store.write(writes)

    async def delete(self, collection: Collection, document_ids: Iterable[str]) -> None:
        """Deletes this organisation's documents with these ids, through the multi-document write: each one read first,
        for its partition. A document that is gone, or of another organisation, is left as it is."""
        await self.write(
            [
                Delete(collection, stored.id, stored.partition)
                for document_id in document_ids
                if (stored := await self.get(collection, document_id)) is not None
            ]
        )

    async def count(self, collection: Collection, *predicates: Predicate) -> int:
        return await self._store.count(collection, self.where(*predicates))

    async def change(
        self,
        collection: Collection,
        document_id: str,
        partition: Partition,
        change: Callable[[Stored | None], dict[str, Value] | None],
    ) -> tuple[Stored | None, dict[str, Value] | None]:
        """Reads the document, then writes what `change` makes of it by CAS on the version read, reading again on a
        conflict. `change` returns None to write nothing. The document as read, and the data written (None: none)."""
        for _ in range(SAVE_ATTEMPTS):
            stored = await self.get(collection, document_id)
            data = change(stored)
            if data is None:
                return stored, None
            try:
                await self._store.put(
                    collection,
                    document_id,
                    partition,
                    self.owned(data),
                    if_version=stored.version if stored is not None else 0,
                )
            except VersionConflict:
                continue
            return stored, data
        raise CoordinatorsBusy(
            f"{collection.name}/{document_id} changed {SAVE_ATTEMPTS} times while one change was saved: try again."
        )
