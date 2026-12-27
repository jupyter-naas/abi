import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest
from naas_abi_core.services.activity_log.ActivityLogPort import (
    ActivityEvent,
    ActivityLogQuery,
    aggregated_events,
)
from naas_abi_core.services.activity_log.ActivityLogService import ActivityLogService
from naas_abi_core.services.activity_log.adapters.secondary.ActivityLogDocumentAdapter import (
    ACTORS,
    EVENTS,
    NAMESPACE,
    NEWEST_SEQ,
    ActivityLogDocumentAdapter,
)
from naas_abi_core.services.activity_log.tests.activity_log__secondary_adapter__generic_test import (
    GenericActivityLogSecondaryAdapterTest,
)
from naas_abi_core.services.document.adapters.secondary.DocumentSecondaryAdapterSQLite import (
    DocumentSecondaryAdapterSQLite,
)
from naas_abi_core.services.document.DocumentPort import DocumentStorageError
from naas_abi_core.services.document.DocumentService import DocumentService
from naas_abi_core.utils.aggregation import Grouping, Key


def _postgres_root():
    dsn = os.environ.get("DOCUMENT_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Set DOCUMENT_TEST_POSTGRES_DSN to run on PostgreSQL documents")
    from naas_abi_core.services.document.adapters.secondary.DocumentSecondaryAdapterPostgreSQL import (
        DocumentSecondaryAdapterPostgreSQL,
    )

    adapter = DocumentSecondaryAdapterPostgreSQL(
        dsn=dsn, schema="activity_log_test_" + uuid4().hex
    )
    return DocumentService._for_engine(adapter), adapter


@pytest.fixture(params=["sqlite", "postgresql"])
def root(request, tmp_path):
    """The engine's document root, as ``wire_services`` hands it over."""
    if request.param == "sqlite":
        adapter = DocumentSecondaryAdapterSQLite(str(tmp_path / "documents.sqlite"))
        root = DocumentService._for_engine(adapter)
    else:
        root, adapter = _postgres_root()
    yield root
    adapter.close()


def wired(root) -> ActivityLogDocumentAdapter:
    adapter = ActivityLogDocumentAdapter()
    adapter.wire_services(SimpleNamespace(document=root))
    return adapter


class TestActivityLogDocumentAdapter(GenericActivityLogSecondaryAdapterTest):
    @pytest.fixture
    def adapter_class(self):
        return ActivityLogDocumentAdapter

    @pytest.fixture
    def adapter(self, root):
        adapter = wired(root)
        yield adapter
        adapter.shutdown()


def test_events_live_in_the_activity_log_namespace(root):
    adapter = wired(root)
    adapter.record(ActivityEvent(actor_id="user:a", event_type="x"))

    assert NAMESPACE in root.namespaces()


def test_a_restarted_engine_continues_each_actor_s_numbering(root):
    actor = f"user:{uuid4()}"
    first = wired(root)
    for _ in range(3):
        first.record(ActivityEvent(actor_id=actor, event_type="x"))

    second = wired(root)
    second.record(ActivityEvent(actor_id=actor, event_type="y"))

    assert [e.seq for e in second.query(actor)] == [1, 2, 3, 4]
    assert actor in second.list_actors()


def test_two_engines_recording_for_one_actor_lose_nothing(root):
    # As during a handover, when both engines briefly serve.
    actor = f"user:{uuid4()}"
    engines = [wired(root), wired(root)]

    def record(i: int) -> None:
        engines[i % 2].record(
            ActivityEvent(actor_id=actor, event_type="x", attributes={"i": i})
        )

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(record, range(40)))

    events = engines[0].query(actor)
    assert sorted(e.attributes["i"] for e in events) == list(range(40))
    assert [e.seq for e in events] == list(range(1, 41))


def test_naive_timestamps_are_read_as_utc(root):
    adapter = wired(root)
    actor = f"user:{uuid4()}"
    adapter.record(
        ActivityEvent(
            actor_id=actor,
            event_type="x",
            timestamp=datetime(2026, 1, 2, 3, 4, 5),
        )
    )

    (event,) = adapter.query(actor)
    assert event.timestamp.isoformat() == "2026-01-02T03:04:05+00:00"


