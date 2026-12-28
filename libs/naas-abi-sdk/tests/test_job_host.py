import asyncio
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from naas_abi_sdk.job_host import JobHost
from naas_abi_sdk.jobs import (
    TRIGGER_HEADER,
    Cron,
    Every,
    JobDescriptor,
    OnEvent,
    job_subjects,
    runs_collection,
)
from naas_abi_sdk.services.errors import DocumentNotFound, VersionConflict
from naas_abi_sdk.services.models import Document

PROJECT, MODULE = "zen", "acme.jobs"


class Documents:
    def __init__(self):
        self.data: dict[tuple[str, str], Document] = {}

    async def ensure_collection(self, spec):
        return None

    async def get(self, collection, id):
        try:
            return self.data[(collection, id)]
        except KeyError:
            raise DocumentNotFound("NOT_FOUND", id) from None

    async def put(self, collection, id, data, *, if_version=None):
        current = self.data.get((collection, id))
        if if_version == 0 and current is not None:
            raise VersionConflict("VERSION_CONFLICT", id)
        if if_version and (current is None or current.version != if_version):
            raise VersionConflict("VERSION_CONFLICT", id)
        now = datetime.now(timezone.utc)
        doc = Document(
            id=id,
            data=json.loads(json.dumps(data)),
            created_at=current.created_at if current else now,
            updated_at=now,
            version=(current.version + 1) if current else 1,
        )
        self.data[(collection, id)] = doc
        return doc

    def run(self, run_id):
        return self.data[(runs_collection(PROJECT), run_id)].data


class Msg:
    def __init__(self, sequence=7, attempt=1, payload=None, trigger="manual"):
        self.data = json.dumps(payload or {}).encode()
        self.headers = {TRIGGER_HEADER: trigger}
        self.metadata = SimpleNamespace(
            sequence=SimpleNamespace(stream=sequence), num_delivered=attempt
        )
        self.calls: list[tuple] = []

    async def ack(self):
        self.calls.append(("ack",))

    async def nak(self, delay=None):
        self.calls.append(("nak", delay))

    async def term(self):
        self.calls.append(("term",))

    async def in_progress(self):
        self.calls.append(("in_progress",))


class _Connection:
    """Enough of a broker connection to size messages (claim checks)."""

    max_payload = 1024 * 1024

    def __init__(self):
        self.published = []

    async def publish(self, subject, data=b"", **kwargs):
        self.published.append((subject, data))


class _Transport:
    timeout = 1.0

    def __init__(self):
        self.connection = _Connection()

    async def access_token(self):
        return "token"

    async def connect(self):
        return self.connection


def _host(documents=None, **kwargs):
    return JobHost(
        transport=_Transport(),
        documents=documents or Documents(),
        module_id=MODULE,
        project=PROJECT,
        handlers={},
        instance_id="i-1",
        **kwargs,
    )


def _run(host, descriptor, handler, msg):
    asyncio.run(host.handle(descriptor, handler, msg))


def test_success_records_result_logs_and_acks():
    docs = Documents()

    async def handler(ctx):
        ctx.log(f"payload {ctx.payload}")
        return {"rows": 3}

    msg = Msg(payload={"since": "2026-09-01"})
    _run(_host(docs), JobDescriptor("ingest"), handler, msg)

    run = docs.run("ingest:7")
    assert run["status"] == "SUCCEEDED"
    assert run["result"] == {"rows": 3}
    assert run["logs"] == ["payload {'since': '2026-09-01'}"]
    assert run["attempt"] == 1 and run["trigger"]["kind"] == "manual"
    assert msg.calls == [("ack",)]


def test_failure_with_attempts_left_naks_with_backoff():
    docs = Documents()

    async def handler(ctx):
        raise RuntimeError("upstream 503")

    msg = Msg(attempt=1)
    _run(
        _host(docs, backoff_base_seconds=5),
        JobDescriptor("ingest", max_attempts=3),
        handler,
        msg,
    )

    run = docs.run("ingest:7")
    assert run["status"] == "RETRYING"
    assert "upstream 503" in run["error"]
    assert msg.calls == [("nak", 5)]


def test_last_attempt_failure_terminates():
    docs = Documents()

    async def handler(ctx):
        raise RuntimeError("still down")

    host, descriptor = _host(docs), JobDescriptor("ingest", max_attempts=3)
    deliveries = [Msg(attempt=n) for n in (1, 2, 3)]
    for msg in deliveries:
        _run(host, descriptor, handler, msg)

    assert docs.run("ingest:7")["status"] == "FAILED"
    assert docs.run("ingest:7")["attempt"] == 3
    assert [m.calls for m in deliveries] == [[("nak", 5)], [("nak", 10)], [("term",)]]


def test_timeout_is_reported_and_terminated_without_attempts_left():
    docs = Documents()

    async def handler(ctx):
        await asyncio.sleep(10)

    msg = Msg()
    _run(
        _host(docs),
        JobDescriptor("slow", timeout=timedelta(milliseconds=50)),
        handler,
        msg,
    )

    assert docs.run("slow:7")["status"] == "TIMED_OUT"
    assert msg.calls[-1] == ("term",)


def test_cancel_stops_the_running_job():
    docs = Documents()
    host = _host(docs)
    started = asyncio.Event()

    async def handler(ctx):
        started.set()
        await ctx.cancelled.wait()
        return "stopped"

    async def scenario():
        msg = Msg()
        task = asyncio.create_task(host.handle(JobDescriptor("long"), handler, msg))
        await started.wait()
        assert host.cancel("long:7") is True
        await task
        return msg

    msg = asyncio.run(scenario())

    assert docs.run("long:7")["status"] == "CANCELLED"
    assert msg.calls[-1] == ("ack",)
    assert host.cancel("long:7") is False


def test_long_runs_send_heartbeats():
    async def handler(ctx):
        await asyncio.sleep(0.12)

    msg = Msg()
    _run(_host(heartbeat_seconds=0.03), JobDescriptor("long"), handler, msg)

    assert msg.calls.count(("in_progress",)) >= 2
    assert msg.calls[-1] == ("ack",)


def test_redelivery_updates_the_same_run():
    docs = Documents()
    attempts = []

    async def handler(ctx):
        attempts.append(ctx.attempt)
        if ctx.attempt == 1:
            raise RuntimeError("flaky")

    host = _host(docs)
    descriptor = JobDescriptor("flaky", max_attempts=2)
    _run(host, descriptor, handler, Msg(attempt=1))
    _run(host, descriptor, handler, Msg(attempt=2))

    run = docs.run("flaky:7")
    assert attempts == [1, 2]
    assert run["status"] == "SUCCEEDED" and run["attempt"] == 2


class JetStream:
    """Publishes like JetStream: the last message per subject, and
    ``Nats-Expected-Last-Subject-Sequence`` checked against it."""

    def __init__(self):
        self.published: list[tuple[str, bytes, dict]] = []
        self.purged: list[str] = []
        self.last: dict[str, SimpleNamespace] = {}

    async def publish(self, subject, payload=b"", headers=None, stream=None):
        from nats.js.errors import BadRequestError

        headers = dict(headers or {})
        expected = headers.get("Nats-Expected-Last-Subject-Sequence")
        current = self.last.get(subject)
        if expected is not None and int(expected) != (current.seq if current else 0):
            raise BadRequestError(code=400, err_code=10071, description="wrong last")
        self.published.append((subject, payload, headers))
        self.last[subject] = SimpleNamespace(seq=len(self.published), headers=headers)
        return SimpleNamespace(seq=len(self.published), duplicate=None)

    async def purge_stream(self, name, subject=None):
        if subject in self.last:
            self.purged.append(subject)
        self.last.pop(subject, None)

    async def get_last_msg(self, stream, subject, direct=False):
        from nats.js.errors import NotFoundError

        assert direct, "a host reads its schedules by subject (direct get)"
        if subject not in self.last:
            raise NotFoundError(code=404, err_code=10037)
        return self.last[subject]


def test_schedules_follow_the_declared_triggers():
    js = JetStream()
    descriptor = JobDescriptor(
        "ingest",
        triggers=(
            Cron("0 0 6 * * *", time_zone="Europe/Paris"),
            Every("1h"),
            OnEvent(subject="evt.x.>"),
        ),
    )

    asyncio.run(_host().reconcile_schedules(js, descriptor))

    subjects = job_subjects(PROJECT, MODULE, "ingest")
    assert [p[0] for p in js.published] == [subjects.schedule(0), subjects.schedule(1)]
    first = js.published[0][2]
    assert first["Nats-Schedule"] == "0 0 6 * * *"
    assert first["Nats-Schedule-Time-Zone"] == "Europe/Paris"
    assert first["Nats-Schedule-Target"] == subjects.trigger
    assert first[TRIGGER_HEADER] == "schedule"
    assert first["Nats-Schedule-TTL"] == "3600s"  # unprocessed ticks expire
    assert js.published[1][2]["Nats-Schedule"] == "@every 1h"
    assert js.purged == []  # no schedule beyond those to remove


def test_a_schedule_no_longer_declared_is_purged():
    js = JetStream()
    subjects = job_subjects(PROJECT, MODULE, "ingest")
    two = JobDescriptor("ingest", triggers=(Every("1h"), Every("2h")))
    asyncio.run(_host().reconcile_schedules(js, two))
    one = JobDescriptor("ingest", triggers=(Every("1h"),))
    asyncio.run(_host().reconcile_schedules(js, one))
    assert js.purged == [subjects.schedule(1)]
    assert subjects.schedule(0) in js.last


class Control:
    """The engine's broker control, as a module behind the auth callout sees it."""

    def __init__(self):
        self.requests = []

    async def request(self, operation, **fields):
        self.requests.append((operation, fields))
        return True


def test_behind_the_callout_the_engine_creates_consumers_and_writes_schedules():
    js = JetStream()  # no add_consumer, no update_stream: nothing local
    control = Control()
    host = _host(control=control)
    one = JobDescriptor("ingest", triggers=(Every("1h"),), max_concurrency=3)
    asyncio.run(host._ensure_consumer(js, one, update=True))
    asyncio.run(host.reconcile_schedules(js, one))
    assert control.requests == [
        (
            "ensure_job",
            {
                "project": PROJECT,
                "job": "ingest",
                "max_concurrency": 3,
                "ack_wait_seconds": host.ack_wait_seconds,
                "update": True,
            },
        ),
        (
            "set_schedules",
            {
                "project": PROJECT,
                "job": "ingest",
                "schedules": [
                    {"Nats-Schedule": "@every 1h", "Nats-Schedule-TTL": "3600s"}
                ],
            },
        ),
    ]
    # It wrote nothing into the jobs stream itself.
    assert js.published == [] and js.purged == []


class _AbsentEngine:
    """Broker control with no engine answering, as `BrokerControl.request` says."""

    async def request(self, operation, **fields):
        return None


def test_behind_the_callout_an_absent_engine_never_lets_a_message_through():
    from naas_abi_sdk.credentials import ServiceKey
    from naas_abi_sdk.job_host import EngineUnavailable

    host = _host(control=_AbsentEngine())
    host.transport.credentials = ServiceKey(
        "abi_sk_aaaaaaaaaaaaaaaa_dGVzdC1vbmx5LXNlcnZpY2Uta2V5"
    )
    for headers in ({}, {"Abi-Job-Seal": "forged"}):
        with pytest.raises(EngineUnavailable):
            asyncio.run(host._sealed("abi.jobs.x", "manual", b"{}", headers))


