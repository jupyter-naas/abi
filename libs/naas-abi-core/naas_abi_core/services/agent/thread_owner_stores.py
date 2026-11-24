"""Adapters of ``ThreadOwnersPort``: where the owner of each memory thread is kept.

* ``DocumentThreadOwners``: next to the checkpoints of a document-backed scope
  (the engine's agent memory), one create-only document per thread;
* ``PostgresThreadOwners``: next to a ``PostgresSaver``'s tables (agent memory
  in ``POSTGRES_URL`` without NATS);
* ``InMemoryThreadOwners``: for a process's in-memory checkpoints.
"""

from __future__ import annotations

import hashlib
import json
import threading
from contextlib import AbstractContextManager, nullcontext
from datetime import UTC, datetime
from typing import Any

from naas_abi_core.services.agent.thread_owners import (
    ThreadClaimRace,
    ThreadOwner,
    ThreadOwnersPort,
    as_utc,
)
from naas_abi_core.services.document.DocumentPort import (
    CollectionNotFound,
    CollectionSpec,
    DocumentNotFound,
    FieldSpec,
    VersionConflict,
)
from naas_abi_core.services.document.DocumentService import DocumentService

THREAD_OWNERS = "agent_thread_owners"
# The document of the scope's start, in the owners collection: thread keys are
# SHA-256 digests, so this key is never a thread's.
_SINCE_KEY = "owners-since"


class InMemoryThreadOwners(ThreadOwnersPort):
    """Owners of a process's in-memory checkpoints: they start together."""

    def __init__(self) -> None:
        self._owners: dict[str, ThreadOwner] = {}
        self._lock = threading.Lock()
        self._since = datetime.now(UTC)

    def get(self, thread_id: str) -> ThreadOwner | None:
        return self._owners.get(thread_id)

    def claim(self, thread_id: str, owner: ThreadOwner) -> ThreadOwner:
        with self._lock:
            return self._owners.setdefault(thread_id, owner)

    def release(self, thread_id: str) -> None:
        with self._lock:
            self._owners.pop(thread_id, None)

    def since(self) -> datetime:
        return self._since

    def recorded_since(self) -> datetime | None:
        return self._since

    def start_no_later_than(self, moment: datetime) -> None:
        with self._lock:
            self._since = min(self._since, as_utc(moment))


class DocumentThreadOwners(ThreadOwnersPort):
    """Owners kept in a document namespace, one create-only document per thread."""

    def __init__(self, documents: DocumentService, *, agent_id: str) -> None:
        self.documents = documents
        self.agent_id = agent_id

    def setup(self) -> None:
        fields = tuple(
            FieldSpec(name=name, type="string", indexed=True)
            for name in ("agent_id", "thread_id", "owner")
        )
        self.documents.ensure_collection(
            CollectionSpec(name=THREAD_OWNERS, fields=fields)
        )
        self.since()  # recorded when the scope first binds owners

    def _key(self, thread_id: str) -> str:
        parts = json.dumps([self.agent_id, "owner", thread_id], ensure_ascii=True)
        return hashlib.sha256(parts.encode()).hexdigest()

    @staticmethod
    def _record(data: dict[str, Any]) -> ThreadOwner:
        floor = data.get("floor")
        return ThreadOwner(str(data["owner"]), str(floor) if floor else None)

    def get(self, thread_id: str) -> ThreadOwner | None:
        try:
            data = self.documents.get(THREAD_OWNERS, self._key(thread_id)).data
        except (DocumentNotFound, CollectionNotFound):
            return None
        return self._record(data)

    def claim(self, thread_id: str, owner: ThreadOwner) -> ThreadOwner:
        data: dict[str, Any] = {
            "agent_id": self.agent_id,
            "thread_id": thread_id,
            "owner": owner.owner,
            "floor": owner.floor or "",
        }
        for _ in range(2):  # once more when released while claiming
            try:
                self.documents.put(
                    THREAD_OWNERS, self._key(thread_id), data, if_version=0
                )
            except VersionConflict:
                held = self.get(thread_id)
                if held is not None:
                    return held
                continue
            return owner
        raise ThreadClaimRace()

    def release(self, thread_id: str) -> None:
        try:
            self.documents.delete(THREAD_OWNERS, self._key(thread_id), if_version=None)
        except (DocumentNotFound, CollectionNotFound):
            pass

    def _since_document(self) -> Any:
        try:
            return self.documents.get(THREAD_OWNERS, _SINCE_KEY)
        except (DocumentNotFound, CollectionNotFound):
            return None

    def recorded_since(self) -> datetime | None:
        document = self._since_document()
        if document is None:
            return None
        return as_utc(datetime.fromisoformat(str(document.data["since"])))

    def since(self) -> datetime:
        recorded = self.recorded_since()
        if recorded is not None:
            return recorded
        record: dict[str, Any] = {
            "agent_id": self.agent_id,
            "thread_id": "",
            "owner": "",
            "since": datetime.now(UTC).isoformat(),
        }
        try:
            self.documents.put(THREAD_OWNERS, _SINCE_KEY, record, if_version=0)
        except VersionConflict:
            pass  # another process recorded it first
        recorded = self.recorded_since()
        assert recorded is not None
        return recorded

    def start_no_later_than(self, moment: datetime) -> None:
        moment = as_utc(moment)
        self.since()
        for _ in range(3):
            document = self._since_document()
            current = as_utc(datetime.fromisoformat(str(document.data["since"])))
            if moment >= current:
                return
            data = {**document.data, "since": moment.isoformat()}
            try:
                self.documents.put(
                    THREAD_OWNERS, _SINCE_KEY, data, if_version=document.version
                )
                return
            except VersionConflict:
                continue
        raise RuntimeError("The start of agent memory owners kept changing")