def test_an_unwired_adapter_says_so():
    with pytest.raises(RuntimeError, match="not wired"):
        ActivityLogDocumentAdapter().query("user:a")


def test_the_service_wires_its_adapter(root):
    adapter = ActivityLogDocumentAdapter()
    service = ActivityLogService(adapter)

    service.set_services(
        SimpleNamespace(document=root, iam_available=lambda: False)  # type: ignore[arg-type]
    )
    service.record(ActivityEvent(actor_id="user:a", event_type="x"))

    assert len(service.query("user:a")) == 1


# --- Newest seq read by key (#1677) -------------------------------------------


class SpyDocuments:
    """The engine's document adapter, counting ``find`` on events, ``put`` and
    ``put_batch`` (with their writes), and running ``before_batch`` once,
    just before the next batch is stored (to interleave another writer)."""

    def __init__(self, inner):
        self._inner = inner
        self.event_finds = 0
        self.puts = 0
        self.batches: list[list] = []
        self.before_batch = None

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def find(self, namespace, collection, *args, **kwargs):
        if collection == EVENTS:
            self.event_finds += 1
        return self._inner.find(namespace, collection, *args, **kwargs)

    def put(self, namespace, collection, id, data, if_version):
        self.puts += 1
        return self._inner.put(namespace, collection, id, data, if_version)

    def put_batch(self, namespace, writes):
        if self.before_batch is not None:
            hook, self.before_batch = self.before_batch, None
            hook()
        self.batches.append(list(writes))
        return self._inner.put_batch(namespace, writes)

    def actor_writes(self) -> int:
        return sum(w.collection == ACTORS for batch in self.batches for w in batch)


def spied(root) -> tuple[ActivityLogDocumentAdapter, SpyDocuments]:
    spy = SpyDocuments(root.adapter)
    return wired(DocumentService._for_engine(spy)), spy  # type: ignore[arg-type]


def log_of(root) -> DocumentService:
    return root.for_namespace(NAMESPACE)


def record(adapter, actor: str, i: int) -> None:
    adapter.record(ActivityEvent(actor_id=actor, event_type="x", attributes={"i": i}))


def test_an_actor_s_document_keeps_its_newest_seq(root):
    actor = f"user:{uuid4()}"
    adapter = wired(root)
    for i in range(3):
        record(adapter, actor, i)

    assert log_of(root).get(ACTORS, actor).data == {
        "actor_id": actor,
        NEWEST_SEQ: 3,
    }


def test_recording_never_scans_events(root):
    actor = f"user:{uuid4()}"
    record(wired(root), actor, 0)

    # A new engine (an actor it has not seen), then the steady state.
    adapter, spy = spied(root)
    for i in range(1, 6):
        record(adapter, actor, i)

    assert spy.event_finds == 0
    assert [e.seq for e in adapter.query(actor)] == [1, 2, 3, 4, 5, 6]


def test_an_actor_document_without_the_newest_seq_falls_back_once(root):
    # Written before #1677: the actor document holds only its id.
    actor = f"user:{uuid4()}"
    log = log_of(root)
    record(wired(root), actor, 0)
    record(wired(root), actor, 1)
    current = log.get(ACTORS, actor)
    log.put(ACTORS, actor, {"actor_id": actor}, if_version=current.version)

    first, first_spy = spied(root)
    record(first, actor, 2)
    second, second_spy = spied(root)
    record(second, actor, 3)

    assert first_spy.event_finds == 1
    assert second_spy.event_finds == 0
    assert log.get(ACTORS, actor).data[NEWEST_SEQ] == 4
    assert [e.attributes["i"] for e in first.query(actor)] == [0, 1, 2, 3]