def test_without_a_callout_an_absent_engine_means_nothing_is_sealed():
    host = _host(control=_AbsentEngine())
    assert asyncio.run(host._sealed("abi.jobs.x", "manual", b"{}", {})) is True


def test_a_trigger_waits_for_the_engine_rather_than_running_or_failing():
    from naas_abi_sdk.credentials import ServiceKey

    docs = Documents()
    ran = []

    async def handler(ctx):
        ran.append(ctx.payload)

    host = _host(docs, control=_AbsentEngine())
    host.transport.credentials = ServiceKey(
        "abi_sk_aaaaaaaaaaaaaaaa_dGVzdC1vbmx5LXNlcnZpY2Uta2V5"
    )
    msg = Msg()
    descriptor = JobDescriptor("ingest")
    _run(host, descriptor, handler, msg)
    assert ran == []  # the message is redelivered, never run on faith
    assert [call[0] for call in msg.calls] == ["nak"]  # redelivered later
    assert docs.data == {}  # no run recorded, FAILED or otherwise


def test_a_restart_leaves_unchanged_schedules_alone():
    # Replacing an @every schedule restarts its interval: restarts more frequent
    # than the interval would keep it from ever firing.
    js = JetStream()
    descriptor = JobDescriptor(
        "ingest", triggers=(Every("1h"), Cron("0 0 6 * * *", time_zone="UTC"))
    )
    subjects = job_subjects(PROJECT, MODULE, "ingest")

    async def scenario():
        await _host().reconcile_schedules(js, descriptor)
        first = [js.last[subjects.schedule(i)].seq for i in range(2)]
        await _host().reconcile_schedules(js, descriptor)  # restart, or a replica
        return first

    first = asyncio.run(scenario())

    assert len(js.published) == 2
    assert [js.last[subjects.schedule(i)].seq for i in range(2)] == first
    assert js.published[0][2]["Nats-Expected-Last-Subject-Sequence"] == "0"


def test_a_changed_schedule_replaces_the_one_it_read():
    js = JetStream()
    subjects = job_subjects(PROJECT, MODULE, "ingest")

    async def scenario():
        for trigger in (Every("1h"), Every("2h"), Cron("0 0 6 * * *")):
            await _host().reconcile_schedules(
                js, JobDescriptor("ingest", triggers=(trigger,))
            )

    asyncio.run(scenario())

    assert [p[2]["Nats-Schedule"] for p in js.published] == [
        "@every 1h",
        "@every 2h",
        "0 0 6 * * *",
    ]
    assert [p[2]["Nats-Expected-Last-Subject-Sequence"] for p in js.published] == [
        "0",
        "1",
        "2",
    ]
    assert js.last[subjects.schedule(0)].headers["Nats-Schedule-TTL"] == "3600s"


def test_hosts_starting_together_publish_a_schedule_once():
    descriptor = JobDescriptor("ingest", triggers=(Every("1h"),))
    subject = job_subjects(PROJECT, MODULE, "ingest").schedule(0)

    class RacingJetStream(JetStream):
        """Another host writes the same schedule just before this host's publish."""

        raced = False

        async def publish(self, subject, payload=b"", headers=None, stream=None):
            if not self.raced:
                self.raced = True
                await super().publish(subject, payload, headers=headers)
            return await super().publish(subject, payload, headers, stream)

    js = RacingJetStream()
    asyncio.run(_host().reconcile_schedules(js, descriptor))

    assert len(js.published) == 1  # only the other host's
    assert js.last[subject].seq == 1


def test_event_bridge_turns_an_event_into_a_trigger():
    js = JetStream()
    event = SimpleNamespace(
        subject="evt.abc.ev-42", data=json.dumps({"key": "a.csv"}).encode()
    )

    asyncio.run(
        _host().bridge_event(
            js, JobDescriptor("on_put", triggers=(OnEvent("evt.abc.>"),)), event
        )
    )

    subject, payload, headers = js.published[0]
    assert subject == job_subjects(PROJECT, MODULE, "on_put").trigger
    assert json.loads(payload) == {"subject": "evt.abc.ev-42", "data": {"key": "a.csv"}}
    assert headers == {
        TRIGGER_HEADER: "event",
        "Nats-TTL": "24h",
    }


def _closing_scenario(handler, **kwargs):
    docs = Documents()
    kwargs.setdefault("close_grace_seconds", 0.05)
    host = _host(docs, **kwargs)
    started = asyncio.Event()

    async def wrapped(ctx):
        started.set()
        return await handler(ctx)

    async def scenario():
        msg = Msg()
        host._spawn(host.handle(JobDescriptor("long", max_attempts=3), wrapped, msg))
        await started.wait()
        await host.close()
        return msg

    msg = asyncio.run(scenario())
    return docs.run("long:7"), msg


def test_shutdown_is_not_a_user_cancel_the_run_is_retried():
    async def cooperative(ctx):
        await ctx.cancelled.wait()
        return "stopped"

    run, msg = _closing_scenario(cooperative)

    assert run["status"] == "RETRYING"
    assert run["error"] == "Interrupted by host shutdown"
    assert msg.calls[-1][0] == "nak"


def test_a_run_that_ends_within_the_grace_keeps_its_outcome():
    async def short(ctx):
        await asyncio.sleep(0.02)  # never looks at ctx.cancelled
        return {"done": True}

    run, msg = _closing_scenario(short, close_grace_seconds=1)

    assert run["status"] == "SUCCEEDED"
    assert run["result"] == {"done": True}
    assert not run.get("error")
    assert msg.calls[-1][0] == "ack"


def test_close_cancels_jobs_still_running_after_the_grace_period():
    async def stubborn(ctx):
        await asyncio.sleep(
            30
        )  # ignores ctx.cancelled; only task cancellation stops it

    run, msg = _closing_scenario(stubborn, close_cancel_seconds=1)

    assert run["status"] == "RETRYING"
    assert run["error"] == "Interrupted by host shutdown"
    assert msg.calls[-1][0] == "nak"


def test_a_run_continues_the_trace_of_its_trigger(monkeypatch):
    pytest = __import__("pytest")
    pytest.importorskip("opentelemetry.sdk")
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
        InMemorySpanExporter,
    )
    from opentelemetry.trace import SpanKind, StatusCode

    from naas_abi_sdk import telemetry

    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(telemetry, "_tracer", lambda: provider.get_tracer("test"))

    trigger_headers = {}
    with telemetry.client_span(
        job_subjects(PROJECT, MODULE, "ingest").trigger, trigger_headers
    ):
        pass

    async def failing(ctx):
        raise RuntimeError("upstream 503")

    msg = Msg()
    msg.headers = {**msg.headers, **trigger_headers}
    msg.subject = job_subjects(PROJECT, MODULE, "ingest").trigger
    _run(_host(), JobDescriptor("ingest"), failing, msg)

    trigger, run = exporter.get_finished_spans()
    assert run.name == "job ingest" and run.kind is SpanKind.CONSUMER
    assert run.context.trace_id == trigger.context.trace_id
    assert run.attributes["abi.job.run_id"] == "ingest:7"
    assert run.status.status_code is StatusCode.ERROR


def test_manual_triggers_carry_the_callers_trace(monkeypatch):
    from naas_abi_sdk.jobs import JobProxy

    published = []

    class _JS:
        async def publish(self, subject, payload, headers=None, stream=None):
            published.append(dict(headers or {}))
            return SimpleNamespace(seq=3, duplicate=None)

    class _NC:
        async def request(self, *args, **kwargs):  # no engine answers
            from nats.errors import NoRespondersError

            raise NoRespondersError

        max_payload = 1024 * 1024

        def jetstream(self):
            return _JS()

    class _Transport:
        timeout = 1.0

        async def access_token(self):
            return "token"

        async def connect(self):
            return _NC()

    monkeypatch.setattr(
        "naas_abi_sdk.jobs.client_span",
        lambda subject, headers: _inject(headers),
    )
    asyncio.run(
        JobProxy(_Transport(), PROJECT, MODULE, JobDescriptor("ingest")).trigger({})
    )

    assert published[0]["traceparent"] == "00-" + "a" * 32 + "-" + "b" * 16 + "-01"
    assert published[0][TRIGGER_HEADER] == "manual"


def _inject(headers):
    import contextlib

    headers["traceparent"] = "00-" + "a" * 32 + "-" + "b" * 16 + "-01"
    return contextlib.nullcontext()


def test_a_run_records_when_its_trigger_fired():
    docs = Documents()
    fired = datetime(2026, 10, 2, 6, 0, 0, tzinfo=timezone.utc)
    seen = []

    async def handler(ctx):
        seen.append(ctx.fired_at)

    msg = Msg(trigger="schedule")
    msg.metadata.timestamp = fired
    _run(_host(docs), JobDescriptor("ingest"), handler, msg)

    run = docs.run("ingest:7")
    assert run["fired_at"] == fired.isoformat()
    # The handler is told too: a job's own work can name the time its trigger was due.
    assert seen == [fired.isoformat()]
    assert run["trace_id"] == ""  # no tracer configured


def test_fired_at_falls_back_to_now_without_a_message_timestamp():
    docs = Documents()

    async def handler(ctx):
        return None

    before = datetime.now(timezone.utc)
    _run(_host(docs), JobDescriptor("ingest"), handler, Msg())

    fired_at = datetime.fromisoformat(docs.run("ingest:7")["fired_at"])
    assert before <= fired_at <= datetime.now(timezone.utc)


def test_a_run_records_the_trace_of_its_consumer_span(monkeypatch):
    pytest = __import__("pytest")
    pytest.importorskip("opentelemetry.sdk")
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
        InMemorySpanExporter,
    )

    from naas_abi_sdk import telemetry

    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(telemetry, "_tracer", lambda: provider.get_tracer("test"))
    docs = Documents()

    async def handler(ctx):
        return None

    msg = Msg()
    msg.subject = job_subjects(PROJECT, MODULE, "ingest").trigger
    _run(_host(docs), JobDescriptor("ingest"), handler, msg)

    (span,) = exporter.get_finished_spans()
    assert docs.run("ingest:7")["trace_id"] == format(span.context.trace_id, "032x")


# --- skipped runs, self-triggers, event filters, retention ------------------------------


def test_a_skipped_run_is_recorded_as_skipped_and_acked():
    docs = Documents()

    async def handler(ctx):
        ctx.skip("no new dumps")
        return {"checked": 2}

    msg = Msg()
    _run(_host(docs), JobDescriptor("ingest"), handler, msg)

    run = docs.run("ingest:7")
    assert run["status"] == "SKIPPED" and run["skip_reason"] == "no new dumps"
    assert run["result"] == {"checked": 2} and run["finished_at"]
    assert msg.calls == [("ack",)]


class _DedupJetStream:
    """Publishes like JetStream with message-id dedup: a repeated id answers the
    first message's sequence with duplicate=True."""

    def __init__(self):
        self.published: list[tuple[str, dict]] = []
        self.ids: dict[str, int] = {}

    async def publish(self, subject, payload=b"", headers=None, stream=None):
        headers = dict(headers or {})
        msg_id = headers.get("Nats-Msg-Id")
        if msg_id in self.ids:
            return SimpleNamespace(seq=self.ids[msg_id], duplicate=True)
        self.published.append((subject, headers))
        if msg_id:
            self.ids[msg_id] = len(self.published)
        return SimpleNamespace(seq=len(self.published), duplicate=False)


