"""This API process's coordination with the others (#1795).

Until ``start_coordination`` runs (the lifespan), every port is process-local:
``LocalBroadcast``, ``MemorySlots``, ``MemoryJobClaims``. A test or a script that
never starts the lifespan behaves as one process, as before. At start:

* the broadcast is the engine's bus when it has one (``BusBroadcast``), and
  ``INVALIDATION`` and the Socket.IO manager move onto it;
* the slots are the engine's key-value store when it has one (``KeyValueSlots``);
* the job claims are Nexus's database (``SqlJobClaims``), PostgreSQL or SQLite.

``use_coordination`` installs others for a block (tests).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.coordination.adapters.secondary.local_broadcast import (  # noqa: E501
    LocalBroadcast,
)
from naas_abi.apps.nexus.apps.api.app.services.coordination.adapters.secondary.memory_job_claims import (  # noqa: E501
    MemoryJobClaims,
)
from naas_abi.apps.nexus.apps.api.app.services.coordination.adapters.secondary.memory_slots import (  # noqa: E501
    MemorySlots,
)
from naas_abi.apps.nexus.apps.api.app.services.coordination.invalidation import (
    CacheInvalidation,
)
from naas_abi.apps.nexus.apps.api.app.services.coordination.port import (
    BroadcastPort,
    JobClaimsPort,
    SlotsPort,
)
from naas_abi_core import logger

# The caches of this process that every process drops together.
INVALIDATION = CacheInvalidation()

_broadcast: BroadcastPort = LocalBroadcast()
_slots: SlotsPort = MemorySlots()
_claims: JobClaimsPort = MemoryJobClaims()
_started = False


def broadcast() -> BroadcastPort:
    return _broadcast


def slots() -> SlotsPort:
    return _slots


def job_claims() -> JobClaimsPort:
    return _claims


def shared() -> bool:
    """Whether this process coordinates with others (a bus is attached)."""
    return not isinstance(_broadcast, LocalBroadcast)


def _engine_services() -> Any | None:
    try:
        from naas_abi import ABIModule

        return ABIModule.get_instance().engine.services
    except Exception:  # noqa: BLE001 - Nexus alone (a test): one process
        return None


def start_coordination(engine_services: Any | None = None, database: Any | None = None) -> None:
    """Wire the shared adapters the engine and the database offer."""
    global _broadcast, _slots, _claims, _started
    if _started:
        return
    from naas_abi.apps.nexus.apps.api.app.services.coordination.adapters.secondary.bus_broadcast import (  # noqa: E501
        BusBroadcast,
    )
    from naas_abi.apps.nexus.apps.api.app.services.coordination.adapters.secondary.kv_slots import (  # noqa: E501
        KeyValueSlots,
    )
    from naas_abi.apps.nexus.apps.api.app.services.coordination.adapters.secondary.sql_job_claims import (  # noqa: E501
        SqlJobClaims,
    )

    services = engine_services if engine_services is not None else _engine_services()
    if services is not None and _available(services, "bus"):
        _broadcast = BusBroadcast(services.bus)
        INVALIDATION.attach(_broadcast)
    else:
        logger.info("Coordination: no bus, caches are invalidated in this process only")
    if services is not None and _available(services, "kv"):
        _slots = KeyValueSlots(services.kv.adapter)
    else:
        logger.info("Coordination: no key-value store, limits hold in this process only")
    if database is None:
        from naas_abi.apps.nexus.apps.api.app.core import database as nexus_database

        database = nexus_database
    _claims = SqlJobClaims(lambda: database.async_engine)
    _started = True


def stop_coordination() -> None:
    global _broadcast, _slots, _claims, _started
    previous = _broadcast
    INVALIDATION.detach()
    _broadcast, _slots, _claims = LocalBroadcast(), MemorySlots(), MemoryJobClaims()
    _started = False
    try:
        previous.close()
    except Exception as exc:  # noqa: BLE001 - stopping
        logger.warning(f"Coordination: closing the broadcast failed: {exc!r}")


def _available(services: Any, name: str) -> bool:
    check = getattr(services, f"{name}_available", None)
    try:
        return bool(check()) if callable(check) else False
    except Exception:  # noqa: BLE001 - not wired: not available
        return False


@contextmanager
def use_coordination(
    *,
    broadcast: BroadcastPort | None = None,
    slots: SlotsPort | None = None,
    job_claims: JobClaimsPort | None = None,
) -> Iterator[None]:
    """Install these ports for a block (tests); the others stay."""
    global _broadcast, _slots, _claims
    previous = (_broadcast, _slots, _claims)
    _broadcast = broadcast or _broadcast
    _slots = slots or _slots
    _claims = job_claims or _claims
    if broadcast is not None:
        INVALIDATION.attach(broadcast)
    try:
        yield
    finally:
        _broadcast, _slots, _claims = previous
        if broadcast is not None:
            INVALIDATION.attach(previous[0])


__all__ = [
    "INVALIDATION",
    "broadcast",
    "job_claims",
    "shared",
    "slots",
    "start_coordination",
    "stop_coordination",
    "use_coordination",
]
