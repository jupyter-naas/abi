from uuid import uuid4

import pytest
from naas_abi_core.services.activity_log.ActivityLogPort import (
    ActivityEvent,
    ActivityLogQuery,
    IActivityLogAdapter,
)
from naas_abi_core.services.activity_log.ActivityLogService import ActivityLogService
from naas_abi_core.services.activity_log.adapters.secondary.ActivityLogSqliteAdapter import (
    ActivityLogSqliteAdapter,
)


@pytest.fixture
def service(tmp_path):
    adapter = ActivityLogSqliteAdapter(data_dir=str(tmp_path))
    svc = ActivityLogService(adapter=adapter)
    yield svc
    svc.shutdown()


def test_service_delegates_record_and_query(service):
    actor = f"user:{uuid4()}"
    service.record(ActivityEvent(actor_id=actor, event_type="x"))
    assert len(service.query(actor)) == 1


def test_service_delegates_query_stream_to_the_adapter(tmp_path):
    adapter = ActivityLogSqliteAdapter(data_dir=str(tmp_path))
    service = ActivityLogService(adapter=adapter)
    actor = f"user:{uuid4()}"
    service.record(ActivityEvent(actor_id=actor, event_type="x"))
    opened = []
    stream = adapter.query_stream

    def tracked(actor_id, query=None):
        opened.append((actor_id, query))
        return stream(actor_id, query)

    adapter.query_stream = tracked  # type: ignore[method-assign]
    query = ActivityLogQuery(newest_first=True)

    with service.query_stream(actor, query) as events:
        assert [e.actor_id for e in events] == [actor]
    assert opened == [(actor, query)]
    service.shutdown()


def test_service_delegates_list_actors(service):
    a, b = f"user:{uuid4()}", f"user:{uuid4()}"
    service.record(ActivityEvent(actor_id=a, event_type="x"))
    service.record(ActivityEvent(actor_id=b, event_type="x"))
    actors = service.list_actors()
    assert a in actors
    assert b in actors


def test_service_delegates_query_filters(service):
    actor = f"user:{uuid4()}"
    service.record(ActivityEvent(actor_id=actor, event_type="http.request"))
    service.record(ActivityEvent(actor_id=actor, event_type="other"))
    results = service.query(actor, ActivityLogQuery(event_type="http.request"))
    assert len(results) == 1


class _FailingAdapter(IActivityLogAdapter):
    def __init__(self) -> None:
        self.recorded = 0

    def record(self, event):
        self.recorded += 1
        raise RuntimeError("boom")

    def record_many(self, events):
        self.recorded += len(events)
        raise RuntimeError("boom")

    def query(self, actor_id, query=None):
        return []

    def list_actors(self):
        return []

    def shutdown(self):
        pass


def test_record_swallows_adapter_failures():
    adapter = _FailingAdapter()
    service = ActivityLogService(adapter=adapter)
    # Must not raise. Activity logging must never break the call site.
    service.record(ActivityEvent(actor_id="x", event_type="y"))
    assert adapter.recorded == 1


def test_record_checked_says_whether_the_event_was_written(service):
    assert service.record_checked(ActivityEvent(actor_id="x", event_type="y")) is True
    failing = ActivityLogService(adapter=_FailingAdapter())
    assert failing.record_checked(ActivityEvent(actor_id="x", event_type="y")) is False


def test_record_many_swallows_adapter_failures():
    adapter = _FailingAdapter()
    service = ActivityLogService(adapter=adapter)
    service.record_many(
        [
            ActivityEvent(actor_id="x", event_type="y"),
            ActivityEvent(actor_id="z", event_type="y"),
        ]
    )
    assert adapter.recorded == 2


def test_record_many_delegates_the_batch_in_order(service):
    a, b = f"user:{uuid4()}", f"user:{uuid4()}"
    service.record_many(
        [
            ActivityEvent(actor_id=actor, event_type="x", attributes={"i": i})
            for i, actor in enumerate((a, b, a))
        ]
    )
    assert [e.attributes["i"] for e in service.query(a)] == [0, 2]
    assert [e.attributes["i"] for e in service.query(b)] == [1]


def test_record_many_of_no_event_does_not_reach_the_adapter():
    adapter = _FailingAdapter()
    ActivityLogService(adapter=adapter).record_many([])
    assert adapter.recorded == 0