def _publishing_host(js, docs=None):
    class _NC:
        async def request(self, *args, **kwargs):  # no engine answers
            from nats.errors import NoRespondersError

            raise NoRespondersError

        max_payload = 1024 * 1024

        def jetstream(self):
            return js

    class _T:
        timeout = 1.0

        async def access_token(self):
            return "token"

        async def connect(self):
            return _NC()

    async def handler(ctx):
        return None

    return JobHost(
        _T(),
        docs or Documents(),
        MODULE,
        PROJECT,
        {"ingest": (JobDescriptor("ingest"), handler)},
        instance_id="i-1",
    )


def test_a_host_triggers_its_own_jobs_once_per_idempotency_key():
    import pytest

    js = _DedupJetStream()
    host = _publishing_host(js)

    async def scenario():
        first = await host.trigger("ingest", {"run": "r1"}, idempotency_key="r1")
        again = await host.trigger("ingest", {"run": "r1"}, idempotency_key="r1")
        other = await host.trigger("ingest")
        return first, again, other

    first, again, other = asyncio.run(scenario())

    assert (first.duplicate, again.duplicate, other.duplicate) == (False, True, False)
    assert first.run_id == again.run_id == "ingest:1" and other.run_id == "ingest:2"
    assert len(js.published) == 2
    subject, headers = js.published[0]
    assert subject == job_subjects(PROJECT, MODULE, "ingest").trigger
    assert bool(headers["Nats-Msg-Id"]) and headers[TRIGGER_HEADER] == "manual"
    assert "Nats-Msg-Id" not in js.published[1][1]
    with pytest.raises(ValueError):
        asyncio.run(host.trigger("someone_elses_job"))


def test_an_event_filter_keeps_irrelevant_events_from_triggering():
    js = JetStream()
    puts = OnEvent("evt.abc.>", filter={"prefix": {"prefix": "naas/"}})
    descriptor = JobDescriptor("on_put", triggers=(puts,))

    def event(prefix, event_id):
        return SimpleNamespace(
            subject=f"evt.abc.{event_id}",
            data=json.dumps({"prefix": prefix, "key": "a.csv"}).encode(),
        )

    async def scenario():
        host = _host()
        await host.bridge_event(js, descriptor, event("other/", "ev-1"), puts)
        await host.bridge_event(js, descriptor, event("naas/mercury", "ev-2"), puts)

    asyncio.run(scenario())

    assert [json.loads(p)["subject"] for _, p, _ in js.published] == ["evt.abc.ev-2"]


class QueryDocuments(Documents):
    """Documents with the queries retention uses: find (eq, in, lt; order_by;
    limit), count and delete."""

    @staticmethod
    def _matches(data, where):
        for field, op, value in where:
            actual = data.get(field)
            if op == "eq" and actual != value:
                return False
            if op == "in" and actual not in value:
                return False
            if op == "lt" and not (actual is not None and actual < value):
                return False
        return True

    def _select(self, collection, where):
        return [
            d
            for (c, _), d in self.data.items()
            if c == collection and self._matches(d.data, where)
        ]

    async def find(
        self, collection, *, where=(), order_by=None, limit=100, cursor=None
    ):
        from naas_abi_sdk.services.models import Page

        items = self._select(collection, where)
        if order_by:
            field, direction = order_by
            items.sort(
                key=lambda d: d.data.get(field) or "", reverse=direction == "desc"
            )
        return Page(items[:limit], None)

    async def count(self, collection, where=()):
        return len(self._select(collection, where))

    async def delete(self, collection, id, *, if_version=None):
        current = self.data.get((collection, id))
        if current is None:
            raise DocumentNotFound("NOT_FOUND", id)
        if if_version is not None and current.version != if_version:
            raise VersionConflict("VERSION_CONFLICT", id)
        del self.data[(collection, id)]

    def ids(self):
        return sorted(i for (c, i) in self.data if c == runs_collection(PROJECT))


def _seed(docs, job, n, status, finished_at):
    run_id = f"{job}:{n}"
    docs.data[(runs_collection(PROJECT), run_id)] = Document(
        id=run_id,
        data={
            "job": job,
            "run_id": run_id,
            "status": status,
            **({"finished_at": finished_at.isoformat()} if finished_at else {}),
        },
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
        version=1,
    )


def test_retention_drops_old_and_excess_finished_runs_never_active_ones():
    from naas_abi_sdk.jobs import JobRetention

    docs = QueryDocuments()
    now = datetime(2026, 10, 4, 12, 0, tzinfo=timezone.utc)
    _seed(docs, "ingest", 1, "SUCCEEDED", now - timedelta(days=8))  # too old
    _seed(docs, "ingest", 2, "FAILED", now - timedelta(days=1))
    _seed(docs, "ingest", 3, "SKIPPED", now - timedelta(hours=2))  # skipped, stale
    _seed(docs, "ingest", 4, "SKIPPED", now - timedelta(minutes=10))
    _seed(docs, "ingest", 5, "RUNNING", None)  # active: never touched
    _seed(docs, "ingest", 6, "RETRYING", None)
    for n in range(10, 15):  # 5 recent finished runs of another job, cap 3
        _seed(docs, "digest", n, "SUCCEEDED", now - timedelta(minutes=60 - n))
    retention = JobRetention(
        max_age=timedelta(days=7),
        skipped_max_age=timedelta(hours=1),
        max_runs_per_job=3,
    )
    host = JobHost(
        _Transport(),
        docs,
        MODULE,
        PROJECT,
        {
            "ingest": (JobDescriptor("ingest"), None),
            "digest": (JobDescriptor("digest"), None),
        },
        retention=retention,
    )

    deleted = asyncio.run(host.prune(now=now))

    assert docs.ids() == sorted(
        [
            "ingest:2",
            "ingest:4",
            "ingest:5",
            "ingest:6",
            "digest:12",
            "digest:13",
            "digest:14",
        ]
    )
    assert deleted == 4


def test_retention_work_per_pass_is_bounded():
    from naas_abi_sdk.jobs import JobRetention

    docs = QueryDocuments()
    now = datetime(2026, 10, 4, 12, 0, tzinfo=timezone.utc)
    for n in range(25):
        _seed(docs, "tick", n, "SKIPPED", now - timedelta(days=1))
    host = JobHost(
        _Transport(),
        docs,
        MODULE,
        PROJECT,
        {"tick": (JobDescriptor("tick"), None)},
        retention=JobRetention(batch=10),
    )

    assert asyncio.run(host.prune(now=now)) == 10
    assert asyncio.run(host.prune(now=now)) == 10
    assert asyncio.run(host.prune(now=now)) == 5
    assert docs.ids() == []


def test_a_run_records_its_heartbeats():
    docs = Documents()

    async def handler(ctx):
        await asyncio.sleep(0.12)

    _run(_host(docs, heartbeat_seconds=0.03), JobDescriptor("long"), handler, Msg())

    run = docs.run("long:7")
    assert run["heartbeat_at"] > run["started_at"]


def _seed_running(
    docs,
    n,
    last_seen,
    *,
    attempt=1,
    max_attempts=1,
    field="heartbeat_at",
    trigger_expires=None,
):
    run_id = f"sync:{n}"
    docs.data[(runs_collection(PROJECT), run_id)] = Document(
        id=run_id,
        data={
            "job": "sync",
            "run_id": run_id,
            "status": "RUNNING",
            "attempt": attempt,
            "max_attempts": max_attempts,
            "started_at": last_seen.isoformat(),
            field: last_seen.isoformat(),
            **(
                {"trigger_expires_at": trigger_expires.isoformat()}
                if trigger_expires
                else {}
            ),
        },
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
        version=1,
    )


def test_a_run_lost_with_its_host_on_its_last_attempt_is_failed():
    docs = QueryDocuments()
    now = datetime(2026, 10, 4, 12, 0, tzinfo=timezone.utc)
    _seed_running(docs, 1, now - timedelta(minutes=30))  # lost: nothing redelivers it
    _seed_running(docs, 2, now - timedelta(minutes=1))  # alive elsewhere
    # Attempts left: JetStream redelivers it, the next attempt updates the record.
    _seed_running(docs, 3, now - timedelta(minutes=30), max_attempts=3)
    # Recorded before heartbeats were: its start time is its last sign of life.
    _seed_running(docs, 4, now - timedelta(minutes=30), field="started_at")
    _seed_running(docs, 5, now - timedelta(minutes=30))  # running on this host
    host = JobHost(
        None,  # the reaper reads no stream
        docs,
        MODULE,
        PROJECT,
        {"sync": (JobDescriptor("sync"), None)},
        lost_after_seconds=300,
    )
    host._running["sync:5"] = object()

    assert asyncio.run(host.reap_lost_runs(now=now)) == 2

    for lost in ("sync:1", "sync:4"):
        run = docs.run(lost)
        assert run["status"] == "FAILED"
        assert run["finished_at"] == now.isoformat()
        assert "no heartbeat since" in run["error"]
    for alive in ("sync:2", "sync:3", "sync:5"):
        assert docs.run(alive)["status"] == "RUNNING"


def test_a_lost_run_updated_meanwhile_is_left_alone():
    docs = QueryDocuments()
    now = datetime(2026, 10, 4, 12, 0, tzinfo=timezone.utc)
    _seed_running(docs, 1, now - timedelta(minutes=30))
    host = JobHost(
        _Transport(), docs, MODULE, PROJECT, {"sync": (JobDescriptor("sync"), None)}
    )
    original_find = docs.find

    async def find_then_heartbeat(*args, **kwargs):
        page = await original_find(*args, **kwargs)
        # Its host sends a heartbeat between the read and the write.
        await docs.put(
            runs_collection(PROJECT),
            "sync:1",
            {**docs.run("sync:1"), "heartbeat_at": now.isoformat()},
        )
        return page

    docs.find = find_then_heartbeat

    assert asyncio.run(host.reap_lost_runs(now=now)) == 0
    assert docs.run("sync:1")["status"] == "RUNNING"


@pytest.mark.parametrize("event_ids", [None, ("event-1", "event-2")])
def test_event_dedup_is_scoped_to_modules_and_individual_events(event_ids):
    js = _DedupJetStream()
    hosts = [_host(), _host()]
    hosts[1].module_id = "acme.other"

    async def scenario():
        for host in hosts:
            for n in range(2):
                msg = SimpleNamespace(
                    subject="evt.review.put",
                    data=json.dumps({"n": n}).encode(),
                    headers={"Nats-Msg-Id": event_ids[n]} if event_ids else {},
                )
                await host.bridge_event(js, JobDescriptor("on_put"), msg)
                if event_ids:
                    await host.bridge_event(js, JobDescriptor("on_put"), msg)

    asyncio.run(scenario())
    assert len(js.published) == 4