def test_events_stored_past_the_actor_document_are_skipped_by_key(root):
    # Another writer stored events 2 and 3 but stopped before the actor document.
    actor = f"user:{uuid4()}"
    record(wired(root), actor, 0)
    log = log_of(root)
    for seq in (2, 3):
        log.put(
            EVENTS,
            f"{actor}#{seq:020d}",
            {
                "actor_id": actor,
                "event_type": "x",
                "timestamp": datetime.now(UTC),
                "seq": seq,
                "attributes": {},
            },
            if_version=0,
        )

    adapter, spy = spied(root)
    record(adapter, actor, 4)

    assert spy.event_finds == 0
    assert [e.seq for e in adapter.query(actor)] == [1, 2, 3, 4]
    assert log.get(ACTORS, actor).data[NEWEST_SEQ] == 4


def test_a_writer_before_a_batch_commits_takes_no_seq_of_it(root):
    # Engine B records twice just before A's batch commits: A's batch
    # conflicts, stores nothing, catches up by key and takes the next seqs.
    actor = f"user:{uuid4()}"
    a, a_spy = spied(root)
    b, b_spy = spied(root)
    record(a, actor, 0)  # seq 1; both engines know the actor below
    record(b, actor, 1)  # seq 2

    def b_records() -> None:
        record(b, actor, 10)
        record(b, actor, 11)

    a_spy.before_batch = b_records
    record(a, actor, 2)  # A remembers 1: conflicts, then takes 5
    record(b, actor, 12)  # B remembers 4: conflicts, then takes 6

    assert a_spy.event_finds == b_spy.event_finds == 0
    assert a_spy.puts == b_spy.puts == 0
    events = a.query(actor)
    assert [e.seq for e in events] == [1, 2, 3, 4, 5, 6]
    assert [e.attributes["i"] for e in events] == [0, 1, 10, 11, 2, 12]
    assert log_of(root).get(ACTORS, actor).data[NEWEST_SEQ] == 6


def test_an_older_writer_never_moves_the_actor_document_back(root):
    # B stores event 1 and moves the actor document just before A's batch
    # commits: A's compare-and-set fails, and A ends at 2, never back at 1.
    actor = f"user:{uuid4()}"
    a, a_spy = spied(root)
    b = wired(root)
    a_spy.before_batch = lambda: record(b, actor, 1)

    record(a, actor, 0)

    assert log_of(root).get(ACTORS, actor).data[NEWEST_SEQ] == 2
    assert [e.attributes["i"] for e in a.query(actor)] == [1, 0]


def test_a_writer_waits_a_random_time_after_a_conflict(root, monkeypatch):
    # The writer that won keeps its version and writes again at once; the one
    # that lost reads again first. Without a pause it can lose every attempt.
    from naas_abi_core.services.activity_log.adapters.secondary import (
        ActivityLogDocumentAdapter as module,
    )

    pauses: list[float] = []
    monkeypatch.setattr(module, "_sleep", pauses.append)
    actor = f"user:{uuid4()}"
    a, a_spy = spied(root)
    b = wired(root)
    record(a, actor, 0)  # no conflict: no pause
    assert pauses == []

    a_spy.before_batch = lambda: record(b, actor, 1)
    record(a, actor, 2)

    assert len(pauses) == 1
    assert 0 <= pauses[0] <= module.CONFLICT_PAUSE_FIRST
    assert [e.attributes["i"] for e in a.query(actor)] == [0, 1, 2]


def test_the_pause_after_a_conflict_doubles_up_to_its_cap(monkeypatch):
    from naas_abi_core.services.activity_log.adapters.secondary import (
        ActivityLogDocumentAdapter as module,
    )

    monkeypatch.setattr(module.random, "uniform", lambda low, high: high)
    pauses: list[float] = []
    monkeypatch.setattr(module, "_sleep", pauses.append)

    for attempt in range(module.MAX_ATTEMPTS):
        module._pause_after_conflict(attempt)

    first = module.CONFLICT_PAUSE_FIRST
    assert pauses[:3] == [first, 2 * first, 4 * first]
    assert max(pauses) == module.CONFLICT_PAUSE_MAX
    assert sum(pauses) < 2.0  # a writer gives up within two seconds


