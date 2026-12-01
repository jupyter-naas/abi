"""The outbox relay, on SQLite and PostgreSQL storage, over the PythonQueue
bus and (with ``nats-server`` on PATH) the NATS JetStream bus."""

from __future__ import annotations

import os
import shutil
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import ExitStack
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from naas_abi_core.services.document.DocumentOutboxRelay import (
    LEASE_COLLECTION,
    LEASE_ID,
    LEASE_NAMESPACE,
    DocumentOutboxRelay,
)
from naas_abi_core.services.document.DocumentPort import (
    CollectionSpec,
    Event,
    OutboxEvent,
    Put,
    outbox_topic,
)

TASKS = CollectionSpec(name="tasks", partition_key="project")


@pytest.fixture(params=["sqlite", "postgresql"])
def storage(request, tmp_path) -> Iterator[Callable[[], object]]:
    """A factory of adapters on one database: each call is another process's."""
    opened: list = []
    if request.param == "sqlite":
        from naas_abi_core.services.document.adapters.secondary.DocumentSecondaryAdapterSQLite import (
            DocumentSecondaryAdapterSQLite,
        )

        def open_adapter():
            opened.append(DocumentSecondaryAdapterSQLite(str(tmp_path / "docs.sqlite")))
            return opened[-1]

        yield open_adapter
        for adapter in opened:
            adapter.close()
        return
    dsn = os.environ.get("DOCUMENT_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Set DOCUMENT_TEST_POSTGRES_DSN to run the PostgreSQL relay")
    import psycopg
    from naas_abi_core.services.document.adapters.secondary.DocumentSecondaryAdapterPostgreSQL import (
        DocumentSecondaryAdapterPostgreSQL,
    )
    from psycopg import sql

    schema = "document_test_" + uuid4().hex

    def open_postgresql():
        opened.append(DocumentSecondaryAdapterPostgreSQL(dsn, schema=schema))
        return opened[-1]

    yield open_postgresql
    for adapter in opened:
        adapter.close()
    with psycopg.connect(dsn) as connection:
        connection.execute(
            sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema))
        )


@pytest.fixture(params=["python_queue", "nats"])
def bus(request, tmp_path):
    with ExitStack() as stack:
        if request.param == "python_queue":
            from naas_abi_core.services.bus.adapters.secondary.PythonQueueAdapter import (
                PythonQueueAdapter,
            )

            yield PythonQueueAdapter(
                persistence_path=str(tmp_path / "bus.sqlite"),
                poll_interval_seconds=0.01,
            )
            return
        if shutil.which("nats-server") is None:
            pytest.skip("nats-server is not on PATH")
        from naas_abi_core.engine.nats_rpc_integration_test import nats_server
        from naas_abi_core.services.bus.adapters.secondary.NATSJetStreamAdapter import (
            NATSJetStreamAdapter,
        )

        url, _ = stack.enter_context(nats_server(tmp_path, 1024 * 1024))
        adapter = NATSJetStreamAdapter(url)
        stack.callback(adapter.close)
        yield adapter


class Received:
    """What subscribers of a namespace's outbox topic got."""

    def __init__(self) -> None:
        self.events: list[OutboxEvent] = []
        self.at: list[float] = []
        self._lock = threading.Lock()

    def __call__(self, payload: bytes) -> None:
        with self._lock:
            self.events.append(OutboxEvent.from_envelope(payload))
            self.at.append(time.monotonic())

    def wait(self, count: int, timeout: float = 10.0) -> list[OutboxEvent]:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and len(self.events) < count:
            time.sleep(0.01)
        return list(self.events)

    def by_partition(self) -> dict[str, list[int]]:
        result: dict[str, list[int]] = {}
        for event in self.events:
            result.setdefault(event.partition, []).append(event.seq)
        return result


@pytest.fixture
def subscribed(bus):
    received = Received()
    bus.subscribe(outbox_topic("module"), "#", received)
    time.sleep(0.3)  # the subscription is live
    return received