@pytest.mark.parametrize("blocked", [False, True])
def test_progress_write_failure_does_not_stop_acknowledgement_renewal(blocked, caplog):
    class FailingProgress(Documents):
        async def put(self, collection, id, data, **kwargs):
            if data["status"] == "RUNNING" and "logs" in data:
                if blocked:
                    await asyncio.Event().wait()
                raise RuntimeError("store unavailable")
            return await super().put(collection, id, data, **kwargs)

    docs = FailingProgress()
    msg = Msg()

    async def handler(ctx):
        await asyncio.sleep(0.1)
        return "done"

    _run(_host(docs, heartbeat_seconds=0.01), JobDescriptor("long"), handler, msg)
    assert msg.calls.count(("in_progress",)) >= 5
    assert docs.run("long:7")["status"] == "SUCCEEDED"
    if not blocked:
        assert "Job progress persistence failed" in caplog.text


def test_heartbeat_failure_stops_and_retries_the_handler(caplog):
    stopped = []

    class FailedRenewal(Msg):
        async def in_progress(self):
            raise RuntimeError("broker unavailable")

    async def handler(ctx):
        try:
            await asyncio.Event().wait()
        finally:
            stopped.append(True)

    docs = Documents()
    msg = FailedRenewal()
    _run(
        _host(docs, heartbeat_seconds=0.01),
        JobDescriptor("long", max_attempts=2),
        handler,
        msg,
    )
    assert stopped == [True]
    assert docs.run("long:7")["status"] == "RETRYING"
    assert msg.calls == [("nak", 5)]
    assert "Job acknowledgement heartbeat failed" in caplog.text


@pytest.mark.parametrize(
    "outcome,retire", [("success", "ack"), ("failure", "term"), ("retry", "nak")]
)
def test_completion_is_saved_before_retiring_delivery(outcome, retire):
    docs = Documents()

    class CheckedRetirement(Msg):
        async def ack(self):
            assert docs.run("ingest:7")["status"] == "SUCCEEDED"
            await super().ack()

        async def term(self):
            assert docs.run("ingest:7")["status"] == "FAILED"
            await super().term()

        async def nak(self, delay=None):
            assert docs.run("ingest:7")["status"] == "RETRYING"
            await super().nak(delay)

    async def handler(ctx):
        if outcome != "success":
            raise RuntimeError("failed")
        return 42

    msg = CheckedRetirement()
    _run(
        _host(docs),
        JobDescriptor("ingest", max_attempts=2 if outcome == "retry" else 1),
        handler,
        msg,
    )
    assert msg.calls[-1][0] == retire


def test_completion_outage_keeps_the_result_and_heartbeat_while_retrying():
    class CompletionOutage(Documents):
        failures = 3

        async def put(self, collection, id, data, **kwargs):
            if data["status"] == "SUCCEEDED" and self.failures:
                self.failures -= 1
                raise RuntimeError("store unavailable")
            return await super().put(collection, id, data, **kwargs)

    docs = CompletionOutage()
    msg = Msg()
    calls = []

    async def handler(ctx):
        calls.append(True)
        return {"answer": 42}

    _run(_host(docs, heartbeat_seconds=0.01), JobDescriptor("ingest"), handler, msg)
    assert calls == [True]
    assert msg.calls.count(("in_progress",)) >= 2
    assert msg.calls[-1] == ("ack",)
    assert docs.run("ingest:7")["result"] == {"answer": 42}


@pytest.mark.parametrize("blocked", [False, True])
def test_completion_delay_keeps_a_live_run_safe_from_another_replicas_reaper(
    monkeypatch, blocked
):
    from naas_abi_sdk import job_host

    async def scenario():
        now = datetime(2026, 10, 4, 12, 0, tzinfo=timezone.utc)
        monkeypatch.setattr(job_host, "_now", lambda: now.isoformat())
        completing = asyncio.Event()
        refreshed = asyncio.Event()
        release = asyncio.Event()

        class DelayedCompletion(QueryDocuments):
            async def put(self, collection, id, data, **kwargs):
                if data["status"] == "SUCCEEDED" and not release.is_set():
                    completing.set()
                    if blocked:
                        await release.wait()
                    else:
                        raise RuntimeError("completion unavailable")
                doc = await super().put(collection, id, data, **kwargs)
                if data["status"] == "RUNNING" and "logs" in data:
                    refreshed.set()
                return doc

        docs = DelayedCompletion()
        descriptor = JobDescriptor("ingest", max_attempts=1)
        host = _host(docs, heartbeat_seconds=0.01)
        replica = _host(docs)
        replica.handlers = {"ingest": (descriptor, None)}
        msg = Msg()

        async def handler(ctx):
            ctx.log("done")
            return 42

        task = asyncio.create_task(host.handle(descriptor, handler, msg))
        try:
            await asyncio.wait_for(completing.wait(), 1)
            now += timedelta(minutes=6)
            await asyncio.wait_for(refreshed.wait(), 1)
            assert docs.run("ingest:7")["heartbeat_at"] == now.isoformat()
            assert await replica.reap_lost_runs(now=now) == 0
            assert docs.run("ingest:7")["status"] == "RUNNING"
            release.set()
            await asyncio.wait_for(task, 1)
            assert docs.run("ingest:7")["status"] == "SUCCEEDED"
            assert docs.run("ingest:7")["result"] == 42
            assert docs.run("ingest:7")["logs"] == ["done"]
            assert msg.calls[-1] == ("ack",)
        finally:
            release.set()
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())


def test_a_progress_write_racing_completion_does_not_modify_the_finished_record():
    async def scenario():
        entered, release = asyncio.Event(), asyncio.Event()

        class DelayedProgress(Documents):
            async def put(self, collection, id, data, **kwargs):
                if data["status"] == "RUNNING" and "logs" in data:
                    entered.set()
                    await release.wait()
                return await super().put(collection, id, data, **kwargs)

        docs = DelayedProgress()
        host = _host(docs, heartbeat_seconds=0.01)
        await host._save("ingest:7", {"status": "RUNNING"})
        context = SimpleNamespace(run_id="ingest:7", logs=["old"])
        progress = asyncio.create_task(host._persist_progress(context))
        try:
            await asyncio.wait_for(entered.wait(), 1)
            await host._save(
                "ingest:7", {"status": "SUCCEEDED", "logs": ["final"], "result": 42}
            )
            snapshot = await docs.get(host.collection, "ingest:7")
            release.set()
            # Let the in-flight write retry its CAS and subsequent heartbeats run.
            await asyncio.sleep(0.04)
            assert await docs.get(host.collection, "ingest:7") == snapshot
        finally:
            release.set()
            progress.cancel()
            await asyncio.gather(progress, return_exceptions=True)

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "status", ["SUCCEEDED", "SKIPPED", "CANCELLED", "FAILED", "TIMED_OUT"]
)
def test_retirement_outage_redelivery_keeps_completion_without_reexecuting(status):
    docs = Documents()
    _seed(docs, "ingest", 7, status, datetime.now(timezone.utc))
    snapshot = dict(docs.run("ingest:7"))

    class FailedRetirement(Msg):
        async def ack(self):
            raise RuntimeError("broker unavailable")

        async def term(self):
            raise RuntimeError("broker unavailable")

    async def handler(ctx):
        pytest.fail("Completed delivery must not execute again")

    host = _host(docs)
    with pytest.raises(RuntimeError, match="broker unavailable"):
        _run(host, JobDescriptor("ingest"), handler, FailedRetirement())
    msg = Msg(attempt=2)
    _run(host, JobDescriptor("ingest"), handler, msg)
    assert docs.run("ingest:7") == snapshot
    assert msg.calls == [
        ("ack",) if status in ("SUCCEEDED", "SKIPPED", "CANCELLED") else ("term",)
    ]


def test_cas_exhaustion_does_not_silently_allow_execution():
    class ConflictingDocuments(Documents):
        async def put(self, *args, **kwargs):
            raise VersionConflict("VERSION_CONFLICT", "contended")

    async def handler(ctx):
        pytest.fail("A run must be saved before it starts")

    msg = Msg()
    _run(_host(ConflictingDocuments()), JobDescriptor("ingest"), handler, msg)
    assert msg.calls == [("nak", 5)]  # redelivered later, no attempt used


@pytest.mark.parametrize("failed", [False, True])
def test_retirement_failure_after_execution_preserves_the_saved_result(failed):
    docs = Documents()
    executions = []

    class FailedRetirement(Msg):
        async def ack(self):
            raise RuntimeError("ack unavailable")

        async def term(self):
            raise RuntimeError("term unavailable")

    async def handler(ctx):
        executions.append(True)
        if failed:
            raise ValueError("handler failed")
        return {"answer": 42}

    host = _host(docs)
    with pytest.raises(RuntimeError):
        _run(host, JobDescriptor("ingest"), handler, FailedRetirement())
    snapshot = dict(docs.run("ingest:7"))
    assert snapshot["status"] == ("FAILED" if failed else "SUCCEEDED")
    if not failed:
        assert snapshot["result"] == {"answer": 42}
    _run(host, JobDescriptor("ingest"), handler, Msg(attempt=2))
    assert executions == [True]
    assert docs.run("ingest:7") == snapshot


def test_shutdown_during_completion_outage_leaves_delivery_unacknowledged():
    class CompletionOutage(Documents):
        async def put(self, collection, id, data, **kwargs):
            if data["status"] == "SUCCEEDED":
                host._closing = True
                raise RuntimeError("store unavailable")
            return await super().put(collection, id, data, **kwargs)

    docs = CompletionOutage()
    host = _host(docs)
    msg = Msg()

    async def handler(ctx):
        return 42

    with pytest.raises(RuntimeError, match="store unavailable"):
        _run(host, JobDescriptor("ingest"), handler, msg)
    assert msg.calls == []
    assert not host._running and not host._work


def test_manual_idempotency_keys_do_not_suppress_other_modules_jobs():
    js = _DedupJetStream()
    hosts = [_publishing_host(js), _publishing_host(js)]
    hosts[1].module_id = "acme.other"

    async def scenario():
        for host in hosts:
            await host.trigger("ingest", idempotency_key="same")
            await host.trigger("ingest", idempotency_key="same")

    asyncio.run(scenario())
    assert len(js.published) == 2


def test_drain_stops_new_fetches_and_lets_the_running_job_finish():
    async def scenario():
        from unittest.mock import AsyncMock

        from naas_abi_sdk.job_host import JobHost

        host = JobHost(AsyncMock(), AsyncMock(), "acme", "default", {})
        release = asyncio.Event()

        async def job():
            await release.wait()

        host._tasks.add(asyncio.create_task(job()))

        async def consume():
            await asyncio.Event().wait()

        consumer = asyncio.create_task(consume())
        host._consumers.append(consumer)
        draining = asyncio.create_task(host.drain(1))
        await asyncio.sleep(0)
        assert host._draining is True
        release.set()
        await draining
        assert consumer.done()

    asyncio.run(scenario())


# --- expired triggers, recreated streams, store outages ---------------------------------


def _expiring(attempt=1, *, age, ttl):
    msg = Msg(attempt=attempt)
    msg.metadata.timestamp = datetime.now(timezone.utc) - timedelta(seconds=age)
    msg.headers["Nats-TTL"] = ttl
    return msg