def test_many_writers_on_one_actor_converge(root):
    actor = f"user:{uuid4()}"
    engines = [wired(root) for _ in range(4)]

    def write(i: int) -> None:
        record(engines[i % 4], actor, i)

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(write, range(80)))

    events = engines[0].query(actor)
    assert [e.seq for e in events] == list(range(1, 81))
    assert sorted(e.attributes["i"] for e in events) == list(range(80))
    assert log_of(root).get(ACTORS, actor).data[NEWEST_SEQ] == 80


# --- Batches (#1817) ------------------------------------------------------------


def batch(actor: str, start: int, count: int) -> list[ActivityEvent]:
    return [
        ActivityEvent(actor_id=actor, event_type="x", attributes={"i": i})
        for i in range(start, start + count)
    ]


def test_a_batch_advances_each_actor_s_document_once(root):
    a, b = f"user:{uuid4()}", f"user:{uuid4()}"
    adapter, spy = spied(root)
    adapter.record_many(batch(a, 0, 1) + batch(b, 0, 1))  # both actors known
    spy.batches.clear()

    adapter.record_many(batch(a, 1, 5) + batch(b, 1, 3) + batch(a, 6, 2))

    assert spy.actor_writes() == 2
    assert spy.event_finds == 0
    assert log_of(root).get(ACTORS, a).data[NEWEST_SEQ] == 8
    assert log_of(root).get(ACTORS, b).data[NEWEST_SEQ] == 4
    assert [e.attributes["i"] for e in adapter.query(a)] == list(range(8))


def test_a_batch_after_another_writer_takes_the_next_free_seqs(root):
    # B stored an event past A's knowledge just before A's batch.
    actor = f"user:{uuid4()}"
    a, a_spy = spied(root)
    b = wired(root)
    record(a, actor, 0)
    a_spy.before_batch = lambda: record(b, actor, 100)

    a.record_many(batch(actor, 1, 3))

    events = a.query(actor)
    assert [e.seq for e in events] == [1, 2, 3, 4, 5]
    assert [e.attributes["i"] for e in events] == [0, 100, 1, 2, 3]
    assert log_of(root).get(ACTORS, actor).data[NEWEST_SEQ] == 5


def test_batches_and_records_from_many_engines_lose_nothing(root):
    """Create-only under concurrent writers: seq 1..n without gaps, each batch
    in its own order, and a reader paging by seq meanwhile misses nothing."""
    actor = f"user:{uuid4()}"
    engines = [wired(root) for _ in range(4)]
    seen: list[int] = []
    done = False

    def write(n: int) -> None:
        engine = engines[n % 4]
        if n % 3:
            engine.record_many(batch(actor, n * 10, 5))
        else:
            engine.record(
                ActivityEvent(actor_id=actor, event_type="x", attributes={"i": n * 10})
            )

    def read() -> None:
        cursor = 0
        while True:
            finished = done
            page = engines[0].query(actor, ActivityLogQuery(after_seq=cursor))
            seen.extend(e.seq for e in page)  # type: ignore[misc]
            if page:
                cursor = page[-1].seq  # type: ignore[assignment]
            if finished:
                return

    with ThreadPoolExecutor(max_workers=9) as pool:
        reader = pool.submit(read)
        list(pool.map(write, range(30)))
        done = True
        reader.result()

    events = engines[0].query(actor)
    total = sum(1 if n % 3 == 0 else 5 for n in range(30))
    assert [e.seq for e in events] == list(range(1, total + 1))
    assert seen == list(range(1, total + 1))
    order = [e.attributes["i"] for e in events]
    for n in range(30):
        if n % 3:
            positions = [order.index(n * 10 + k) for k in range(5)]
            assert positions == sorted(positions)
    assert log_of(root).get(ACTORS, actor).data[NEWEST_SEQ] == total


