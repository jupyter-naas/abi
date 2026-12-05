"""The work lease on SQLite and PostgreSQL: one holder at a time; a release or an expiry frees it."""

from datetime import UTC, datetime, timedelta

import pytest

from naas_abi_core.services.work.host.lease import LEASE_ID, LEASES, WorkLease
from naas_abi_core.services.work.store.change_events import OutboxChangeEvents
from naas_abi_core.services.work.store.documents import NAMESPACE, WorkStore

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


class Clocks:
    """A wall clock and a monotonic clock that move together."""

    def __init__(self) -> None:
        self.seconds = 0.0

    def wall(self) -> datetime:
        return T0 + timedelta(seconds=self.seconds)

    def monotonic(self) -> float:
        return self.seconds


@pytest.fixture
def stores(document_root) -> tuple[WorkStore, WorkStore]:
    """Two processes' stores on one database."""
    return (
        WorkStore(document_root.for_namespace(NAMESPACE), OutboxChangeEvents()),
        WorkStore(document_root.for_namespace(NAMESPACE), OutboxChangeEvents()),
    )


def leases(stores, clocks: Clocks) -> tuple[WorkLease, WorkLease]:
    return tuple(  # type: ignore[return-value]
        WorkLease(store, owner, 30.0, clocks.wall, clocks.monotonic)
        for store, owner in zip(stores, ("a", "b"))
    )


async def test_one_process_holds_it_and_renews_it(stores):
    clocks = Clocks()
    a, b = leases(stores, clocks)

    assert await a.hold() and a.held
    assert not await b.hold() and not b.held
    clocks.seconds = 25.0  # renewed once a third is gone
    assert await a.hold()
    clocks.seconds = 45.0  # within the renewed lease
    assert a.held and not await b.hold()


async def test_a_release_frees_it_at_once(stores):
    clocks = Clocks()
    a, b = leases(stores, clocks)
    await a.hold()

    await a.release()

    assert not a.held
    assert await b.hold()
    assert not await a.hold()


async def test_an_expired_lease_is_taken_and_its_old_holder_stops(stores):
    clocks = Clocks()
    a, b = leases(stores, clocks)
    await a.hold()

    clocks.seconds = 31.0
    assert not a.held  # by its own count: it serves no more
    assert await b.hold()
    assert not await a.hold()


async def test_a_write_of_a_stale_holder_is_refused(stores):
    clocks = Clocks()
    a, b = leases(stores, clocks)
    await a.hold()
    clocks.seconds = 31.0
    await b.hold()

    # A's version is gone: its release changes nothing.
    await a.release()
    stored = await stores[0].get(LEASES, LEASE_ID)
    assert stored is not None and stored.data["owner"] == "b"
    assert b.held
