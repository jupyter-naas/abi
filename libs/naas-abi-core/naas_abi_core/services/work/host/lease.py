"""The work lease: one process serves the work service.

A document of the work namespace, in the platform partition (`work_lease/work`), names its holder and how long its
lease lasts. The holder renews it by compare-and-set while it serves: each renewal writes a new version, and
`if_version` refuses a write of anyone who read it before another took it. A process takes it when it is free:
released, or expired.

A process sees an expiry on its own clock: the version did not move for the lease's time since it first read that
version. So the hosts' clocks are never compared, as with the engine's lease. The holder counts its time from before
its write, and another process counts from after its read of that write: the holder stops before the other takes it.
A process that loses a renewal stops serving at once.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable

from naas_abi_core.services.document.DocumentPort import DocumentError, FieldSpec
from naas_abi_core.services.work.store.documents import (
    Collection,
    Partition,
    Stored,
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
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        """`owner`: this process's id (the engine's instance id); a new one by default."""
        if seconds <= 0:
            raise ValueError("A lease lasts more than 0 seconds.")
        self.owner = owner or uuid.uuid4().hex
        self.seconds = seconds
        self.term = (
            0  # one more each time this process takes the lease (not at a renewal)
        )
        self._store = store
        self._monotonic = monotonic
        self._version: int | None = None
        self._until = 0.0
        self._seen: tuple[int, float] | None = (
            None  # another's version, and when this process first read it
        )

    @property
    def held(self) -> bool:
        """Whether this process holds the lease now, by its own count."""
        return self._version is not None and self._monotonic() < self._until

    @property
    def remaining(self) -> float:
        """The seconds this process still holds the lease without a renewal; 0 when it does not hold it."""
        return max(0.0, self._until - self._monotonic()) if self.held else 0.0

    async def hold(self) -> bool:
        """Takes the lease when it is free, or renews it once a third of it is gone. False when another process
        holds it, or when the store refuses: this process then does not hold it."""
        now = self._monotonic()
        if self._version is not None and now < self._until - (2 * self.seconds / 3):
            return True
        try:
            await self._store.ensure(LEASES)
            current = await self._store.get(LEASES, LEASE_ID)
            if current is None:
                version = 0
            elif self._version is not None and current.version == self._version:
                version = current.version  # this process's own: a renewal
            elif self._free(current):
                version = current.version
            else:
                self._lose()
                return False
            taking = self._version is None
            self._version = await self._store.put(
                LEASES,
                LEASE_ID,
                Partition.platform(),
                {"owner": self.owner, "seconds": self.seconds, "released": False},
                if_version=version,
            )
        except DocumentError:  # a conflict: another process took it first
            self._lose()
            return False
        if taking:
            self.term += 1
        self._until = now + self.seconds
        self._seen = None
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
                {"owner": self.owner, "seconds": self.seconds, "released": True},
                if_version=version,
            )
        except DocumentError:
            pass  # another took it, or it expires anyway

    def forget(self) -> None:
        """Stops holding it without a write: it expires for the others."""
        self._lose()

    def _free(self, current: Stored) -> bool:
        """Whether another's lease is free: released, or its version did not move for its time since this process
        first read that version."""
        if current.data.get("released") is True:
            return True
        read_at = (
            self._monotonic()
        )  # after the read: the holder wrote that version before
        if self._seen is None or self._seen[0] != current.version:
            self._seen = (current.version, read_at)
            return False
        seconds = current.data.get("seconds")
        lasts = float(seconds) if isinstance(seconds, (int, float)) else self.seconds
        return read_at - self._seen[1] >= lasts

    def _lose(self) -> None:
        self._version = None
        self._until = 0.0