def test_an_event_the_store_refuses_keeps_no_other_out_of_its_batch(root):
    actor = f"user:{uuid4()}"
    adapter = wired(root)
    events = batch(actor, 0, 3)
    events[1] = ActivityEvent(
        actor_id=actor, event_type="x", attributes={"nul": "a\x00b"}
    )

    with pytest.raises(ValueError):
        adapter.record_many(events)

    stored = adapter.query(actor)
    assert [e.attributes.get("i") for e in stored] == [0, 2]
    assert [e.seq for e in stored] == [1, 2]
    assert log_of(root).get(ACTORS, actor).data[NEWEST_SEQ] == 2


# --- A batch in one storage call (#1847) ---------------------------------------


def counting_transactions(monkeypatch, adapter) -> list[bool]:
    """The SQL adapter's transactions, as ``write`` flags, in order."""
    opened: list[bool] = []
    transaction = adapter.transaction

    def counted(*, write: bool = False):
        opened.append(write)
        return transaction(write=write)

    monkeypatch.setattr(adapter, "transaction", counted)
    return opened


def http_events(actors: list[str], count: int) -> list[ActivityEvent]:
    """Requests interleaved across ``actors``, with an http.request's attributes."""
    return [
        ActivityEvent(
            actor_id=actors[n % len(actors)],
            event_type="http.request",
            correlation_id=f"req-{n}",
            attributes={
                "i": n,
                "method": "GET",
                "path": f"/api/workspaces/ws-{n % 7}/files",
                "status": 200,
                "duration_ms": 12.5,
                "user_agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36",
                "ip": "127.0.0.1",
            },
        )
        for n in range(count)
    ]


def test_a_batch_is_one_storage_call_and_one_transaction(root, monkeypatch):
    actors = [f"user:{uuid4()}" for _ in range(20)]
    adapter, spy = spied(root)
    adapter.record_many(http_events(actors, 20))  # every actor known
    spy.batches.clear()
    gets = []
    monkeypatch.setattr(
        spy, "get", lambda *args: gets.append(args) or spy._inner.get(*args)
    )
    opened = counting_transactions(monkeypatch, spy._inner)

    adapter.record_many(http_events(actors, 200))

    assert len(spy.batches) == 1
    assert len(spy.batches[0]) == 200 + 20  # the events, then one move per actor
    assert spy.puts == 0 and gets == [] and spy.event_finds == 0
    assert opened == [True]
    for actor_id in actors:
        assert [e.seq for e in adapter.query(actor_id)] == list(range(1, 12))
        assert log_of(root).get(ACTORS, actor_id).data[NEWEST_SEQ] == 11


def test_a_new_engine_reads_each_actor_once_then_stores_in_one_call(root):
    actors = [f"user:{uuid4()}" for _ in range(5)]
    wired(root).record_many(http_events(actors[:3], 6))  # three actors exist

    adapter, spy = spied(root)
    adapter.record_many(http_events(actors, 10))

    assert len(spy.batches) == 1
    versions = {w.id: w.if_version for w in spy.batches[0] if w.collection == ACTORS}
    assert versions[actors[3]] == versions[actors[4]] == 0  # created by the batch
    assert all(versions[a] > 0 for a in actors[:3])


