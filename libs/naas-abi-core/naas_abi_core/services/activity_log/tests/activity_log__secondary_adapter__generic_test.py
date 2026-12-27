from abc import ABC, abstractmethod
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from naas_abi_core.services.activity_log.ActivityLogPort import (
    ActivityEvent,
    ActivityLogQuery,
    aggregated_events,
)
from naas_abi_core.utils.aggregation import Grouping, Key


class GenericActivityLogSecondaryAdapterTest(ABC):
    """Reusable test suite for any IActivityLogAdapter implementation.

    Concrete adapter test classes subclass this and provide the
    ``adapter`` and ``adapter_class`` fixtures.
    """

    @pytest.fixture
    @abstractmethod
    def adapter_class(self):
        raise NotImplementedError()

    @pytest.fixture
    @abstractmethod
    def adapter(self):
        """Yield a fresh adapter instance backed by ephemeral storage."""
        raise NotImplementedError()

    def test_adapter_has_required_methods(self, adapter_class):
        assert callable(getattr(adapter_class, "record", None))
        assert callable(getattr(adapter_class, "record_many", None))
        assert callable(getattr(adapter_class, "query", None))
        assert callable(getattr(adapter_class, "list_actors", None))
        assert callable(getattr(adapter_class, "shutdown", None))

    def test_record_then_query_round_trip(self, adapter):
        actor = f"user:{uuid4()}"
        event = ActivityEvent(
            actor_id=actor,
            event_type="http.request",
            correlation_id="req-1",
            attributes={"method": "GET", "path": "/x", "status": 200},
        )
        adapter.record(event)

        events = adapter.query(actor)
        assert len(events) == 1
        got = events[0]
        assert got.actor_id == actor
        assert got.event_type == "http.request"
        assert got.correlation_id == "req-1"
        assert got.attributes == {"method": "GET", "path": "/x", "status": 200}

    def test_query_returns_events_ordered_by_timestamp_ascending(self, adapter):
        actor = f"user:{uuid4()}"
        base = datetime.now(UTC)
        for i in range(5):
            adapter.record(
                ActivityEvent(
                    actor_id=actor,
                    event_type="x",
                    timestamp=base + timedelta(seconds=i),
                    attributes={"i": i},
                )
            )

        events = adapter.query(actor)
        assert [e.attributes["i"] for e in events] == [0, 1, 2, 3, 4]

    def test_query_unknown_actor_returns_empty(self, adapter):
        assert adapter.query(f"user:{uuid4()}") == []

    def test_actors_are_isolated(self, adapter):
        a, b = f"user:{uuid4()}", f"user:{uuid4()}"
        adapter.record(ActivityEvent(actor_id=a, event_type="x"))
        adapter.record(ActivityEvent(actor_id=a, event_type="x"))
        adapter.record(ActivityEvent(actor_id=b, event_type="x"))

        assert len(adapter.query(a)) == 2
        assert len(adapter.query(b)) == 1

    def test_query_filters_by_event_type(self, adapter):
        actor = f"user:{uuid4()}"
        adapter.record(ActivityEvent(actor_id=actor, event_type="http.request"))
        adapter.record(ActivityEvent(actor_id=actor, event_type="http.request"))
        adapter.record(ActivityEvent(actor_id=actor, event_type="triple_store.insert"))

        results = adapter.query(actor, ActivityLogQuery(event_type="http.request"))
        assert len(results) == 2
        assert all(e.event_type == "http.request" for e in results)

    def test_query_filters_by_time_range(self, adapter):
        actor = f"user:{uuid4()}"
        t0 = datetime.now(UTC)
        for i in range(5):
            adapter.record(
                ActivityEvent(
                    actor_id=actor,
                    event_type="x",
                    timestamp=t0 + timedelta(seconds=i),
                    attributes={"i": i},
                )
            )

        since = t0 + timedelta(seconds=1)
        until = t0 + timedelta(seconds=3)
        results = adapter.query(actor, ActivityLogQuery(since=since, until=until))
        assert [e.attributes["i"] for e in results] == [1, 2, 3]

    def test_query_applies_limit(self, adapter):
        actor = f"user:{uuid4()}"
        for i in range(10):
            adapter.record(
                ActivityEvent(
                    actor_id=actor,
                    event_type="x",
                    attributes={"i": i},
                )
            )
        results = adapter.query(actor, ActivityLogQuery(limit=3))
        assert len(results) == 3

    def test_list_actors_returns_known_actors(self, adapter):
        a, b = f"user:{uuid4()}", f"user:{uuid4()}"
        adapter.record(ActivityEvent(actor_id=a, event_type="x"))
        adapter.record(ActivityEvent(actor_id=b, event_type="x"))

        actors = adapter.list_actors()
        assert a in actors
        assert b in actors

    def test_attributes_preserve_nested_json(self, adapter):
        actor = f"user:{uuid4()}"
        attrs = {
            "nested": {"deep": [1, 2, {"k": "v"}]},
            "null": None,
            "bool": True,
            "float": 1.5,
        }
        adapter.record(ActivityEvent(actor_id=actor, event_type="x", attributes=attrs))
        results = adapter.query(actor)
        assert results[0].attributes == attrs

    def test_actor_id_with_unusual_characters(self, adapter):
        # actor_id is opaque — adapters must handle anything reasonable
        # (slashes, colons, spaces, unicode).
        actor = f"weird/actor: {uuid4()} é"
        adapter.record(ActivityEvent(actor_id=actor, event_type="x"))
        results = adapter.query(actor)
        assert len(results) == 1
        assert results[0].actor_id == actor

    def test_events_read_back_carry_an_increasing_seq(self, adapter):
        actor = f"user:{uuid4()}"
        for i in range(3):
            adapter.record(
                ActivityEvent(actor_id=actor, event_type="x", attributes={"i": i})
            )

        seqs = [e.seq for e in adapter.query(actor)]

        assert all(isinstance(s, int) for s in seqs)
        assert seqs == sorted(seqs) and len(set(seqs)) == 3

    def test_pages_newest_first_with_a_seq_cursor(self, adapter):
        actor = f"user:{uuid4()}"
        for i in range(5):
            adapter.record(
                ActivityEvent(actor_id=actor, event_type="x", attributes={"i": i})
            )

        first = adapter.query(actor, ActivityLogQuery(newest_first=True, limit=2))
        second = adapter.query(
            actor,
            ActivityLogQuery(newest_first=True, limit=2, before_seq=first[-1].seq),
        )
        rest = adapter.query(
            actor, ActivityLogQuery(newest_first=True, before_seq=second[-1].seq)
        )

        assert [e.attributes["i"] for e in first + second + rest] == [4, 3, 2, 1, 0]

    def test_after_seq_reads_one_event_by_seq(self, adapter):
        actor = f"user:{uuid4()}"
        for i in range(3):
            adapter.record(
                ActivityEvent(actor_id=actor, event_type="x", attributes={"i": i})
            )
        middle = adapter.query(actor)[1]

        (found,) = adapter.query(
            actor, ActivityLogQuery(after_seq=middle.seq - 1, limit=1)
        )

        assert (found.seq, found.attributes) == (middle.seq, {"i": 1})

    # ------------------------------------------------------------------
    # record_many: a batch, each event under its own actor, in order.
    # ------------------------------------------------------------------

    def test_record_many_stores_each_event_under_its_actor_in_order(self, adapter):
        a, b = f"user:{uuid4()}", f"user:{uuid4()}"
        adapter.record_many(
            [
                ActivityEvent(actor_id=actor, event_type="x", attributes={"i": i})
                for actor, i in ((a, 0), (b, 0), (a, 1), (a, 2), (b, 1))
            ]
        )

        for actor, expected in ((a, [0, 1, 2]), (b, [0, 1])):
            events = adapter.query(actor)
            assert [e.attributes["i"] for e in events] == expected
            assert all(e.actor_id == actor for e in events)
            seqs = [e.seq for e in events]
            assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)

    def test_record_many_continues_each_actor_s_numbering(self, adapter):
        actor = f"user:{uuid4()}"
        adapter.record(
            ActivityEvent(actor_id=actor, event_type="x", attributes={"i": 0})
        )
        adapter.record_many(
            [
                ActivityEvent(actor_id=actor, event_type="x", attributes={"i": i})
                for i in (1, 2)
            ]
        )
        adapter.record(
            ActivityEvent(actor_id=actor, event_type="x", attributes={"i": 3})
        )

        events = adapter.query(actor)
        assert [e.attributes["i"] for e in events] == [0, 1, 2, 3]
        # Paging by seq reads the batch: nothing below the cursor is missed.
        after_first = adapter.query(actor, ActivityLogQuery(after_seq=events[0].seq))
        assert [e.attributes["i"] for e in after_first] == [1, 2, 3]

    def test_record_many_keeps_every_field_of_an_event(self, adapter):
        actor = f"user:{uuid4()}"
        at = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
        attrs = {"nested": {"deep": [1, {"k": "v"}]}, "null": None, "float": 1.5}
        adapter.record_many(
            [
                ActivityEvent(
                    actor_id=actor,
                    event_type="http.request",
                    timestamp=at,
                    correlation_id="req-1",
                    attributes=attrs,
                )
            ]
        )

        (got,) = adapter.query(actor)
        assert (got.event_type, got.correlation_id, got.attributes) == (
            "http.request",
            "req-1",
            attrs,
        )
        assert got.timestamp == at

    def test_record_many_of_no_event_records_nothing(self, adapter):
        adapter.record_many([])

    def test_record_many_actors_are_listed(self, adapter):
        a, b = f"user:{uuid4()}", f"user:{uuid4()}"
        adapter.record_many(
            [
                ActivityEvent(actor_id=a, event_type="x"),
                ActivityEvent(actor_id=b, event_type="x"),
            ]
        )

        actors = adapter.list_actors()
        assert a in actors and b in actors

    # ------------------------------------------------------------------
    # query_stream: an actor's log read as the caller iterates.
    # ------------------------------------------------------------------

    def _record_many(self, adapter, actor: str, count: int, pad: int = 0) -> None:
        for i in range(count):
            adapter.record(
                ActivityEvent(
                    actor_id=actor,
                    event_type="x" if i % 3 else "y",
                    attributes={"i": i, "pad": "p" * pad},
                )
            )

    def test_query_stream_reads_what_query_reads(self, adapter):
        actor = f"user:{uuid4()}"
        # About 400 KiB: more than one 500-event page and one 256 KiB frame.
        self._record_many(adapter, actor, 1_100, pad=300)

        with adapter.query_stream(actor) as events:
            streamed = list(events)

        assert streamed == adapter.query(actor)
        assert [e.attributes["i"] for e in streamed] == list(range(1_100))

    def test_query_stream_applies_the_same_filters_as_query(self, adapter):
        actor = f"user:{uuid4()}"
        self._record_many(adapter, actor, 1_050)
        seqs = [e.seq for e in adapter.query(actor)]

        for query in (
            ActivityLogQuery(newest_first=True, limit=700, event_type="x"),
            ActivityLogQuery(newest_first=True),
            ActivityLogQuery(after_seq=seqs[100], before_seq=seqs[900], limit=600),
            ActivityLogQuery(limit=0),
            None,
        ):
            with adapter.query_stream(actor, query) as events:
                assert list(events) == adapter.query(actor, query), query

    def test_query_stream_excludes_events_recorded_after_it_opened(self, adapter):
        actor = f"user:{uuid4()}"
        self._record_many(adapter, actor, 3)

        for query in (None, ActivityLogQuery(newest_first=True)):
            stored = len(adapter.query(actor))
            with adapter.query_stream(actor, query) as events:
                adapter.record(ActivityEvent(actor_id=actor, event_type="late"))
                assert len(list(events)) == stored

    def test_query_stream_of_an_unknown_actor_is_empty(self, adapter):
        with adapter.query_stream(f"user:{uuid4()}") as events:
            assert list(events) == []

    def test_query_stream_can_stop_early(self, adapter):
        actor = f"user:{uuid4()}"
        self._record_many(adapter, actor, 1_100)

        with adapter.query_stream(actor) as events:
            first = [next(events) for _ in range(10)]

        assert [e.attributes["i"] for e in first] == list(range(10))
        assert len(adapter.query(actor, ActivityLogQuery(limit=5))) == 5

    # -- query_across: every actor's events in one stream, by time ------------------

    def _two_actors(self, adapter):
        base = datetime(2026, 12, 8, 10, 0, tzinfo=UTC)
        a, b = f"user:a-{uuid4()}", f"user:b-{uuid4()}"
        adapter.record_many(
            [
                ActivityEvent(
                    actor_id=actor,
                    event_type="http.request" if minute != 4 else "other",
                    timestamp=base + timedelta(minutes=minute),
                    attributes={"minute": minute},
                )
                for actor, minute in ((a, 1), (b, 2), (a, 3), (b, 4), (a, 5), (b, 6))
            ]
        )
        return base, a, b

    def test_query_across_reads_every_actor_in_one_stream_by_time(self, adapter):
        _, a, b = self._two_actors(adapter)

        with adapter.query_across() as events:
            ours = [e for e in events if e.actor_id in (a, b)]
        assert [e.attributes["minute"] for e in ours] == [1, 2, 3, 4, 5, 6]
        assert all(e.seq is not None for e in ours)
        with adapter.query_across(
            ActivityLogQuery(newest_first=True), [a, b]
        ) as events:
            assert [e.attributes["minute"] for e in events] == [6, 5, 4, 3, 2, 1]

    def test_query_across_narrows_to_actors_a_type_a_frame_and_a_limit(self, adapter):
        base, a, b = self._two_actors(adapter)

        def minutes(query=None, actors=None):
            with adapter.query_across(query, actors) as events:
                return [e.attributes["minute"] for e in events]

        assert minutes(actors=[a]) == [1, 3, 5]
        assert minutes(actors=[]) == []
        assert minutes(ActivityLogQuery(event_type="http.request"), [a, b]) == [
            1,
            2,
            3,
            5,
            6,
        ]
        frame = ActivityLogQuery(
            since=base + timedelta(minutes=2), until=base + timedelta(minutes=5)
        )
        assert minutes(frame, [a, b]) == [2, 3, 4, 5]
        newest = ActivityLogQuery(newest_first=True, limit=2)
        assert minutes(newest, [a, b]) == [6, 5]

    def test_query_across_refuses_one_actor_s_seq_cursor(self, adapter):
        for cursor in ({"before_seq": 3}, {"after_seq": 3}):
            with (
                pytest.raises(ValueError),
                adapter.query_across(ActivityLogQuery(**cursor)),
            ):
                pass

    # -- aggregate: the figures of what query_across streams ------------------------

    def test_aggregate_sums_what_query_across_streams(self, adapter):
        base, a, b = self._two_actors(adapter)
        minute = ("attributes", "minute")
        groupings = (
            Grouping(quantile_of=minute, quantile=0.5),
            Grouping(by=(Key(("actor_id",)),), latest=("timestamp",)),
            Grouping(
                by=(Key(("timestamp",), since=base, step_seconds=180), Key(minute))
            ),
        )
        for query in (
            None,
            ActivityLogQuery(event_type="http.request"),
            ActivityLogQuery(since=base + timedelta(minutes=2), limit=3),
            ActivityLogQuery(newest_first=True, limit=2),
            ActivityLogQuery(limit=0),
        ):
            for actors in ([a, b], [a], []):
                figures = adapter.aggregate(groupings, query, actors)
                read = aggregated_events(adapter.query_across, groupings, query, actors)
                assert figures.truncated == read.truncated
                assert [set(groups) for groups in figures.groupings] == [
                    set(groups) for groups in read.groupings
                ]
        everything, people, _ = adapter.aggregate(groupings, None, [a, b]).groupings
        assert [(g.count, g.quantile) for g in everything] == [(6, 3)]
        assert {g.keys: (g.count, g.latest) for g in people} == {
            (a,): (3, base + timedelta(minutes=5)),
            (b,): (3, base + timedelta(minutes=6)),
        }

    def test_aggregate_sums_more_actors_than_one_filter_names(self, adapter):
        _, a, b = self._two_actors(adapter)
        many = [a, b, *(f"user:absent-{n}" for n in range(600))]
        figures = adapter.aggregate((Grouping(),), None, many)
        assert [group.count for group in figures.groupings[0]] == [6]

    def test_aggregate_refuses_a_seq_cursor_and_a_field_events_do_not_have(
        self, adapter
    ):
        with pytest.raises(ValueError):
            adapter.aggregate((Grouping(),), ActivityLogQuery(before_seq=3))
        with pytest.raises(ValueError):
            adapter.aggregate((Grouping(latest=("at",)),))

    def test_shutdown_is_idempotent(self, adapter):
        adapter.shutdown()
        adapter.shutdown()
