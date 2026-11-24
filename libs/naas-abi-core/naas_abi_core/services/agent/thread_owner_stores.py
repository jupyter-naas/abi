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


class DocumentThreadOwners(ThreadOwnersPort):
    """Owners kept in a document namespace, one create-only document per thread."""

    def __init__(self, documents: DocumentService, *, agent_id: str) -> None:
        self.documents = documents
        self.agent_id = agent_id
        self._since: datetime | None = None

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

    def get(self, thread_id: str) -> ThreadOwner | None:
        try:
            data = self.documents.get(THREAD_OWNERS, self._key(thread_id)).data
        except (DocumentNotFound, CollectionNotFound):
            return None
        floor = data.get("floor")
        return ThreadOwner(str(data["owner"]), str(floor) if floor else None)

    def claim(self, thread_id: str, owner: ThreadOwner) -> ThreadOwner:
        data: dict[str, Any] = {
            "agent_id": self.agent_id,
            "thread_id": thread_id,
            "owner": owner.owner,
            "floor": owner.floor or "",
        }
        try:
            self.documents.put(THREAD_OWNERS, self._key(thread_id), data, if_version=0)
        except VersionConflict:
            held = self.get(thread_id)
            if held is not None:
                return held
            raise
        return owner

    def release(self, thread_id: str) -> None:
        try:
            self.documents.delete(THREAD_OWNERS, self._key(thread_id), if_version=None)
        except (DocumentNotFound, CollectionNotFound):
            pass

    def since(self) -> datetime:
        if self._since is None:
            now = datetime.now(UTC).isoformat()
            record: dict[str, Any] = {
                "agent_id": self.agent_id,
                "thread_id": "",
                "owner": "",
                "since": now,
            }
            try:
                self.documents.put(THREAD_OWNERS, _SINCE_KEY, record, if_version=0)
            except VersionConflict:
                pass
            stored = self.documents.get(THREAD_OWNERS, _SINCE_KEY).data["since"]
            self._since = as_utc(datetime.fromisoformat(str(stored)))
        return self._since


class PostgresThreadOwners(ThreadOwnersPort):
    """Owners kept in two tables beside a ``PostgresSaver``'s, on its connection
    (``lock``: the saver's, when it serializes its own use of the connection)."""

    def __init__(
        self, connection: Any, lock: AbstractContextManager[Any] | None = None
    ) -> None:
        self.connection = connection
        self.lock = lock if lock is not None else nullcontext()
        self._since: datetime | None = None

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

    def get(self, thread_id: str) -> ThreadOwner | None:
        rows = self._execute(
            "SELECT owner, floor FROM abi_agent_thread_owners WHERE thread_id = %s",
            (thread_id,),
        )
        if not rows:
            return None
        owner, floor = self._row(rows[0])
        return ThreadOwner(str(owner), str(floor) if floor else None)

    def claim(self, thread_id: str, owner: ThreadOwner) -> ThreadOwner:
        self._execute(
            "INSERT INTO abi_agent_thread_owners (thread_id, owner, floor) "
            "VALUES (%s, %s, %s) ON CONFLICT (thread_id) DO NOTHING",
            (thread_id, owner.owner, owner.floor),
        )
        held = self.get(thread_id)
        if held is None:  # released in between: nobody holds it now
            raise RuntimeError(
                f"The owner of thread {thread_id!r} changed while claiming"
            )
        return held

    def release(self, thread_id: str) -> None:
        self._execute(
            "DELETE FROM abi_agent_thread_owners WHERE thread_id = %s", (thread_id,)
        )

    def since(self) -> datetime:
        if self._since is None:
            self._execute(
                "INSERT INTO abi_agent_memory_settings (name, value) "
                "VALUES ('owners_since', %s) ON CONFLICT (name) DO NOTHING",
                (datetime.now(UTC).isoformat(),),
            )
            rows = self._execute(
                "SELECT value FROM abi_agent_memory_settings WHERE name = 'owners_since'"
            )
            (value,) = self._row(rows[0])
            self._since = as_utc(datetime.fromisoformat(str(value)))
        return self._since