@pytest.fixture
def documents(storage):
    adapter = storage()
    adapter.ensure_collection("module", TASKS)
    return adapter


def run_until(relay, received: Received, count: int, timeout: float = 10.0):
    """Passes of ``relay`` until ``count`` events arrive (backoffs end)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and len(received.events) < count:
        relay.run_once()
        received.wait(count, timeout=0.1)
    return received.wait(count, timeout=1.0)


def write(adapter, partition: str, id: str, *events: Event) -> None:
    adapter.batch(
        "module", partition, [Put("tasks", id, {"project": partition})], events
    )


def test_publish_and_enqueue_events_reach_the_bus(documents, bus, subscribed):
    queued = Received()
    relay = DocumentOutboxRelay(documents, documents, bus, poll_interval=0.2)
    relay.start()
    try:
        bus.dequeue(outbox_topic("module", "enqueue"), "#", queued)
        write(
            documents,
            "a",
            "t1",
            Event("task.created", {"id": "t1"}),
            Event("task.wake", {"id": "t1"}, "enqueue"),
        )
        [published] = subscribed.wait(1)
        [enqueued] = queued.wait(1)
    finally:
        relay.stop()
    assert (published.type, published.seq, published.payload) == (
        "task.created",
        1,
        {"id": "t1"},
    )
    assert (enqueued.type, enqueued.seq, enqueued.delivery) == (
        "task.wake",
        2,
        "enqueue",
    )
    assert (published.namespace, published.partition) == ("module", "a")
    assert documents.outbox_events("module", "a", 10) == []


def test_events_reach_the_bus_within_two_seconds_of_the_commit(
    storage, documents, bus, subscribed
):
    relay = DocumentOutboxRelay(documents, documents, bus)  # polls each second
    relay.start()
    try:
        started = time.monotonic()
        write(documents, "a", "local", Event("local"))  # wakes the relay
        subscribed.wait(1)
        local = subscribed.at[0] - started
        other_process = storage()  # its commits do not wake this relay
        started = time.monotonic()
        write(other_process, "a", "remote", Event("remote"))
        subscribed.wait(2)
        remote = subscribed.at[1] - started
    finally:
        relay.stop()
    assert [e.type for e in subscribed.events] == ["local", "remote"]
    assert local < 2.0 and remote < 2.0, (local, remote)


def test_events_are_sent_in_order_per_partition(storage, documents, bus, subscribed):
    peer = storage()
    relay = DocumentOutboxRelay(documents, documents, bus, poll_interval=0.1)
    relay.start()
    try:

        def writer(adapter, partition):
            for index in range(15):
                write(adapter, partition, f"{partition}{index}", Event("e"), Event("e"))

        threads = [
            threading.Thread(target=writer, args=(adapter, partition))
            for adapter, partition in ((documents, "a"), (peer, "a"), (documents, "b"))
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        subscribed.wait(90)
    finally:
        relay.stop()
    assert subscribed.by_partition() == {
        "a": list(range(1, 61)),
        "b": list(range(1, 31)),
    }


class CrashBeforeDelete(BaseException):
    """The process dies: not an error the relay handles."""


def test_a_crash_between_a_send_and_its_delete_sends_the_event_again(
    documents, bus, subscribed
):
    write(documents, "a", "t1", Event("once"))
    crashing = DocumentOutboxRelay(documents, documents, bus, owner="first")
    delete = documents.delete_outbox_events
    documents.delete_outbox_events = lambda *args: (_ for _ in ()).throw(
        CrashBeforeDelete()
    )
    try:
        with pytest.raises(CrashBeforeDelete):
            crashing.run_once()
    finally:
        documents.delete_outbox_events = delete
    subscribed.wait(1)
    # The process ended without giving the lease up: it expires.
    lease = documents.get(LEASE_NAMESPACE, LEASE_COLLECTION, LEASE_ID)
    documents.put(
        LEASE_NAMESPACE,
        LEASE_COLLECTION,
        LEASE_ID,
        {**lease.data, "expires_at": lease.data["expires_at"].replace(year=2000)},
        lease.version,
    )
    successor = DocumentOutboxRelay(documents, documents, bus, owner="second")
    successor.run_once()
    events = subscribed.wait(2)
    assert [(e.type, e.seq) for e in events] == [("once", 1), ("once", 1)]
    assert documents.outbox_events("module", "a", 10) == []


def test_with_two_relays_only_one_works(storage, documents, bus, subscribed):
    first = DocumentOutboxRelay(documents, documents, bus, owner="first")
    other = storage()
    second = DocumentOutboxRelay(other, other, bus, owner="second")
    write(documents, "a", "t1", Event("e1"))
    assert first.run_once() is False and first.holds_lease
    write(documents, "a", "t2", Event("e2"))
    assert second.run_once() is False and not second.holds_lease
    assert documents.outbox_events("module", "a", 10)[0].type == "e2"
    first.stop()  # gives the lease up
    second.run_once()
    assert second.holds_lease
    assert [e.type for e in subscribed.wait(2)] == ["e1", "e2"]
    lease = documents.get(LEASE_NAMESPACE, LEASE_COLLECTION, LEASE_ID)
    assert lease.data["owner"] == "second"


class FlakyBus:
    """Fails the sends of one partition while ``failing`` is set."""

    def __init__(self, bus, routing_key: str) -> None:
        self.bus, self.routing_key, self.failing = bus, routing_key, True
        self.attempts = 0

    def publish(self, topic, routing_key, payload):
        if routing_key == self.routing_key:
            self.attempts += 1
        if self.failing and routing_key == self.routing_key:
            raise ConnectionError("bus unavailable")
        self.bus.publish(topic, routing_key, payload)

    def enqueue(self, topic, routing_key, payload):
        self.bus.enqueue(topic, routing_key, payload)


def test_a_failed_send_keeps_the_order_and_is_tried_again(documents, bus, subscribed):
    flaky = FlakyBus(bus, "a")
    relay = DocumentOutboxRelay(documents, documents, flaky, poll_interval=1.0)
    for index in range(3):
        write(documents, "a", f"a{index}", Event(f"a{index}"))
    write(documents, "b", "b0", Event("b0"))
    relay.run_once()
    # Partition b goes on; partition a waits, with its events kept.
    assert [e.type for e in subscribed.wait(1)] == ["b0"]
    assert [e.seq for e in documents.outbox_events("module", "a", 10)] == [1, 2, 3]
    assert flaky.attempts == 1  # its first event only: the others wait behind it
    relay.run_once()  # within the 1-second backoff: not tried
    assert flaky.attempts == 1
    flaky.failing = False
    events = run_until(relay, subscribed, 4)
    assert [e.type for e in events] == ["b0", "a0", "a1", "a2"]
    assert subscribed.by_partition()["a"] == [1, 2, 3]


class FailingOutbox:
    """The adapter's outbox, with the reads or deletes of some partitions failing."""

    def __init__(self, outbox, *, read=(), delete=()) -> None:
        self.outbox, self.read, self.delete = outbox, set(read), set(delete)

    def __getattr__(self, name):
        return getattr(self.outbox, name)

    def outbox_events(self, namespace, partition, limit):
        if partition in self.read:
            raise ValueError("a row that does not decode")
        return self.outbox.outbox_events(namespace, partition, limit)

    def delete_outbox_events(self, namespace, partition, through_seq):
        if partition in self.delete:
            raise ConnectionError("storage unavailable")
        self.outbox.delete_outbox_events(namespace, partition, through_seq)


