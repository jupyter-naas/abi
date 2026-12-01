import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from naas_abi_core.services.activity_log.ActivityLogPort import ActivityEvent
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
from naas_abi_core.services.document.DocumentService import DocumentService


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
    """The engine's document adapter, counting ``find`` on events and running
    ``after_event_put`` once an event is stored (to interleave another writer)."""

    def __init__(self, inner):
        self._inner = inner
        self.event_finds = 0
        self.after_event_put = None

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def find(self, namespace, collection, *args, **kwargs):
        if collection == EVENTS:
            self.event_finds += 1
        return self._inner.find(namespace, collection, *args, **kwargs)

    def put(self, namespace, collection, id, data, if_version):
        document = self._inner.put(namespace, collection, id, data, if_version)
        if collection == EVENTS and self.after_event_put is not None:
            hook, self.after_event_put = self.after_event_put, None
            hook()
        return document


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


def test_a_writer_between_an_event_and_its_actor_document_reuses_no_seq(root):
    # Engine B records twice in the window where A stored event 1 and has not
    # yet moved the actor document: B sees a lagging actor document.
    actor = f"user:{uuid4()}"
    a, a_spy = spied(root)
    b, b_spy = spied(root)

    def b_records() -> None:
        record(b, actor, 10)
        record(b, actor, 11)

    a_spy.after_event_put = b_records
    record(a, actor, 0)  # seq 1; B takes 2 and 3 meanwhile
    record(a, actor, 1)  # A remembers 1: conflicts, then takes 4
    record(b, actor, 12)  # B remembers 3: conflicts, then takes 5

    assert a_spy.event_finds == b_spy.event_finds == 0
    events = a.query(actor)
    assert [e.seq for e in events] == [1, 2, 3, 4, 5]
    assert [e.attributes["i"] for e in events] == [0, 10, 11, 1, 12]
    assert log_of(root).get(ACTORS, actor).data[NEWEST_SEQ] == 5


def test_an_older_writer_never_moves_the_actor_document_back(root):
    # A stores event 1, B stores 2 and moves the actor document first; A's late
    # compare-and-set must leave 2.
    actor = f"user:{uuid4()}"
    a, a_spy = spied(root)
    b = wired(root)
    a_spy.after_event_put = lambda: record(b, actor, 1)

    record(a, actor, 0)

    assert log_of(root).get(ACTORS, actor).data[NEWEST_SEQ] == 2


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