@pytest.mark.parametrize("seed", range(5))
def test_a_batch_numbers_and_reads_like_the_same_events_recorded_one_by_one(root, seed):
    """Property: over interleaved actors and arbitrary batch cuts, batches give
    every event the seq it gets when recorded one at a time, and every query
    (filters, both orders, cursors, limits, streams) reads the same."""
    import random

    rng = random.Random(seed)
    names = [f"a{n}" for n in range(rng.randint(1, 6))]
    stream = [
        (rng.choice(names), rng.choice(["x", "y"]), n)
        for n in range(rng.randint(1, 120))
    ]
    single, batched = f"single-{uuid4()}:", f"batched-{uuid4()}:"
    timestamp = datetime(2026, 12, 7, tzinfo=UTC)

    def events(prefix, items):
        return [
            ActivityEvent(
                actor_id=prefix + name,
                event_type=kind,
                timestamp=timestamp.replace(second=n % 60),
                attributes={"n": n},
            )
            for name, kind, n in items
        ]

    one_by_one, in_batches = wired(root), wired(root)
    for event in events(single, stream):
        one_by_one.record(event)
    cut = 0
    while cut < len(stream):
        size = rng.randint(1, 40)
        in_batches.record_many(events(batched, stream[cut : cut + size]))
        cut += size

    def view(events):
        return [
            (e.event_type, e.timestamp, e.attributes, e.correlation_id, e.seq)
            for e in events
        ]

    queries = [
        None,
        ActivityLogQuery(newest_first=True),
        ActivityLogQuery(event_type="x"),
        ActivityLogQuery(after_seq=3, limit=5),
        ActivityLogQuery(before_seq=10, newest_first=True, limit=4),
        ActivityLogQuery(
            since=timestamp.replace(second=10), until=timestamp.replace(second=40)
        ),
    ]
    for name in names:
        for query in queries:
            assert view(in_batches.query(batched + name, query)) == view(
                one_by_one.query(single + name, query)
            )
        with in_batches.query_stream(batched + name) as read:
            streamed = view(read)
        assert streamed == view(one_by_one.query(single + name))
        assert (
            log_of(root).get(ACTORS, batched + name).data[NEWEST_SEQ]
            == log_of(root).get(ACTORS, single + name).data[NEWEST_SEQ]
        )


def test_a_batch_past_one_call_s_limits_is_stored_in_several(root, monkeypatch):
    from naas_abi_core.services.activity_log.adapters.secondary import (
        ActivityLogDocumentAdapter as module,
    )

    monkeypatch.setattr(module, "MAX_BATCH_WRITES", 7)
    actors = [f"user:{uuid4()}" for _ in range(3)]
    adapter, spy = spied(root)
    events = http_events(actors, 30)
    events[4] = ActivityEvent(
        actor_id=actors[1], event_type="big", attributes={"i": 4, "blob": "x" * 5000}
    )
    monkeypatch.setattr(module, "MAX_BATCH_BYTES", 4000)

    adapter.record_many(events)

    assert len(spy.batches) > 1
    for writes in spy.batches:
        assert len(writes) <= 7
        event_bytes = sum(
            len(module.dumps(module.encode(w.data)))
            for w in writes
            if w.collection == EVENTS
        )
        assert event_bytes <= 4000 or len(writes) == 2  # an event alone past it
    for n, actor_id in enumerate(actors):
        stored = adapter.query(actor_id)
        assert [e.seq for e in stored] == list(range(1, 11))
        assert [e.attributes["i"] for e in stored] == list(range(n, 30, 3))
        assert log_of(root).get(ACTORS, actor_id).data[NEWEST_SEQ] == 10


def test_a_failed_batch_stores_nothing_and_the_next_one_continues(root):
    actor = f"user:{uuid4()}"
    adapter, spy = spied(root)
    record(adapter, actor, 0)
    inner = spy._inner.put_batch

    def failing(namespace, writes):
        raise DocumentStorageError("the store is away")

    spy._inner.put_batch = failing
    with pytest.raises(DocumentStorageError):
        adapter.record_many(batch(actor, 1, 3))
    spy._inner.put_batch = inner

    adapter.record_many(batch(actor, 4, 2))

    assert [(e.seq, e.attributes["i"]) for e in adapter.query(actor)] == [
        (1, 0),
        (2, 4),
        (3, 5),
    ]


def test_an_actor_id_the_store_refuses_keeps_the_others(root):
    good = f"user:{uuid4()}"
    adapter = wired(root)

    with pytest.raises(ValueError):
        adapter.record_many(batch(good, 0, 2) + batch("bad\x00actor", 0, 2))

    assert [e.attributes["i"] for e in adapter.query(good)] == [0, 1]


# --- Over NATS, as an engine of role engine records (#1847) --------------------

BROKER_LIMIT = 8 * 1024 * 1024


