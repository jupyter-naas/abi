"""Change events: what a write of the work service tells the readers of a board in other processes.

`WorkStore` asks its `ChangeEvents` for the event of the writes it sends in one partition, and puts that event in the
same batch of the document port: in the document outbox, in the transaction of the writes. A refused write puts none.
The document service's relay publishes it on `outbox_topic("naas_abi_core.services.work")`, with the partition as
the routing key (`outbox_route`).

`OutboxChangeEvents` binds the port. Its event names the workspace, the project (None for a workspace's own
documents) and each document written: its collection, its id, and the version the write makes (`version`), or
`deleted`. A put that replaces whatever is there names no version: a reader reads the document. Ids, versions and
names of collections only: the bus checks no permission, so a payload holds no document content.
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


class ChangeEvents(Protocol):
    """The event that goes with writes in one partition, or None for writes that tell no reader anything."""

    def event(
        self,
        partition: Partition,
        workspace: str | None,
        changes: Sequence[Change],
    ) -> Event | None: ...


class OutboxChangeEvents:
    """One `publish` event for the writes of a project or of a workspace: the board's readers in every process hear
    it. Writes of an organisation's or of the platform's partition, and counters, make none."""

    def event(
        self,
        partition: Partition,
        workspace: str | None,
        changes: Sequence[Change],
    ) -> Event | None:
        if partition.kind not in ("project", "workspace"):
            return None
        documents: list[Value] = []
        for change in changes:
            if change.collection in QUIET_COLLECTIONS:
                continue
            entry: dict[str, Value] = {"collection": change.collection, "id": change.id}
            if change.deleted:
                entry["deleted"] = True
            elif change.version is not None:
                entry["version"] = change.version
            documents.append(entry)
        if not documents:
            return None
        payload: dict[str, Value] = {
            "workspace": workspace,
            "project": partition.key if partition.kind == "project" else None,
            "documents": documents,
        }
        # Measured as the port measures a payload (`document_size` of no id).
        if document_size("", payload) > MAX_EVENT_PAYLOAD_BYTES:
            # Too many documents to name: every document of the partition may have changed.
            payload = {**payload, "documents": [], "all": True}
        return Event(EVENT_TYPE, payload, delivery="publish")