@pytest.mark.parametrize(
    "age,ttl",
    [
        (10, "5s"),  # already gone
        (0, "3s"),  # gone before its 5 s backoff ends
        (0, "2"),  # TTLs in plain seconds too
    ],
)
def test_a_trigger_expiring_before_its_retry_fails_the_run(age, ttl):
    docs = Documents()

    async def handler(ctx):
        raise RuntimeError("upstream 503")

    msg = _expiring(age=age, ttl=ttl)
    _run(
        _host(docs, backoff_base_seconds=5),
        JobDescriptor("ingest", max_attempts=3),
        handler,
        msg,
    )

    run = docs.run("ingest:7")
    assert run["status"] == "FAILED" and run["finished_at"]
    assert run["error"].startswith("Trigger expired before it could be retried")
    assert "upstream 503" in run["error"]
    assert msg.calls == [("term",)]


def test_a_trigger_alive_after_its_backoff_is_retried_with_a_retry_time():
    docs = Documents()

    async def handler(ctx):
        raise RuntimeError("upstream 503")

    before = datetime.now(timezone.utc)
    msg = _expiring(age=0, ttl="1h")
    _run(
        _host(docs, backoff_base_seconds=5),
        JobDescriptor("ingest", max_attempts=3),
        handler,
        msg,
    )

    run = docs.run("ingest:7")
    assert run["status"] == "RETRYING" and msg.calls == [("nak", 5)]
    retry_at = datetime.fromisoformat(run["retry_at"])
    assert before + timedelta(seconds=5) <= retry_at
    assert run["sequence"] == 7


def _seed_retrying(
    docs, n, retry_at, *, with_retry_at=True, trigger_expires=None, fired=None
):
    run_id = f"sync:{n}"
    docs.data[(runs_collection(PROJECT), run_id)] = Document(
        id=run_id,
        data={
            "job": "sync",
            "run_id": run_id,
            "status": "RETRYING",
            "attempt": 1,
            "max_attempts": 3,
            "started_at": (retry_at - timedelta(seconds=30)).isoformat(),
            "heartbeat_at": (retry_at - timedelta(seconds=5)).isoformat(),
            **({"retry_at": retry_at.isoformat()} if with_retry_at else {}),
            **(
                {"trigger_expires_at": trigger_expires.isoformat()}
                if trigger_expires
                else {}
            ),
            **(
                {"fired_at": fired.isoformat(), "trigger": {"kind": "event"}}
                if fired
                else {}
            ),
        },
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
        version=1,
    )


def test_runs_whose_trigger_expired_before_redelivery_are_failed():
    docs = QueryDocuments()
    now = datetime(2026, 10, 4, 12, 0, tzinfo=timezone.utc)
    stale, fresh = now - timedelta(minutes=30), now - timedelta(minutes=1)
    gone, there = now - timedelta(seconds=1), now + timedelta(hours=1)
    # RETRYING past its retry time: redelivered while its trigger exists.
    _seed_retrying(docs, 1, now - timedelta(minutes=2), trigger_expires=gone)
    _seed_retrying(docs, 2, now - timedelta(minutes=2), trigger_expires=there)
    _seed_retrying(docs, 3, now + timedelta(minutes=2), trigger_expires=gone)
    # Recorded before retry_at: its last heartbeat stands in.
    _seed_retrying(
        docs, 5, now - timedelta(minutes=2), with_retry_at=False, trigger_expires=gone
    )
    # RUNNING with attempts left: its host stopped, nothing redelivers it.
    _seed_running(docs, 4, stale, max_attempts=3, trigger_expires=gone)
    _seed_running(docs, 6, fresh, max_attempts=3, trigger_expires=gone)  # alive
    _seed_running(docs, 7, stale, max_attempts=3, trigger_expires=there)
    _seed_running(docs, 8, stale, max_attempts=3, trigger_expires=gone)  # here
    # Recorded before trigger_expires_at: its kind's longest TTL (an event's
    # trigger lives 24 hours) from when it fired.
    _seed_retrying(docs, 9, now - timedelta(minutes=2), fired=now - timedelta(days=2))
    _seed_retrying(docs, 10, now - timedelta(minutes=2), fired=now - timedelta(hours=2))
    host = JobHost(
        None,  # read from the runs, never from the stream
        docs,
        MODULE,
        PROJECT,
        {"sync": (JobDescriptor("sync", max_attempts=3), None)},
        lost_after_seconds=300,
    )
    host._running["sync:8"] = object()

    assert asyncio.run(host.reap_lost_runs(now=now)) == 4

    for gone in ("sync:1", "sync:5", "sync:9"):
        run = docs.run(gone)
        assert run["status"] == "FAILED" and run["finished_at"] == now.isoformat()
        assert run["error"] == "Trigger expired before it could be retried"
    run = docs.run("sync:4")
    assert run["status"] == "FAILED"
    assert "no heartbeat since" in run["error"] and "expired" in run["error"]
    for waiting in ("sync:2", "sync:3", "sync:10"):
        assert docs.run(waiting)["status"] == "RETRYING"
    for alive in ("sync:6", "sync:7", "sync:8"):
        assert docs.run(alive)["status"] == "RUNNING"


@pytest.mark.parametrize("status", ["SUCCEEDED", "FAILED", "RUNNING"])
def test_a_recreated_stream_reusing_a_sequence_starts_a_new_run(status):
    docs = Documents()
    old = datetime(2026, 9, 1, tzinfo=timezone.utc)
    _seed(docs, "ingest", 7, status, old)
    docs.data[(runs_collection(PROJECT), "ingest:7")].data.update(
        fired_at=old.isoformat(), result={"old": True}, attempt=1, skip_reason="x"
    )
    executions = []

    async def handler(ctx):
        executions.append(ctx.attempt)
        return {"new": True}

    msg = Msg(payload={"n": 2})
    msg.metadata.timestamp = datetime.now(timezone.utc)
    _run(_host(docs), JobDescriptor("ingest"), handler, msg)

    run = docs.run("ingest:7")
    assert executions == [1]
    assert run["status"] == "SUCCEEDED" and run["result"] == {"new": True}
    assert run["fired_at"] == msg.metadata.timestamp.isoformat()
    assert run["payload"] == {"n": 2} and "skip_reason" not in run
    assert msg.calls == [("ack",)]


def test_a_redelivered_trigger_matching_its_finished_run_is_retired():
    docs = Documents()
    fired = datetime(2026, 10, 2, 6, 0, tzinfo=timezone.utc)
    _seed(docs, "ingest", 7, "SUCCEEDED", fired)
    docs.data[(runs_collection(PROJECT), "ingest:7")].data["fired_at"] = (
        fired.isoformat()
    )

    async def handler(ctx):
        pytest.fail("A finished run must not execute again")

    msg = Msg(attempt=2)
    msg.metadata.timestamp = fired
    _run(_host(docs), JobDescriptor("ingest"), handler, msg)

    assert msg.calls == [("ack",)]


@pytest.mark.parametrize("failing", ["get", "put"])
def test_a_store_outage_before_the_run_defers_the_delivery_without_an_attempt(
    failing, caplog
):
    class Outage(Documents):
        down = True

        async def get(self, collection, id):
            if self.down and failing == "get":
                raise RuntimeError("store unavailable")
            return await super().get(collection, id)

        async def put(self, collection, id, data, **kwargs):
            if self.down and failing == "put":
                raise RuntimeError("store unavailable")
            return await super().put(collection, id, data, **kwargs)

    docs = Outage()
    attempts = []

    async def handler(ctx):
        attempts.append(ctx.attempt)
        return "done"

    host = _host(docs, backoff_base_seconds=5)
    descriptor = JobDescriptor("ingest")  # one attempt
    first, second = Msg(attempt=1), Msg(attempt=2)
    _run(host, descriptor, handler, first)
    _run(host, descriptor, handler, second)  # still down
    docs.down = False
    third = Msg(attempt=3)
    _run(host, descriptor, handler, third)

    assert first.calls == [("nak", 5)] and second.calls == [("nak", 10)]
    assert attempts == [1]
    run = docs.run("ingest:7")
    assert run["status"] == "SUCCEEDED" and run["attempt"] == 1
    assert third.calls == [("ack",)]
    errors = [r for r in caplog.records if r.levelname == "ERROR"]
    assert len(errors) == 2 and "ingest:7" in errors[0].getMessage()


def test_a_delivery_after_the_last_attempt_is_terminated_not_run():
    docs = Documents()
    docs.data[(runs_collection(PROJECT), "ingest:7")] = Document(
        id="ingest:7",
        data={"job": "ingest", "status": "RUNNING", "attempt": 2, "max_attempts": 2},
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
        version=1,
    )

    async def handler(ctx):
        pytest.fail("Its attempts are used up")

    msg = Msg(attempt=5)
    _run(_host(docs), JobDescriptor("ingest", max_attempts=2), handler, msg)

    assert msg.calls == [("term",)]
    assert docs.run("ingest:7")["status"] == "RUNNING"  # the reaper's to fail


def test_consumers_leave_attempts_to_the_host():
    added = []

    class _JS:
        async def stream_info(self, name):
            return SimpleNamespace(
                config=SimpleNamespace(
                    allow_msg_schedules=True,
                    allow_msg_ttl=True,
                    allow_direct=True,
                    allow_rollup_hdrs=False,
                )
            )

        async def add_consumer(self, stream, config):
            added.append(config)

        async def get_last_msg(self, stream, subject, direct=False):
            from nats.js.errors import NotFoundError

            raise NotFoundError(code=404, err_code=10037)

        async def publish(self, *args, **kwargs):
            return SimpleNamespace(seq=1, duplicate=None)

        async def purge_stream(self, name, subject=None):
            return None

        async def pull_subscribe_bind(self, durable, stream):
            return SimpleNamespace()

    class _NC:
        async def request(self, *args, **kwargs):  # no engine answers
            from nats.errors import NoRespondersError

            raise NoRespondersError

        def jetstream(self):
            return _JS()

        async def subscribe(self, subject, cb=None, queue=""):
            return SimpleNamespace(unsubscribe=lambda: asyncio.sleep(0))

    class _T:
        timeout = 1.0

        async def access_token(self):
            return "token"

        async def connect(self):
            return _NC()

    async def handler(ctx):
        return None

    async def scenario():
        host = JobHost(
            _T(),
            Documents(),
            MODULE,
            PROJECT,
            {"ingest": (JobDescriptor("ingest", max_attempts=3), handler)},
            retention=None,
        )
        host._consume = lambda *args: asyncio.sleep(0)
        host._upkeep = lambda: asyncio.sleep(0)
        await host.start()
        await host.close()

    asyncio.run(scenario())

    # Deliveries deferred during a store outage must not use up the attempts.
    assert added[0].max_deliver == -1


def test_prepare_only_creates_the_consumers_that_are_missing():
    calls = []
    existing = job_subjects(PROJECT, MODULE, "kept").consumer

    class _JS:
        async def stream_info(self, name):
            return SimpleNamespace(
                config=SimpleNamespace(
                    allow_msg_schedules=True,
                    allow_msg_ttl=True,
                    allow_direct=True,
                    allow_rollup_hdrs=False,
                )
            )

        async def consumer_info(self, stream, consumer):
            from nats.js.errors import NotFoundError

            if consumer != existing:
                raise NotFoundError(code=404, err_code=10014)
            return SimpleNamespace()

        async def add_consumer(self, stream, config):
            calls.append(("add", config.durable_name, config))

        def __getattr__(self, name):  # schedules, purges and fetches
            calls.append((name,))
            raise AssertionError(f"prepare must not call {name}")

    class _NC:
        async def request(self, *args, **kwargs):  # no engine answers
            from nats.errors import NoRespondersError

            raise NoRespondersError

        def jetstream(self):
            return _JS()

    class _T:
        timeout = 1.0

        async def access_token(self):
            return "token"

        async def connect(self):
            return _NC()

    async def handler(ctx):
        return None

    jobs = {
        name: (JobDescriptor(name, triggers=(Every("1h"),), max_concurrency=2), handler)
        for name in ("kept", "added")
    }
    host = JobHost(_T(), Documents(), MODULE, PROJECT, jobs, retention=None)
    asyncio.run(host.prepare())

    added = job_subjects(PROJECT, MODULE, "added")
    assert [call[:2] for call in calls] == [("add", added.consumer)]
    config = calls[0][2]
    assert config.filter_subject == added.trigger
    assert (config.max_ack_pending, config.max_deliver) == (2, -1)
    assert not host._consumers and not host._loops


