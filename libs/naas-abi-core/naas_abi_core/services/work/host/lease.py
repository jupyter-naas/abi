"""The work lease: one process serves the work service.

A document of the work namespace, in the platform partition (`work_lease/work`), names its holder and how long its
lease lasts. The holder renews it by compare-and-set while it serves: each renewal writes a new version, and
`if_version` refuses a write of anyone who read it before another took it. A process takes it when it is free:
released, or expired.

A process sees an expiry on its own clock: the version did not move for the lease's time since it first read that
version. So the hosts' clocks are never compared, as with the engine's lease. The holder counts its time from before
its write, and another process counts from after its read of that write: the holder stops before the other takes it.
A process that loses a renewal stops serving at once.

A renewal is lost only when another process wrote the lease first (a version conflict), or when the lease runs out on
this process's clock. A renewal that gets no answer (a timeout, a dropped connection) may have been written: the
holder keeps the lease while its time lasts, and its next renewal finds the stored lease its own by its `owner`, at
whatever version it has, and renews it there.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable

from naas_abi_core.services.document.DocumentPort import (
    DocumentNotFound,
    FieldSpec,
    UniqueViolation,
    VersionConflict,
)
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
log = logging.getLogger(__name__)

LEASE_ID = "work"
LEASE_SECONDS = 30.0
# What a write of the lease raises when another process wrote it first.
_TAKEN = (VersionConflict, UniqueViolation, DocumentNotFound)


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
        holds it (it wrote first), or when a read or a write gets no answer and this process's time ran out: this
        process then does not hold it. A read or a write that gets no answer while its time lasts keeps it."""
        now = self._monotonic()
        if self._version is not None and now < self._until - (2 * self.seconds / 3):
            return True
        try:
            await self._store.ensure(LEASES)
            current = await self._store.get(LEASES, LEASE_ID)
        except Exception:  # noqa: BLE001 - no answer: no telling who holds it
            return self._kept()
        if current is None:
            version = 0
        elif self._mine(current):
            version = current.version  # a renewal, also after one whose reply was lost
        elif self._free(current):
            version = current.version
        else:
            self._lose()
            return False
        taking = self._version is None
        try:
            self._version = await self._store.put(
                LEASES,
                LEASE_ID,
                Partition.platform(),
                {"owner": self.owner, "seconds": self.seconds, "released": False},
                if_version=version,
            )
        except _TAKEN:  # another process wrote it first
            self._lose()
            return False
        except Exception:  # noqa: BLE001 - no answer: it may have been written
            return self._kept()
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
            await self._write_released(version)
        except _TAKEN:
            # A renewal whose reply was lost moved the version: the stored lease may still be this process's.
            try:
                current = await self._store.get(LEASES, LEASE_ID)
                if (
                    current is not None
                    and current.data.get("owner") == self.owner
                    and current.data.get("released") is not True
                ):
                    await self._write_released(current.version)
            except Exception as exc:  # noqa: BLE001 - another took it, or it expires anyway
                log.info("work lease: not released (%r): it expires", exc)
        except Exception as exc:  # noqa: BLE001 - it expires anyway
            log.info("work lease: not released (%r): it expires", exc)

    async def _write_released(self, version: int) -> None:
        await self._store.put(
            LEASES,
            LEASE_ID,
            Partition.platform(),
            {"owner": self.owner, "seconds": self.seconds, "released": True},
            if_version=version,
        )

    def forget(self) -> None:
        """Stops holding it without a write: it expires for the others."""
        self._lose()

    def _mine(self, current: Stored) -> bool:
        """Whether the stored lease is the one this process holds: its `owner`, not released, while this process
        holds a lease. Its version may be past the one this process knows, when a renewal's reply was lost."""
        return (
            self._version is not None
            and current.data.get("owner") == self.owner
            and current.data.get("released") is not True
        )

    def _kept(self) -> bool:
        """After a read or a write that got no answer: whether this process still holds the lease, by its own
        count. It loses it once its time is out."""
        if self.held:
            return True
        self._lose()
        return False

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
