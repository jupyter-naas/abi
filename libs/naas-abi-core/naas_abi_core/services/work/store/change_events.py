"""Change events: what a write of the work service tells the readers of a board in other processes.

`WorkStore` asks its `ChangeEvents` for the event of the writes it sends in one partition, and puts that event in the
same batch of the document port: in the document outbox, in the transaction of the writes. A refused write puts none.
The document service's relay publishes it on `outbox_topic("naas_abi_core.services.work")`, with the partition as
the routing key (`outbox_route`).

`OutboxChangeEvents` binds the port. Its event names the workspace, the project (None for a workspace's own
documents) and each document written: its collection, its id, and the version the write makes (`version`), or
`deleted`. A put that replaces whatever is there names no version: a reader reads the document. A document of one
person (a coordinator's, a Master's: `Collection.person`) names that person too (`person`, a principal id): a reader
gives it to that person alone. Ids, versions, names of collections and principal ids only: the bus checks no
permission, so a payload holds no document content.

An organisation's partition (its coordinators', its Masters' and its settings' documents) has no workspace: its event
names the organisation (`organisation`; `workspace` and `project` are None), and only the documents of one person. No
reader reads the others, and each reader of the organisation's workspaces would hear them.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from naas_abi_core.services.document.DocumentPort import (
    MAX_EVENT_PAYLOAD_BYTES,
    Event,
    Value,
    document_size,
)

if TYPE_CHECKING:
    from naas_abi_core.services.work.store.documents import Partition

EVENT_TYPE = "work.changed"
# The collections whose writes tell no reader anything: the counters.
QUIET_COLLECTIONS = frozenset({"counters"})


@dataclass(frozen=True)
class Change:
    """One document a write changes: the version the write makes when it names the version it replaces (a create
    makes 1), None for a put that replaces whatever is there; `deleted` for a delete."""

    collection: str
    id: str
    version: int | None = None
    deleted: bool = False
    # The person the document is of (`Collection.person`), or None.
    person: str | None = None


class ChangeEvents(Protocol):
    """The event that goes with writes in one partition, or None for writes that tell no reader anything."""

    def event(
        self,
        partition: Partition,
        workspace: str | None,
        changes: Sequence[Change],
    ) -> Event | None: ...


class OutboxChangeEvents:
    """One `publish` event for the writes of a project or of a workspace, and for the writes of one person's documents
    in an organisation: the readers in every process hear it. The other writes of an organisation's partition, those
    of the platform's partition, and counters, make none."""

    def event(
        self,
        partition: Partition,
        workspace: str | None,
        changes: Sequence[Change],
    ) -> Event | None:
        if partition.kind not in ("project", "workspace", "organisation"):
            return None
        personal = partition.kind == "organisation"
        documents: list[Value] = []
        for change in changes:
            if change.collection in QUIET_COLLECTIONS:
                continue
            if personal and change.person is None:
                continue
            entry: dict[str, Value] = {"collection": change.collection, "id": change.id}
            if change.deleted:
                entry["deleted"] = True
            elif change.version is not None:
                entry["version"] = change.version
            if change.person is not None:
                entry["person"] = change.person
            documents.append(entry)
        if not documents:
            return None
        payload: dict[str, Value]
        if personal:
            payload = {
                "workspace": None,
                "project": None,
                "organisation": partition.key,
                "documents": documents,
            }
        else:
            payload = {
                "workspace": workspace,
                "project": partition.key if partition.kind == "project" else None,
                "documents": documents,
            }
        # Measured as the port measures a payload (`document_size` of no id).
        if document_size("", payload) > MAX_EVENT_PAYLOAD_BYTES:
            # Too many documents to name: every document of the partition may have changed.
            payload = {**payload, "documents": [], "all": True}
        return Event(EVENT_TYPE, payload, delivery="publish")