class PostgresThreadOwners(ThreadOwnersPort):
    """Owners kept in two tables beside a ``PostgresSaver``'s, on its connection
    (``lock``: the saver's, when it serializes its own use of the connection)."""

    def __init__(
        self, connection: Any, lock: AbstractContextManager[Any] | None = None
    ) -> None:
        self.connection = connection
        self.lock = lock if lock is not None else nullcontext()
        self._tables = False  # known to exist (tables are never dropped)

    def _execute(self, sql: str, params: tuple[Any, ...] = ()) -> list[Any]:
        with self.lock, self.connection.cursor() as cursor:
            cursor.execute(sql, params)
            return list(cursor.fetchall()) if cursor.description else []

    def setup(self) -> None:
        self._execute(
            "CREATE TABLE IF NOT EXISTS abi_agent_thread_owners ("
            "thread_id TEXT PRIMARY KEY, owner TEXT NOT NULL, floor TEXT, "
            "claimed_at TIMESTAMPTZ NOT NULL DEFAULT now())"
        )
        self._execute(
            "CREATE TABLE IF NOT EXISTS abi_agent_memory_settings "
            "(name TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        self.since()

    @staticmethod
    def _row(row: Any) -> tuple[Any, ...]:
        return tuple(row.values()) if isinstance(row, dict) else tuple(row)

    def _exists(self) -> bool:
        """Whether this database ever bound owners (a migration source may not)."""
        if not self._tables:
            (found,) = self._row(
                self._execute(
                    "SELECT to_regclass('abi_agent_thread_owners') IS NOT NULL "
                    "AND to_regclass('abi_agent_memory_settings') IS NOT NULL"
                )[0]
            )
            self._tables = bool(found)
        return self._tables

    def get(self, thread_id: str) -> ThreadOwner | None:
        if not self._exists():
            return None
        rows = self._execute(
            "SELECT owner, floor FROM abi_agent_thread_owners WHERE thread_id = %s",
            (thread_id,),
        )
        if not rows:
            return None
        owner, floor = self._row(rows[0])
        return ThreadOwner(str(owner), str(floor) if floor else None)

    def claim(self, thread_id: str, owner: ThreadOwner) -> ThreadOwner:
        for _ in range(2):  # once more when released while claiming
            self._execute(
                "INSERT INTO abi_agent_thread_owners (thread_id, owner, floor) "
                "VALUES (%s, %s, %s) ON CONFLICT (thread_id) DO NOTHING",
                (thread_id, owner.owner, owner.floor),
            )
            held = self.get(thread_id)
            if held is not None:
                return held
        raise ThreadClaimRace()

    def release(self, thread_id: str) -> None:
        self._execute(
            "DELETE FROM abi_agent_thread_owners WHERE thread_id = %s", (thread_id,)
        )

    def recorded_since(self) -> datetime | None:
        if not self._exists():
            return None
        rows = self._execute(
            "SELECT value FROM abi_agent_memory_settings WHERE name = 'owners_since'"
        )
        if not rows:
            return None
        (value,) = self._row(rows[0])
        return as_utc(datetime.fromisoformat(str(value)))

    def since(self) -> datetime:
        recorded = self.recorded_since()
        if recorded is not None:
            return recorded
        self._execute(
            "INSERT INTO abi_agent_memory_settings (name, value) "
            "VALUES ('owners_since', %s) ON CONFLICT (name) DO NOTHING",
            (datetime.now(UTC).isoformat(),),
        )
        recorded = self.recorded_since()
        assert recorded is not None
        return recorded

    def start_no_later_than(self, moment: datetime) -> None:
        moment = as_utc(moment)
        if moment >= self.since():
            return
        self._execute(
            "UPDATE abi_agent_memory_settings SET value = %s "
            "WHERE name = 'owners_since' AND value > %s",
            (moment.isoformat(), moment.isoformat()),
        )