def test_a_long_completion_outage_is_logged_as_an_error(caplog):
    class CompletionOutage(Documents):
        failures = 8

        async def put(self, collection, id, data, **kwargs):
            if data["status"] == "SUCCEEDED" and self.failures:
                self.failures -= 1
                raise RuntimeError("store unavailable")
            return await super().put(collection, id, data, **kwargs)

    async def handler(ctx):
        return 42

    msg = Msg()
    host = _host(
        CompletionOutage(), heartbeat_seconds=0.01, completion_error_after_seconds=0.03
    )
    _run(host, JobDescriptor("ingest"), handler, msg)

    levels = [r.levelname for r in caplog.records if "ingest:7" in r.getMessage()]
    assert levels[0] == "WARNING" and levels[-1] == "ERROR"
    assert msg.calls[-1] == ("ack",)


# -- who may trigger and cancel ----------------------------------------------------


class _Authorizer:
    """Discovery's answer for a caller: refuse, or fail, as told; ``run_as``:
    the context an allowed trigger's run executes in."""

    def __init__(self, error=None, only=None, run_as=None):
        self.error, self.only, self.calls = error, only, []
        self.run_as = run_as

    async def __call__(self, operation, job, run_id, headers, stored_at):
        self.calls.append((operation, job, run_id, dict(headers)))
        if self.error is not None and self.only in (None, operation):
            raise self.error
        return self.run_as if operation == "trigger" else None


def test_a_manual_trigger_runs_once_its_caller_is_authorized():
    docs, authorize = Documents(), _Authorizer()
    msg = Msg()
    msg.headers["Nats-Auth-Token"] = "caller-token"

    async def handler(ctx):
        return "done"

    _run(_host(docs, authorize=authorize), JobDescriptor("ingest"), handler, msg)
    assert docs.run("ingest:7")["status"] == "SUCCEEDED"
    operation, job, run_id, headers = authorize.calls[0]
    assert (operation, job, run_id) == ("trigger", "ingest", "ingest:7")
    assert headers["Nats-Auth-Token"] == "caller-token"


def test_a_trigger_from_a_caller_without_a_policy_is_refused_and_never_runs():
    from naas_abi_sdk.transport import RPCError

    docs = Documents()
    authorize = _Authorizer(RPCError("JOB_NOT_FOUND", "ingest"))
    ran = []

    async def handler(ctx):
        ran.append(ctx)

    msg = Msg()
    _run(_host(docs, authorize=authorize), JobDescriptor("ingest"), handler, msg)
    run = docs.run("ingest:7")
    assert (run["status"], run["attempt"]) == ("FAILED", 0)
    assert "JOB_NOT_FOUND" in run["error"]
    assert ran == [] and msg.calls == [("term",)]


def test_a_trigger_discovery_could_not_answer_for_is_retried_later():
    from naas_abi_sdk.transport import RPCError

    docs = Documents()
    msg = Msg()
    host = _host(docs, authorize=_Authorizer(RPCError("UNAVAILABLE", "down")))

    async def handler(ctx):
        raise AssertionError("must not run")

    _run(host, JobDescriptor("ingest"), handler, msg)
    assert msg.calls[0][0] == "nak"
    assert (runs_collection(PROJECT), "ingest:7") not in docs.data


def test_a_trigger_stored_for_a_user_runs_for_them_on_every_attempt():
    from naas_abi_sdk.call_context import (
        CallContext,
        current_call_context,
        service_account,
        user,
    )

    for_bob = CallContext(
        principal=service_account("sa_module"), on_behalf_of=user("bob")
    )
    docs, authorize = Documents(), _Authorizer(run_as=for_bob)
    seen = []

    async def handler(ctx):
        seen.append(current_call_context())
        if len(seen) == 1:
            raise RuntimeError("upstream 503")
        return "done"

    host, descriptor = (
        _host(docs, authorize=authorize),
        JobDescriptor("ingest", max_attempts=2),
    )
    for attempt in (1, 2):
        _run(host, descriptor, handler, Msg(attempt=attempt))

    assert docs.run("ingest:7")["status"] == "SUCCEEDED"
    # Asked again on the retry: a right revoked since would stop it.
    assert [call[0] for call in authorize.calls] == ["trigger", "trigger"]
    assert [(c.principal.id, c.user) for c in seen] == [("sa_module", user("bob"))] * 2
    # Outside the run, nothing changed.
    assert current_call_context().user is None


def test_a_trigger_refused_on_a_retry_keeps_its_history_and_tells_waiters():
    from naas_abi_sdk.transport import RPCError

    docs, authorize = Documents(), _Authorizer()

    async def handler(ctx):
        ctx.log("tried once")
        raise RuntimeError("upstream 503")

    host, descriptor = (
        _host(docs, authorize=authorize),
        JobDescriptor("ingest", max_attempts=3),
    )
    _run(host, descriptor, handler, Msg(attempt=1, payload={"since": "monday"}))
    first = dict(docs.run("ingest:7"))
    assert first["status"] == "RETRYING"

    # The right is revoked before the retry.
    authorize.error = RPCError("PERMISSION_DENIED", "no longer")
    msg = Msg(attempt=2, payload={"since": "monday"})
    _run(host, descriptor, handler, msg)

    run = docs.run("ingest:7")
    assert run["status"] == "FAILED" and "PERMISSION_DENIED" in run["error"]
    assert run["finished_at"]
    # What attempt 1 recorded stays.
    for kept in ("attempt", "payload", "started_at", "logs", "retry_at"):
        assert run[kept] == first[kept], kept
    assert msg.calls == [("term",)]
    subject, body = host.transport.connection.published[-1]
    assert subject == job_subjects(PROJECT, MODULE, "ingest").done
    assert json.loads(body) == {"run_id": "ingest:7", "status": "FAILED"}


def test_scheduled_triggers_are_the_hosts_own():
    authorize = _Authorizer(AssertionError("not asked"))
    docs = Documents()

    async def handler(ctx):
        return "tick"

    _run(
        _host(docs, authorize=authorize),
        JobDescriptor("ingest"),
        handler,
        Msg(trigger="cron"),
    )
    assert docs.run("ingest:7")["status"] == "SUCCEEDED" and authorize.calls == []


def test_a_cancel_needs_its_callers_policy():
    from naas_abi_sdk.transport import RPCError

    docs = Documents()
    authorize = _Authorizer(RPCError("RUN_NOT_FOUND", "long:7"), only="cancel")
    host = _host(docs, authorize=authorize)
    host.handlers = {"long": (JobDescriptor("long"), None)}
    started = asyncio.Event()

    async def handler(ctx):
        started.set()
        await ctx.cancelled.wait()

    async def scenario():
        msg = Msg()
        task = asyncio.create_task(host.handle(JobDescriptor("long"), handler, msg))
        await started.wait()
        cancel = SimpleNamespace(data=b"long:7", headers={"Nats-Auth-Token": "t"})
        await host._on_cancel(cancel)
        assert not task.done()
        authorize.error = None
        await host._on_cancel(cancel)
        await task

    asyncio.run(scenario())
    assert docs.run("long:7")["status"] == "CANCELLED"
    assert [call[:3] for call in authorize.calls if call[0] == "cancel"] == [
        ("cancel", "long", "long:7")
    ] * 2


def test_a_trigger_fired_by_another_modules_schedule_is_dropped():
    # Any module may aim its own schedule at this trigger subject; the server
    # names the schedule that fired it (Nats-Scheduler), which a client cannot set.
    docs = Documents()

    async def handler(ctx):
        pytest.fail("A foreign schedule must not run the job")

    msg = Msg(trigger="schedule")
    msg.headers["Nats-Scheduler"] = job_subjects(PROJECT, "other", "x").schedule(0)
    _run(_host(docs), JobDescriptor("ingest"), handler, msg)

    assert msg.calls == [("term",)]
    assert docs.data == {}


def test_its_own_schedule_runs_and_a_claimed_schedule_kind_is_manual():
    docs = Documents()

    async def handler(ctx):
        return None

    own = Msg(sequence=1, trigger="schedule")
    own.headers["Nats-Scheduler"] = job_subjects(PROJECT, MODULE, "ingest").schedule(0)
    _run(_host(docs), JobDescriptor("ingest"), handler, own)
    claimed = Msg(sequence=2, trigger="schedule")  # published, not fired
    _run(_host(docs), JobDescriptor("ingest"), handler, claimed)

    assert docs.run("ingest:1")["trigger"]["kind"] == "schedule"
    assert docs.run("ingest:2")["trigger"]["kind"] == "manual"


# --- skip_if_running ---------------------------------------------------------------------


def _holder(docs, run_id, payload, *, status="RUNNING", heartbeat_at=None):
    """``run_id`` holds ``payload``'s claim, with a run record in ``status``."""
    from naas_abi_sdk.jobs import input_key, running_inputs_collection

    job = run_id.split(":")[0]
    now = datetime.now(timezone.utc).isoformat()
    asyncio.run(
        docs.put(
            runs_collection(PROJECT),
            run_id,
            {
                "job": job,
                "status": status,
                "payload": payload,
                "heartbeat_at": heartbeat_at or now,
            },
        )
    )
    asyncio.run(
        docs.put(
            running_inputs_collection(PROJECT),
            input_key(job, payload),
            {"job": job, "run_id": run_id, "claimed_at": now},
        )
    )


def _claim_holder(docs, job, payload):
    from naas_abi_sdk.jobs import input_key, running_inputs_collection

    claim = docs.data.get((running_inputs_collection(PROJECT), input_key(job, payload)))
    return None if claim is None else claim.data["run_id"]


POLL = JobDescriptor("poll", skip_if_running=True, max_concurrency=2, max_attempts=3)


@pytest.mark.parametrize("status", ["RUNNING", "RETRYING"])
def test_skip_if_running_skips_while_another_run_holds_the_same_input(status):
    docs = QueryDocuments()
    _holder(docs, "poll:3", {"filter": "ai"}, status=status)
    ran = []

    async def handler(ctx):
        ran.append(ctx.run_id)
        return {"fetched": 1}

    msg = Msg(sequence=7, payload={"filter": "ai"})
    _run(_host(docs), POLL, handler, msg)

    run = docs.run("poll:7")
    assert ran == []
    assert run["status"] == "SKIPPED"
    assert run["skip_reason"] == "poll:3 with the same input is still running"
    assert msg.calls == [("ack",)]
    # The holder keeps its claim.
    assert _claim_holder(docs, "poll", {"filter": "ai"}) == "poll:3"


