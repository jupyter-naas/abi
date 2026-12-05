"""The work lease on SQLite and PostgreSQL: one holder at a time; a release or an expiry frees it. Each process counts
the expiry on its own clock: the clocks of two processes are never compared."""

import pytest

from naas_abi_core.services.work.host.lease import LEASE_ID, LEASES, WorkLease
from naas_abi_core.services.work.store.change_events import OutboxChangeEvents
from naas_abi_core.services.work.store.documents import NAMESPACE, WorkStore

pytestmark = pytest.mark.anyio


class Clock:
    """A process's monotonic clock."""

    def __init__(self, seconds: float = 0.0) -> None:
        self.seconds = seconds

    def __call__(self) -> float:
        return self.seconds


@pytest.fixture
def stores(document_root) -> tuple[WorkStore, WorkStore]:
    """Two processes' stores on one database."""
    return (
        WorkStore(document_root.for_namespace(NAMESPACE), OutboxChangeEvents()),
        WorkStore(document_root.for_namespace(NAMESPACE), OutboxChangeEvents()),
    )


def leases(stores, clock_a: Clock, clock_b: Clock) -> tuple[WorkLease, WorkLease]:
    return (
        WorkLease(stores[0], "a", 30.0, clock_a),
        WorkLease(stores[1], "b", 30.0, clock_b),
    )


async def test_one_process_holds_it_and_renews_it(stores):
    clock = Clock()
    a, b = leases(stores, clock, clock)

    assert await a.hold() and a.held and a.term == 1
    assert not await b.hold() and not b.held
    clock.seconds = 25.0  # renewed once a third is gone
    assert await a.hold()
    clock.seconds = 45.0  # within the renewed lease
    assert a.held and not await b.hold()
    assert a.term == 1  # a renewal is no new term


async def test_a_release_frees_it_at_once(stores):
    clock = Clock()
    a, b = leases(stores, clock, clock)
    await a.hold()

    await a.release()

    assert not a.held
    assert await b.hold()
    assert not await a.hold()


async def test_an_expiry_is_seen_on_the_observer_s_own_clock(stores):
    # The clocks of the two processes are far apart: only their own times count.
    clock_a, clock_b = Clock(1_000.0), Clock(-5_000.0)
    a, b = leases(stores, clock_a, clock_b)
    await a.hold()

    assert not await b.hold()  # b reads a's version first now
    clock_b.seconds += 29.0
    assert not await b.hold()  # not a full lease since that read
    clock_a.seconds += 31.0
    assert not a.held  # by its own count: it serves no more
    clock_b.seconds += 1.0
    assert await b.hold() and b.held
    assert not await a.hold()


async def test_a_lease_that_is_renewed_is_never_taken(stores):
    clock_a, clock_b = Clock(), Clock(7_000.0)
    a, b = leases(stores, clock_a, clock_b)
    await a.hold()
    for _ in range(6):
        assert not await b.hold()
        clock_a.seconds += 20.0
        clock_b.seconds += 20.0
        assert await a.hold()
    assert a.held and not await b.hold()


async def test_an_observer_counts_from_its_first_read_of_a_version(stores):
    clock_a, clock_b = Clock(), Clock()
    a, b = leases(stores, clock_a, clock_b)
    await a.hold()
    clock_a.seconds = clock_b.seconds = 20.0
    await a.hold()  # a new version

    assert not await b.hold()  # b first reads it now, at 20
    clock_b.seconds = 45.0
    assert not await b.hold()
    clock_a.seconds = clock_b.seconds = 50.0
    assert not a.held
    assert await b.hold()


async def test_a_write_of_a_stale_holder_is_refused(stores):
    clock = Clock()
    a, b = leases(stores, clock, clock)
    await a.hold()
    await b.hold()
    clock.seconds = 31.0
    await b.hold()

    # A's version is gone: its release changes nothing.
    await a.release()
    stored = await stores[0].get(LEASES, LEASE_ID)
    assert stored is not None and stored.data["owner"] == "b"
    assert b.held
    # b took it once: its first term.
    assert b.term == 1