@pytest.fixture
def remote_documents(tmp_path):
    """The engine's Document Service over NATS (its dependencies container),
    served by a primary on SQLite documents: the requests it sends, by subject
    with their encoded size."""
    from naas_abi_core.engine import nats_runtime
    from naas_abi_core.engine.nats_rpc_integration_test import SECRET, nats_server
    from naas_abi_core.engine.nats_test_tokens import TEST_TOKENS
    from naas_abi_core.services.document.adapters.primary.document__primary_adapter__NATS import (
        DocumentPrimaryAdapterNATS,
    )
    from naas_abi_core.services.document.adapters.secondary.DocumentSecondaryAdapterNATSClient import (
        DocumentSecondaryAdapterNATSClient,
    )

    with nats_server(tmp_path, BROKER_LIMIT) as (url, _):
        backend = DocumentSecondaryAdapterSQLite(str(tmp_path / "documents.sqlite"))
        primary = DocumentPrimaryAdapterNATS(
            DocumentService._for_engine(backend), SECRET
        )
        connection = nats_runtime.get_connection(url)
        nats_runtime.run_coro(primary.start(connection))
        nats_runtime.run_coro(connection.flush())
        client = DocumentSecondaryAdapterNATSClient(url, TEST_TOKENS.source("engine"))
        sent: list[tuple[str, int]] = []
        call = client._call

        def counted(subject, request, response_type, *args, **kwargs):
            sent.append((subject.rsplit(".", 1)[1], request.ByteSize()))
            return call(subject, request, response_type, *args, **kwargs)

        client._call = counted  # type: ignore[method-assign]
        try:
            yield DocumentService._for_engine(client), sent
        finally:
            client.close()
            nats_runtime.run_coro(primary.stop())
            nats_runtime.close()
            backend.close()


@pytest.mark.integration
def test_over_nats_a_batch_of_200_requests_is_one_put_batch(remote_documents):
    documents, sent = remote_documents
    actors = [f"user:{uuid4()}" for _ in range(20)]
    adapter = wired(documents)
    adapter.record_many(http_events(actors, 20))  # every actor known
    sent.clear()

    adapter.record_many(http_events(actors, 200))

    assert [subject for subject, _ in sent] == ["put_batch"]
    # Far below the broker limit: no RPC overflow, and room for larger events.
    assert sent[0][1] < BROKER_LIMIT // 16
    for actor_id in actors:
        assert [e.seq for e in adapter.query(actor_id)] == list(range(1, 12))


@pytest.mark.integration
def test_over_nats_a_batch_past_one_request_is_cut_to_fit_the_broker(
    remote_documents,
):
    documents, sent = remote_documents
    actor = f"user:{uuid4()}"
    adapter = wired(documents)
    record(adapter, actor, -1)
    sent.clear()
    events = [
        ActivityEvent(
            actor_id=actor, event_type="x", attributes={"i": i, "blob": "x" * 400_000}
        )
        for i in range(12)
    ]

    adapter.record_many(events)

    batches = [size for subject, size in sent if subject == "put_batch"]
    assert len(batches) > 1 and len(batches) == len(sent)
    assert max(batches) < BROKER_LIMIT // 4
    stored = adapter.query(actor)
    assert [e.attributes["i"] for e in stored] == list(range(-1, 12))
    assert [e.seq for e in stored] == list(range(1, 14))


def test_query_across_orders_by_time_even_where_an_actor_s_seq_does_not(root):
    """A slow request is recorded once answered, after quicker ones stamped later: its seq
    comes after theirs, its time before. Read across actors, the time decides (#1916)."""
    adapter = wired(root)
    base = datetime(2026, 12, 8, 10, 0, tzinfo=UTC)
    for actor, second in (("user:a", 5), ("user:b", 3), ("user:a", 1)):
        adapter.record(
            ActivityEvent(
                actor_id=actor,
                event_type="http.request",
                timestamp=base.replace(second=second),
                attributes={"second": second},
            )
        )

    with adapter.query_across() as events:
        read = [(e.actor_id, e.seq, e.attributes["second"]) for e in events]
    assert read == [("user:a", 2, 1), ("user:b", 1, 3), ("user:a", 1, 5)]


