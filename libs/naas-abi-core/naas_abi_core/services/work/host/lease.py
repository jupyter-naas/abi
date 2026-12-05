"""The work lease: one process serves the work service.

A document of the work namespace, in the platform partition (`work_lease/work`), names its holder and when it
expires. A process takes it when it is free (released, or expired), and renews it by compare-and-set while it serves:
`if_version` refuses a write of anyone who read it before another took it. As the document outbox relay's lease.

The holder counts its time from before its write, so it never takes its lease for longer than the document says. A
process that loses a renewal stops serving at once.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from naas_abi_core.services.document.DocumentPort import DocumentError, FieldSpec
from naas_abi_core.services.work.store.documents import (
    Collection,
    Partition,
    WorkStore,
)

LEASES = Collection(
    "work_lease",
    "platform",
    (FieldSpec(name="owner", type="string"),),
)
LEASE_ID = "work"
LEASE_SECONDS = 30.0


class WorkLease:
    def __init__(
        self,
        store: WorkStore,
        owner: str | None = None,
        seconds: float = LEASE_SECONDS,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        """`owner`: this process's id (the engine's instance id); a new one by default."""
        if seconds <= 0:
            raise ValueError("A lease lasts more than 0 seconds.")
        self.owner = owner or uuid.uuid4().hex
        self.seconds = seconds
        self._store = store
        self._clock = clock
        self._monotonic = monotonic
        self._version: int | None = None
        self._until = 0.0

    @property
    def held(self) -> bool:
        """Whether this process holds the lease now, by its own count."""
        return self._version is not None and self._monotonic() < self._until

    async def hold(self) -> bool:
        """Takes the lease when it is free, or renews it once a third of it is gone. False when another process
        holds it, or when the store refuses: this process then does not hold it."""
        now = self._monotonic()
        if self._version is not None and now < self._until - (2 * self.seconds / 3):
            return True
        wall = self._clock()
        try:
            await self._store.ensure(LEASES)
            current = await self._store.get(LEASES, LEASE_ID)
            if current is None:
                version = 0
            else:
                expires_at = current.data.get("expires_at")
                mine = current.data.get("owner") == self.owner
                if not mine and isinstance(expires_at, datetime) and expires_at > wall:
                    self._lose()
                    return False
                version = current.version
            self._version = await self._store.put(
                LEASES,
                LEASE_ID,
                Partition.platform(),
                {
                    "owner": self.owner,
                    "expires_at": wall + timedelta(seconds=self.seconds),
                },
                if_version=version,
            )
        except DocumentError:  # a conflict: another process took it first
            self._lose()
            return False
        self._until = now + self.seconds
        return True

    async def release(self) -> None:
        """Gives the lease up: another process may take it at once."""
        version = self._version
        self._lose()
        if version is None:
            return
        try:
            await self._store.put(
                LEASES,
                LEASE_ID,
                Partition.platform(),
                {"owner": self.owner, "expires_at": self._clock()},
                if_version=version,
            )
        except DocumentError:
            pass  # another took it, or it expires anyway

    def _lose(self) -> None:
        self._version = None
        self._until = 0.0