def test_skip_if_running_claims_a_free_input_and_releases_it_when_done():
    docs = QueryDocuments()
    _holder(docs, "poll:3", {"filter": "other"})
    seen = []

    async def handler(ctx):
        seen.append(_claim_holder(docs, "poll", {"filter": "ai"}))
        return {"fetched": 1}

    _run(_host(docs), POLL, handler, Msg(sequence=7, payload={"filter": "ai"}))

    assert docs.run("poll:7")["status"] == "SUCCEEDED"
    assert seen == ["poll:7"]  # held while it ran
    assert _claim_holder(docs, "poll", {"filter": "ai"}) is None
    assert _claim_holder(docs, "poll", {"filter": "other"}) == "poll:3"


@pytest.mark.parametrize(
    "status, heartbeat_age",
    [
        ("SUCCEEDED", timedelta(0)),  # finished without releasing its claim
        ("FAILED", timedelta(0)),
        ("RUNNING", timedelta(minutes=10)),  # its host died: heartbeats stopped
    ],
)
def test_skip_if_running_takes_over_the_claim_of_a_finished_or_lost_run(
    status, heartbeat_age
):
    docs = QueryDocuments()
    stale = (datetime.now(timezone.utc) - heartbeat_age).isoformat()
    _holder(docs, "poll:3", {}, status=status, heartbeat_at=stale)

    async def handler(ctx):
        return {}

    _run(_host(docs), POLL, handler, Msg(sequence=7))

    assert docs.run("poll:7")["status"] == "SUCCEEDED"


def test_skip_if_running_the_first_run_to_claim_goes_ahead_whatever_its_sequence():
    """A lower sequence started late (redelivered, slower host) does not run
    alongside the higher one that claimed first."""
    docs = QueryDocuments()
    host = _host(docs)
    ran = []

    async def main():
        started, release = asyncio.Event(), asyncio.Event()

        async def handler(ctx):
            ran.append(ctx.run_id)
            if ctx.run_id == "poll:8":
                started.set()
                await release.wait()
            return {}

        later = asyncio.create_task(host.handle(POLL, handler, Msg(sequence=8)))
        await started.wait()
        await host.handle(POLL, handler, Msg(sequence=7))
        release.set()
        await later

    asyncio.run(main())
    assert ran == ["poll:8"]
    assert docs.run("poll:7")["status"] == "SKIPPED"
    assert docs.run("poll:8")["status"] == "SUCCEEDED"


def test_skip_if_running_a_retry_holds_its_own_claim():
    docs = QueryDocuments()
    _holder(docs, "poll:7", {}, status="RETRYING")
    docs.data[(runs_collection(PROJECT), "poll:7")].data.update(
        {"run_id": "poll:7", "attempt": 1, "sequence": 7, "fired_at": ""}
    )

    async def handler(ctx):
        return {"attempt": ctx.attempt}

    _run(_host(docs), POLL, handler, Msg(sequence=7, attempt=2))

    run = docs.run("poll:7")
    assert run["status"] == "SUCCEEDED" and run["result"] == {"attempt": 2}


def test_skip_if_running_a_store_error_defers_the_run_without_using_an_attempt():
    class Hiccup(QueryDocuments):
        failed = False

        async def put(self, collection, id, data, *, if_version=None):
            from naas_abi_sdk.jobs import running_inputs_collection

            if collection == running_inputs_collection(PROJECT) and not self.failed:
                self.failed = True
                raise RuntimeError("store hiccup")
            return await super().put(collection, id, data, if_version=if_version)

    docs = Hiccup()
    ran = []

    async def handler(ctx):
        ran.append(ctx.attempt)
        return {}

    msg = Msg(sequence=7)
    _run(_host(docs), POLL, handler, msg)
    assert ran == [] and msg.calls[0][0] == "nak"
    assert (runs_collection(PROJECT), "poll:7") not in docs.data

    _run(_host(docs), POLL, handler, Msg(sequence=7, attempt=2))
    assert ran == [1]  # the redelivery is the run's first attempt


def test_skip_if_running_claims_as_the_module_not_as_the_runs_user():
    from naas_abi_sdk.call_context import current_call_context

    user = object()
    seen = []

    class Spy(QueryDocuments):
        async def put(self, collection, id, data, *, if_version=None):
            from naas_abi_sdk.jobs import running_inputs_collection

            if collection == running_inputs_collection(PROJECT):
                seen.append(current_call_context() is user)
            return await super().put(collection, id, data, if_version=if_version)

    async def authorize(*args):
        return user

    async def handler(ctx):
        return {}

    docs = Spy()
    _run(_host(docs, authorize=authorize), POLL, handler, Msg(sequence=7))

    assert seen == [False]
    assert docs.run("poll:7")["status"] == "SUCCEEDED"


def test_without_skip_if_running_no_input_is_claimed():
    docs = QueryDocuments()
    _holder(docs, "poll:3", {})

    async def handler(ctx):
        return {}

    _run(_host(docs), JobDescriptor("poll", max_concurrency=2), handler, Msg())

    assert docs.run("poll:7")["status"] == "SUCCEEDED"


def test_equal_inputs_have_equal_claims_whatever_their_key_order():
    from naas_abi_sdk.jobs import input_key

    assert input_key("poll", {"a": 1, "b": [2]}) == input_key(
        "poll", {"b": [2], "a": 1}
    )
    assert input_key("poll", {"a": 1}) != input_key("poll", {"a": 2})
    assert input_key("poll", {}) != input_key("sweep", {})
    assert input_key("poll", None) == input_key("poll", {})


def test_skip_if_running_reaches_the_descriptor_from_every_declaration():
    from naas_abi_sdk.jobs import JobSettings, job
    from naas_abi_sdk.workflows import workflow

    @job(skip_if_running=True)
    async def poll(self, ctx):
        return None

    @workflow(skip_if_running=True, input_schema={}, output_schema={})
    async def sweep(self, ctx, inp: dict) -> dict:
        return {}

    assert poll.__abi_job__.skip_if_running
    assert sweep.__abi_job__.skip_if_running
    assert JobSettings(skip_if_running=True).descriptor("x").skip_if_running
    # A host-side setting: the published descriptor does not carry it.
    descriptor = JobDescriptor("poll", skip_if_running=True)
    assert not JobDescriptor.from_pb(descriptor.to_pb()).skip_if_running


# --- paused schedules ---------------------------------------------------------------------


def test_a_paused_schedule_tick_is_skipped_and_a_manual_trigger_still_runs():
    from naas_abi_sdk.jobs import PAUSED_REASON, job_pauses_collection

    docs = Documents()
    asyncio.run(docs.put(job_pauses_collection(PROJECT), "ingest", {"paused": True}))
    ran = []

    async def handler(ctx):
        ran.append(ctx.run_id)

    tick = Msg(sequence=1, trigger="schedule")
    tick.headers["Nats-Scheduler"] = job_subjects(PROJECT, MODULE, "ingest").schedule(0)
    _run(_host(docs), JobDescriptor("ingest"), handler, tick)
    by_hand = Msg(sequence=2)
    _run(_host(docs), JobDescriptor("ingest"), handler, by_hand)

    assert docs.run("ingest:1")["status"] == "SKIPPED"
    assert docs.run("ingest:1")["skip_reason"] == PAUSED_REASON
    assert tick.calls == [("ack",)]
    assert ran == ["ingest:2"]


def test_a_schedule_that_is_not_paused_runs():
    docs = Documents()
    ran = []

    async def handler(ctx):
        ran.append(ctx.run_id)

    tick = Msg(sequence=1, trigger="schedule")
    tick.headers["Nats-Scheduler"] = job_subjects(PROJECT, MODULE, "ingest").schedule(0)
    _run(_host(docs), JobDescriptor("ingest"), handler, tick)

    assert ran == ["ingest:1"]


# --- automatic pauses (JobAutoPause) ---------------------------------------------------------


def _pauses():
    from naas_abi_sdk.jobs import job_pauses_collection

    return job_pauses_collection(PROJECT)


def _tick(sequence, job="ingest", attempt=1):
    msg = Msg(sequence=sequence, attempt=attempt, trigger="schedule")
    msg.headers["Nats-Scheduler"] = job_subjects(PROJECT, MODULE, job).schedule(0)
    return msg


def _seed_run(docs, n, status, minutes_ago, *, kind="schedule", job="ingest"):
    finished = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    run_id = f"{job}:{n}"
    docs.data[(runs_collection(PROJECT), run_id)] = Document(
        id=run_id,
        data={
            "job": job,
            "run_id": run_id,
            "status": status,
            "trigger": {"kind": kind},
            "started_at": (finished - timedelta(seconds=5)).isoformat(),
            "finished_at": finished.isoformat(),
        },
        created_at=finished,
        updated_at=finished,
        version=1,
    )


def _seed_failures(docs, minutes_ago, *, kind="schedule", start=1):
    for n, ago in enumerate(minutes_ago, start=start):
        _seed_run(docs, n, "FAILED", ago, kind=kind)


def _pause_doc(docs, job="ingest"):
    found = docs.data.get((_pauses(), job))
    return found.data if found else None


def _set_pause(docs, *, by, hours_ago, job="ingest", **extra):
    at = datetime.now(timezone.utc) - timedelta(hours=hours_ago)
    asyncio.run(
        docs.put(
            _pauses(), job, {"paused": True, "by": by, "at": at.isoformat(), **extra}
        )
    )


class _Told:
    def __init__(self):
        self.changes = []

    async def __call__(self, change):
        self.changes.append(change)


async def _payment_required(ctx):
    raise RuntimeError(
        "402 Payment Required: credits exhausted (api_key=abcdefghijklmnopqrstu)"
        "\nTraceback (most recent call last): ..."
    )


async def _noop(ctx):
    return None


def test_a_schedule_failing_for_an_hour_pauses_itself_and_tells_it_once():
    from naas_abi_sdk.jobs import AUTO_PAUSED_BY, PAUSED_REASON

    docs, told = QueryDocuments(), _Told()
    _seed_failures(docs, [70, 50, 30, 10])
    host = _host(docs, on_pause_change=told)

    _run(host, JobDescriptor("ingest"), _payment_required, _tick(100))

    pause = _pause_doc(docs)
    assert pause["paused"] is True and pause["by"] == AUTO_PAUSED_BY
    assert pause["failures"] == 5 and pause["run_id"] == "ingest:100"
    assert pause["since"] == docs.run("ingest:1")["started_at"]
    assert pause["reason"].startswith("RuntimeError: 402 Payment Required")
    assert "abcdefghijklmnop" not in pause["reason"]
    assert "Traceback" not in pause["reason"]
    assert [(c.job, c.paused, c.failures) for c in told.changes] == [
        ("ingest", True, 5)
    ]
    assert told.changes[0].module_id == MODULE
    assert told.changes[0].link == "/settings/system/orchestrations"

    # The next tick is skipped, and nothing is told again.
    ran = []

    async def handler(ctx):
        ran.append(ctx.run_id)

    _run(host, JobDescriptor("ingest"), handler, _tick(101))
    assert ran == [] and docs.run("ingest:101")["skip_reason"] == PAUSED_REASON
    assert len(told.changes) == 1


