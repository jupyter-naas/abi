"""What several API processes need to behave as one (#1795, ADR
``20261204_nexus_multi_process_state``).

Three ports, each with a process-local adapter (one process, tests, SQLite) and a
shared one:

* ``BroadcastPort``: a small message fanned out to every process (the engine's bus,
  core NATS pub/sub; ``LocalBroadcast`` in one process). What
  ``invalidation.CacheInvalidation`` and the Socket.IO manager send on.
* ``SlotsPort``: a limit held across processes, as leases that lapse (the engine's
  key-value service; ``MemorySlots`` in one process).
* ``JobClaimsPort``: a job run by one process per period (``nexus_job_claims`` in
  Nexus's database; ``MemoryJobClaims`` in one process).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass

Handler = Callable[[bytes], None]


class BroadcastPort(ABC):
    """At-most-once fan-out of small messages to every process, this one included.

    A message published while a process is not subscribed (starting, the broker
    restarting) is lost for it: what is sent must be safe to lose (each cache keeps a
    TTL as its fallback bound). Handlers may run on any thread.
    """

    @abstractmethod
    def publish(self, channel: str, payload: bytes) -> None:
        """Send ``payload`` to every subscriber of ``channel``. May block on the
        broker: an event loop hands it to a thread."""

    @abstractmethod
    def subscribe(self, channel: str, handler: Handler) -> None:
        """Call ``handler(payload)`` for each message on ``channel`` from now on."""

    @abstractmethod
    def close(self) -> None:
        """Stop delivering to this process's handlers."""


@dataclass(frozen=True)
class Lease:
    """One slot of ``pool`` held until released or until its TTL lapses."""

    pool: str
    slot: int
    token: str


class SlotsPort(ABC):
    """Counted slots shared by every process: at most ``size`` leases of a pool at once.

    A lease lapses after its TTL unless renewed, so the slots of a process that died
    come back on their own.
    """

    @abstractmethod
    def acquire(self, pool: str, size: int, ttl_seconds: int) -> Lease | None:
        """A free slot of ``pool``, or None when ``size`` are held."""

    @abstractmethod
    def renew(self, lease: Lease, ttl_seconds: int) -> bool:
        """Keep ``lease`` for ``ttl_seconds`` more; False when it lapsed already."""

    @abstractmethod
    def release(self, lease: Lease) -> None:
        """Give ``lease`` back (a lapsed or released one is ignored)."""

    @abstractmethod
    def held(self, pool: str, size: int) -> int:
        """How many slots of ``pool`` (of ``size``) are held now."""


class JobClaimsPort(ABC):
    """Which process runs a job: the one whose claim lands, once per period."""

    @abstractmethod
    async def claim(self, name: str, every_seconds: float) -> bool:
        """True for the one caller that finds ``name`` never ran, or last claimed at
        least ``every_seconds`` ago; it is claimed now. False for every other."""


__all__ = [
    "BroadcastPort",
    "Handler",
    "JobClaimsPort",
    "Lease",
    "SlotsPort",
]