def test_query_across_narrows_to_more_actors_than_one_query_names(root, monkeypatch):
    from naas_abi_core.services.activity_log.adapters.secondary import (
        ActivityLogDocumentAdapter as module,
    )

    adapter = wired(root)
    adapter.record_many(
        [ActivityEvent(actor_id=f"user:{n}", event_type="x") for n in range(4)]
    )
    monkeypatch.setattr(module, "MAX_IN_VALUES", 2)

    with adapter.query_across(actors=["user:0", "user:2", "user:3"]) as events:
        assert sorted(e.actor_id for e in events) == ["user:0", "user:2", "user:3"]


def test_figures_for_more_actors_than_a_page_names_read_no_event(root):
    """A caller refused some of a larger install's actors (#2326)."""
    adapter = wired(root)
    base = datetime(2026, 1, 1, tzinfo=UTC)
    adapter.record_many(
        [
            ActivityEvent(
                actor_id=f"user:{n % 700}",
                event_type="x",
                timestamp=base + timedelta(seconds=n),
                attributes={"n": n},
            )
            for n in range(2_000)
        ]
    )
    allowed = [f"user:{n}" for n in range(600)]
    groupings = (
        Grouping(quantile_of=("attributes", "n")),
        Grouping(by=(Key(("actor_id",)),), latest=("timestamp",)),
    )
    for query in (
        ActivityLogQuery(since=base),
        ActivityLogQuery(since=base, limit=1_000, newest_first=True),
        None,
    ):
        read = aggregated_events(adapter.query_across, groupings, query, allowed)
        with patch.object(adapter, "query_across", side_effect=AssertionError):
            figures = adapter.aggregate(groupings, query, allowed)
        assert figures.truncated == read.truncated
        assert [set(groups) for groups in figures.groupings] == [
            set(groups) for groups in read.groupings
        ]


def test_a_frame_of_100_000_events_is_read_page_by_page_from_the_time_index(tmp_path):
    """A day of 100,000 requests on SQLite: each page is read from where the last one
    stopped, so none comes near the 10 s a NATS caller waits for one (#2312). It took
    15 s and more per page when each page sorted the whole collection."""
    store = DocumentSecondaryAdapterSQLite(str(tmp_path / "documents.sqlite"))
    try:
        adapter = wired(DocumentService._for_engine(store))
        end, total = datetime(2026, 12, 8, tzinfo=UTC), 100_000
        since = end - timedelta(days=1)
        for start in range(0, total, 500):
            adapter.record_many(
                [
                    ActivityEvent(
                        actor_id=f"user:{n % 40}",
                        event_type="http.request",
                        timestamp=since + timedelta(milliseconds=864 * n),
                        attributes={"n": n, "status_code": 200, "duration_ms": 12.5},
                    )
                    for n in range(start, start + 500)
                ]
            )

        pages: list[float] = []
        find = store.find

        def timed(*args, **kwargs):
            started = time.perf_counter()
            try:
                return find(*args, **kwargs)
            finally:
                pages.append(time.perf_counter() - started)

        store.find = timed
        query = ActivityLogQuery(event_type="http.request", since=since, until=end)
        with adapter.query_across(query) as events:
            assert [e.attributes["n"] for e in events] == list(range(total))
        assert len(pages) == 100 and max(pages) < 2, max(pages)

        pages.clear()
        newest = query.model_copy(update={"newest_first": True, "limit": 100})
        with adapter.query_across(newest) as events:
            read = [e.attributes["n"] for e in events]
        assert read == list(range(total - 1, total - 101, -1))
        assert len(pages) == 1 and max(pages) < 2, max(pages)

        # Their figures are summed in the store: no page is read for them.
        pages.clear()
        duration = ("attributes", "duration_ms")
        groupings = (
            Grouping(quantile_of=duration),
            Grouping(by=(Key(("actor_id",)),), latest=("timestamp",)),
        )
        started = time.perf_counter()
        everything, people = adapter.aggregate(groupings, query).groupings
        elapsed = time.perf_counter() - started
        assert (everything[0].count, everything[0].quantile) == (total, 12.5)
        assert {group.count for group in people} == {total // 40}
        assert pages == [] and elapsed < 10, elapsed
    finally:
        store.close()
