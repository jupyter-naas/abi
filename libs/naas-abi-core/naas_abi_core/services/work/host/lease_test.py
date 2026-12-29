"""The work lease on SQLite and PostgreSQL: one holder at a time; a release or an expiry frees it. Each process counts
the expiry on its own clock: the clocks of two processes are never compared."""

from typing import Any

import pytest

from naas_abi_core.services.document.DocumentPort import DocumentStorageError
from naas_abi_core.services.work.host.lease import LEASE_ID, LEASES, WorkLease
from naas_abi_core.services.work.store.change_events import OutboxChangeEvents
from naas_abi_core.services.work.store.documents import NAMESPACE, WorkStore

pytestmark = [pytest.mark.anyio, pytest.mark.alone]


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


class NoAnswer:
    """A process's store whose next call gets no answer: a `put` that commits but whose reply is lost
    (`lose_reply`), or a read that fails before it reaches the database (`fail_read`)."""

    def __init__(self, store: WorkStore) -> None:
        self._store = store
        self.lose_reply = False
        self.fail_read = False

    async def put(self, *args: Any, **kwargs: Any) -> int:
        version = await self._store.put(*args, **kwargs)
        if self.lose_reply:
            self.lose_reply = False
            raise DocumentStorageError("the connection dropped before the reply")
        return version

    async def get(self, *args: Any, **kwargs: Any) -> Any:
        if self.fail_read:
            self.fail_read = False
            raise DocumentStorageError("the database did not answer")
        return await self._store.get(*args, **kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._store, name)


async def test_a_renewal_whose_reply_is_lost_keeps_the_lease(stores):
    """The renewal was written, but its reply did not come: the holder keeps the lease while its time lasts, and its
    next renewal finds the stored lease its own by its owner, at the version it never heard of."""
    clock = Clock()
    flaky = NoAnswer(stores[0])
    a = WorkLease(flaky, "a", 30.0, clock)  # type: ignore[arg-type]
    b = WorkLease(stores[1], "b", 30.0, clock)
    assert await a.hold()

    clock.seconds = 25.0
    flaky.lose_reply = True
    assert await a.hold() and a.held  # no answer: kept while its time lasts
    clock.seconds = 26.0
    assert await a.hold() and a.held  # its own, renewed at the stored version
    stored = await stores[0].get(LEASES, LEASE_ID)
    assert stored is not None and stored.data["owner"] == "a"
    clock.seconds = 50.0  # past the first lease: the renewal at 26 counts
    assert a.held and not await b.hold()
    assert a.term == 1


async def test_a_release_after_a_lost_reply_frees_it(stores):
    clock = Clock()
    flaky = NoAnswer(stores[0])
    a = WorkLease(flaky, "a", 30.0, clock)  # type: ignore[arg-type]
    b = WorkLease(stores[1], "b", 30.0, clock)
    assert await a.hold()
    clock.seconds = 25.0
    flaky.lose_reply = True
    assert await a.hold()

    await a.release()

    assert await b.hold()


async def test_a_read_that_gets_no_answer_keeps_the_lease_while_its_time_lasts(stores):
    clock = Clock()
    flaky = NoAnswer(stores[0])
    a = WorkLease(flaky, "a", 30.0, clock)  # type: ignore[arg-type]
    assert await a.hold()

    clock.seconds = 25.0
    flaky.fail_read = True
    assert await a.hold() and a.held
    clock.seconds = 27.0
    assert await a.hold() and a.held  # renewed once the database answers
    clock.seconds = 56.0
    assert a.held

    # With no answer once its time is out, it holds it no more.
    flaky.fail_read = True
    clock.seconds = 58.0
    assert not await a.hold() and not a.held


async def test_a_holder_whose_reply_was_lost_loses_it_to_a_process_that_took_it(stores):
    clock = Clock()
    flaky = NoAnswer(stores[0])
    a = WorkLease(flaky, "a", 30.0, clock)  # type: ignore[arg-type]
    b = WorkLease(stores[1], "b", 30.0, clock)
    assert await a.hold()
    clock.seconds = 25.0
    flaky.lose_reply = True
    assert await a.hold()
    assert not await b.hold()  # b first reads the version a wrote at 25

    clock.seconds = 56.0  # a's time is out on its own count, and b counted a full lease since its read
    assert not a.held
    assert await b.hold()
    assert not await a.hold() and not a.held