def test_a_partition_whose_read_or_delete_fails_waits_while_the_others_go_on(
    documents, bus, subscribed
):
    failing = FailingOutbox(documents, read={"a"}, delete={"b"})
    relay = DocumentOutboxRelay(failing, documents, bus, poll_interval=0.1)
    for partition in ("a", "b", "c"):
        write(documents, partition, f"{partition}0", Event(partition))
    relay.run_once()
    assert sorted(e.type for e in subscribed.wait(2)) == ["b", "c"]
    # a was not read and b not deleted: both wait, with their events kept.
    assert set(relay._backoff) == {("module", "a"), ("module", "b")}
    assert [e.seq for e in documents.outbox_events("module", "a", 10)] == [1]
    assert [e.seq for e in documents.outbox_events("module", "b", 10)] == [1]
    assert documents.outbox_events("module", "c", 10) == []
    failing.read.clear()
    failing.delete.clear()
    events = run_until(relay, subscribed, 4)
    # b is sent again (at least once), a for the first time.
    assert sorted((e.partition, e.seq) for e in events) == [
        ("a", 1),
        ("b", 1),
        ("b", 1),
        ("c", 1),
    ]
    assert relay._backoff == {}


def test_partitions_in_backoff_never_hide_the_others(
    documents, bus, subscribed, monkeypatch
):
    from naas_abi_core.services.document import DocumentOutboxRelay as module

    monkeypatch.setattr(module, "PARTITIONS_PER_PASS", 2)
    failing = FailingOutbox(documents, read={"a", "b", "c"})
    relay = DocumentOutboxRelay(failing, documents, bus, poll_interval=5.0)
    for partition in ("a", "b", "c", "z"):
        write(documents, partition, f"{partition}0", Event(partition))
    relay.run_once()
    write(documents, "z", "z1", Event("z"))
    relay.run_once()  # a, b and c are in backoff: they fill the first page
    assert [(e.partition, e.seq) for e in subscribed.wait(2)] == [("z", 1), ("z", 2)]