def test_failures_within_less_than_the_span_do_not_pause():
    docs, told = QueryDocuments(), _Told()
    _seed_failures(docs, [4, 3, 2, 1])

    _run(
        _host(docs, on_pause_change=told),
        JobDescriptor("ingest"),
        _payment_required,
        _tick(100),
    )

    assert _pause_doc(docs) is None and told.changes == []


def test_fewer_failures_than_the_threshold_do_not_pause():
    docs = QueryDocuments()
    _seed_failures(docs, [300, 200, 100])

    _run(_host(docs), JobDescriptor("ingest"), _payment_required, _tick(100))

    assert _pause_doc(docs) is None


def test_skipped_cancelled_manual_and_event_runs_neither_count_nor_end_the_streak():
    docs = QueryDocuments()
    _seed_run(docs, 1, "FAILED", 70)
    _seed_run(docs, 2, "SKIPPED", 65)
    _seed_run(docs, 3, "CANCELLED", 60)
    _seed_run(docs, 4, "FAILED", 55, kind="manual")
    _seed_run(docs, 5, "FAILED", 50, kind="event")
    _seed_run(docs, 6, "TIMED_OUT", 40)
    _seed_run(docs, 7, "FAILED", 20)

    _run(_host(docs), JobDescriptor("ingest"), _payment_required, _tick(100))
    assert _pause_doc(docs) is None  # 4 scheduled failures: one short

    _run(_host(docs), JobDescriptor("ingest"), _payment_required, _tick(101))
    assert _pause_doc(docs)["failures"] == 5


def test_a_success_of_any_trigger_ends_the_streak():
    docs = QueryDocuments()
    _seed_failures(docs, [120, 100, 80])
    _seed_run(docs, 4, "SUCCEEDED", 70, kind="manual")
    _seed_failures(docs, [50, 30, 10], start=5)

    _run(_host(docs), JobDescriptor("ingest"), _payment_required, _tick(100))

    assert _pause_doc(docs) is None


@pytest.mark.parametrize("kind", ["manual", "event"])
def test_a_manual_or_event_run_that_fails_never_pauses(kind):
    docs = QueryDocuments()
    _seed_failures(docs, [120, 100, 80, 60, 40, 20])

    _run(
        _host(docs),
        JobDescriptor("ingest"),
        _payment_required,
        Msg(sequence=100, trigger=kind),
    )

    assert _pause_doc(docs) is None


def test_a_streak_filling_the_scan_pauses_whatever_its_span(monkeypatch):
    from naas_abi_sdk import job_host

    monkeypatch.setattr(job_host, "AUTO_PAUSE_SCAN", 6)
    docs = QueryDocuments()
    _seed_failures(docs, [0.5, 0.4, 0.3, 0.2, 0.1, 0.05])

    _run(_host(docs), JobDescriptor("ingest"), _payment_required, _tick(100))

    assert _pause_doc(docs)["failures"] == 6


def test_the_streak_is_read_a_page_at_a_time_and_no_further_than_needed(monkeypatch):
    from naas_abi_sdk import job_host

    monkeypatch.setattr(job_host, "AUTO_PAUSE_PAGE", 2)
    docs = QueryDocuments()
    reads = []
    find = docs.find

    async def counted(*args, **kwargs):
        page = await find(*args, **kwargs)
        reads.append(len(page.items))
        return page

    docs.find = counted
    # Older failures past what the pause needs are never read.
    _seed_failures(docs, [70, 50, 30, 10, 600, 500, 400])

    _run(_host(docs), JobDescriptor("ingest"), _payment_required, _tick(100))

    assert _pause_doc(docs)["failures"] == 5
    assert _pause_doc(docs)["since"] == docs.run("ingest:1")["started_at"]
    assert reads == [2, 2, 2]


@pytest.mark.parametrize("opt_out", ["descriptor", "host_none", "host_disabled"])
def test_an_opted_out_job_or_host_keeps_ticking(opt_out):
    from naas_abi_sdk.jobs import JobAutoPause

    options = {
        "descriptor": {},
        "host_none": {"auto_pause": None},
        "host_disabled": {"auto_pause": JobAutoPause(enabled=False)},
    }[opt_out]
    descriptor = JobDescriptor("ingest", auto_pause=opt_out != "descriptor")
    docs = QueryDocuments()
    _seed_failures(docs, [120, 100, 80, 60, 40, 20])

    _run(_host(docs, **options), descriptor, _payment_required, _tick(100))

    assert _pause_doc(docs) is None


def test_a_person_who_paused_meanwhile_keeps_their_pause():
    docs, told = QueryDocuments(), _Told()
    _seed_failures(docs, [70, 50, 30, 10])

    async def paused_by_a_person_then_fails(ctx):
        await docs.put(_pauses(), "ingest", {"paused": True, "by": "u1", "at": "x"})
        raise RuntimeError("boom")

    _run(
        _host(docs, on_pause_change=told),
        JobDescriptor("ingest"),
        paused_by_a_person_then_fails,
        _tick(100),
    )

    assert _pause_doc(docs)["by"] == "u1" and told.changes == []


def test_a_paused_job_is_probed_once_due_and_resumes_when_the_probe_succeeds():
    docs, told = QueryDocuments(), _Told()
    _set_pause(
        docs, by="auto", hours_ago=7, failures=5, since="2026-12-11T00:00:00+00:00"
    )
    triggers = []

    async def handler(ctx):
        triggers.append(dict(ctx.trigger))

    _run(
        _host(docs, on_pause_change=told), JobDescriptor("ingest"), handler, _tick(100)
    )

    assert len(triggers) == 1 and triggers[0]["probe"] == "true"
    assert triggers[0]["kind"] == "schedule"
    assert docs.run("ingest:100")["trigger"]["probe"] == "true"
    assert docs.run("ingest:100")["status"] == "SUCCEEDED"
    assert _pause_doc(docs) is None
    assert [(c.paused, c.run_id, c.failures) for c in told.changes] == [
        (False, "ingest:100", 5)
    ]


@pytest.mark.parametrize("since", ["pause", "probe"])
def test_a_probe_waits_for_probe_every(since):
    from naas_abi_sdk.jobs import PAUSED_REASON

    docs = QueryDocuments()
    if since == "pause":
        _set_pause(docs, by="auto", hours_ago=1)
    else:
        probed = datetime.now(timezone.utc) - timedelta(hours=2)
        _set_pause(docs, by="auto", hours_ago=10, probe_at=probed.isoformat())
    ran = []

    async def handler(ctx):
        ran.append(ctx.run_id)

    _run(_host(docs), JobDescriptor("ingest"), handler, _tick(100))

    assert ran == []
    assert docs.run("ingest:100")["skip_reason"] == PAUSED_REASON
    assert _pause_doc(docs)["paused"] is True


def test_a_failed_probe_stays_paused_records_it_and_tells_nothing():
    docs, told = QueryDocuments(), _Told()
    _set_pause(docs, by="auto", hours_ago=7, failures=5, reason="old")

    _run(
        _host(docs, on_pause_change=told),
        JobDescriptor("ingest"),
        _payment_required,
        _tick(100),
    )

    pause = _pause_doc(docs)
    assert pause["paused"] is True and pause["by"] == "auto"
    assert pause["probe_run"] == "ingest:100" and pause["failures"] == 6
    assert pause["reason"].startswith("RuntimeError: 402")
    probed = datetime.fromisoformat(pause["probe_at"])
    assert datetime.now(timezone.utc) - probed < timedelta(minutes=1)
    assert told.changes == []

    # The next tick waits for the next probe.
    ran = []

    async def handler(ctx):
        ran.append(ctx.run_id)

    _run(_host(docs), JobDescriptor("ingest"), handler, _tick(101))
    assert ran == []


def test_a_retried_probe_runs_again_and_resumes_on_success():
    docs, told = QueryDocuments(), _Told()
    _set_pause(docs, by="auto", hours_ago=7, failures=5)
    attempts = []

    async def flaky(ctx):
        attempts.append(ctx.attempt)
        if ctx.attempt == 1:
            raise RuntimeError("transient")

    descriptor = JobDescriptor("ingest", max_attempts=2)
    host = _host(docs, on_pause_change=told, backoff_base_seconds=0.01)
    _run(host, descriptor, flaky, _tick(100))
    assert docs.run("ingest:100")["status"] == "RETRYING"
    _run(host, descriptor, flaky, _tick(100, attempt=2))

    assert attempts == [1, 2]
    assert _pause_doc(docs) is None
    assert [c.paused for c in told.changes] == [False]


def test_a_pause_a_person_set_is_never_probed():
    from naas_abi_sdk.jobs import PAUSED_REASON

    docs = QueryDocuments()
    _set_pause(docs, by="u1", hours_ago=24 * 30)
    ran = []

    async def handler(ctx):
        ran.append(ctx.run_id)

    _run(_host(docs), JobDescriptor("ingest"), handler, _tick(100))

    assert ran == [] and docs.run("ingest:100")["skip_reason"] == PAUSED_REASON
    assert _pause_doc(docs)["by"] == "u1"


def test_a_person_pausing_during_a_probe_keeps_their_pause():
    docs, told = QueryDocuments(), _Told()
    _set_pause(docs, by="auto", hours_ago=7)

    async def handler(ctx):
        await docs.put(_pauses(), "ingest", {"paused": True, "by": "u1", "at": "x"})

    _run(
        _host(docs, on_pause_change=told), JobDescriptor("ingest"), handler, _tick(100)
    )

    assert _pause_doc(docs)["by"] == "u1" and told.changes == []


def test_a_manual_trigger_of_an_auto_paused_job_runs_and_resumes_nothing():
    docs = QueryDocuments()
    _set_pause(docs, by="auto", hours_ago=7)
    ran = []

    async def handler(ctx):
        ran.append(ctx.run_id)

    _run(_host(docs), JobDescriptor("ingest"), handler, Msg(sequence=100))

    assert ran == ["ingest:100"] and _pause_doc(docs)["by"] == "auto"


def test_a_failing_notifier_never_fails_the_run():
    docs = QueryDocuments()
    _seed_failures(docs, [70, 50, 30, 10])

    async def broken(change):
        raise RuntimeError("inbox down")

    _run(
        _host(docs, on_pause_change=broken),
        JobDescriptor("ingest"),
        _payment_required,
        _tick(100),
    )

    assert docs.run("ingest:100")["status"] == "FAILED"
    assert _pause_doc(docs)["by"] == "auto"


def test_the_pause_reason_is_one_scrubbed_bounded_line():
    from naas_abi_sdk.job_host import MAX_PAUSE_REASON, pause_reason

    assert (
        pause_reason("\n  Bearer abcdef.ghijkl failed\nmore")
        == "Bearer [REDACTED] failed"
    )
    assert pause_reason("") == "Failed"
    assert len(pause_reason("x" * 1000)) == MAX_PAUSE_REASON


def test_auto_pause_reaches_the_descriptor_from_every_declaration():
    from naas_abi_sdk.jobs import JobSettings, job
    from naas_abi_sdk.workflows import workflow

    @job(auto_pause=False)
    async def backup(self, ctx):
        return None

    @workflow(auto_pause=False, input_schema={}, output_schema={})
    async def sweep(self, ctx, inp: dict) -> dict:
        return {}

    assert JobDescriptor("x").auto_pause  # on by default
    assert not backup.__abi_job__.auto_pause
    assert not sweep.__abi_job__.auto_pause
    assert not JobSettings(auto_pause=False).descriptor("x").auto_pause