class BlockingBus:
    """A bus whose sends wait until ``release`` is set."""

    def __init__(self, bus) -> None:
        self.bus = bus
        self.sending = threading.Event()
        self.release = threading.Event()

    def publish(self, topic, routing_key, payload):
        self.sending.set()
        self.release.wait(10)
        self.bus.publish(topic, routing_key, payload)

    def enqueue(self, topic, routing_key, payload):
        self.bus.enqueue(topic, routing_key, payload)


def test_stop_keeps_the_lease_while_a_send_still_runs(
    storage, documents, bus, subscribed
):
    blocking = BlockingBus(bus)
    first = DocumentOutboxRelay(documents, documents, blocking, owner="first")
    other = storage()
    second = DocumentOutboxRelay(other, other, bus, owner="second")
    first.start()
    write(documents, "a", "t1", Event("e1"), Event("e2"))
    assert blocking.sending.wait(5)
    first.stop(timeout=0.2)  # the send is still blocked
    lease = documents.get(LEASE_NAMESPACE, LEASE_COLLECTION, LEASE_ID)
    assert lease.data["owner"] == "first"
    assert second.run_once() is False and not second.holds_lease
    blocking.release.set()  # the send ends; the thread stops and gives the lease up
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        lease = documents.get(LEASE_NAMESPACE, LEASE_COLLECTION, LEASE_ID)
        if lease.data["expires_at"] <= datetime.now(UTC):
            break
        time.sleep(0.02)
    second.run_once()
    assert second.holds_lease
    events = subscribed.wait(2)
    # e1 once (the stopping relay sent it, then deleted it), then e2.
    assert [(e.type, e.seq) for e in events] == [("e1", 1), ("e2", 2)]


def test_a_stopped_relay_leaves_no_listener(documents, bus):
    for _ in range(2):
        relay = DocumentOutboxRelay(documents, documents, bus)
        relay.start()
        assert documents._outbox_listeners == [relay.wake]
        relay.stop()
        assert documents._outbox_listeners == []
