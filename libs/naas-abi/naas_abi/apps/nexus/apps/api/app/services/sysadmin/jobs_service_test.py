import asyncio
from datetime import UTC, datetime

import pytest
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.adapters.secondary.in_memory_jobs import (
    InMemoryInputValidator,
    InMemoryJobCatalog,
    InMemoryJobControl,
    InMemoryJobQueue,
    InMemoryJobRunStore,
    InMemoryStepStore,
)
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.adapters.secondary.in_memory_resources import (
    InMemoryAuditLog,
)
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.jobs import (
    InvalidInput,
    JobNotFound,
    RunNotCancellable,
    RunNotFound,
    SchemaIssue,
    WorkflowNotFound,
)
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.jobs_service import (
    RESULT_PREVIEW_BYTES,
    JobsAdminService,
    preview_result,
)
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.port import SourceUnavailable
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.resources import (
    AdminAction,
    AuditRecord,
    AuditUnavailable,
)
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.tests import fixtures

NOW = datetime(2026, 10, 2, 9, 5, 0, tzinfo=UTC)


def run(coro):
    return asyncio.run(coro)


def _service(**overrides):
    definitions = fixtures.job_definitions()
    parts = {
        "catalogs": [
            InMemoryJobCatalog([d for d in definitions if d.location == "engine"], source="engine"),
            InMemoryJobCatalog(
                [d for d in definitions if d.location == "remote"], source="discovery"
            ),
        ],
        "runs": InMemoryJobRunStore(fixtures.job_runs()),
        "control": InMemoryJobControl(),
        "queue": InMemoryJobQueue({("acme.jobs", "nightly"): (2, 1)}),
        "audit": InMemoryAuditLog(),
        "project": "zen",
        "trace_ui_url": "http://jaeger:16686",
        "clock": lambda: NOW,
    }
    parts.update(overrides)
    return JobsAdminService(**parts)


def test_overview_lists_every_job_with_schedule_runs_and_queue():
    overview = run(_service().overview())
    jobs = {j.definition.key: j for j in overview.jobs}

    assert overview.project == "zen"
    assert [j.definition.key for j in overview.jobs] == [
        "acme.jobs/nightly",
        "acme.jobs/sync",
        "acme.other/report",
    ]
    nightly = jobs["acme.jobs/nightly"]
    assert nightly.triggers[0].summary == "Every day at 06:00 UTC"
    assert nightly.next_at == nightly.triggers[0].next_at == "2026-10-03T06:00:00+00:00"
    assert [r.run_id for r in nightly.recent] == ["nightly:3", "nightly:2"]
    assert nightly.last_run is not None and nightly.last_run.run_id == "nightly:3"
    assert (nightly.queued, nightly.in_flight, nightly.running) == (2, 1, 0)

    sync = jobs["acme.jobs/sync"]
    assert sync.running == 1
    # Every 10m without a scheduled fire on record: no next tick known.
    assert sync.next_at is None and sync.triggers[0].summary == "Every 10 minutes"
    assert (sync.queued, sync.in_flight) == (None, None)

    report = jobs["acme.other/report"]
    assert report.definition.instances == 2 and report.next_at is None
    assert all(s.available for s in overview.sources.values())
    assert set(overview.sources) == {"engine", "discovery", "runs", "queue"}


def test_every_triggers_roll_forward_from_the_last_scheduled_fire():
    runs = fixtures.job_runs()
    from dataclasses import replace

    from naas_abi.apps.nexus.apps.api.app.services.sysadmin.jobs import RunTrigger

    runs.append(
        replace(
            runs[2],
            run_id="sync:8",
            status="SUCCEEDED",
            trigger=RunTrigger("schedule"),
            fired_at="2026-10-02T08:50:00+00:00",
            started_at="2026-10-02T08:50:00.100000+00:00",
            finished_at="2026-10-02T08:50:02+00:00",
        )
    )
    overview = run(_service(runs=InMemoryJobRunStore(runs)).overview())
    sync = next(j for j in overview.jobs if j.definition.name == "sync")

    assert sync.next_at == "2026-10-02T09:10:00+00:00"


def test_runs_recorded_before_fired_at_anchor_intervals_on_their_start():
    runs = fixtures.job_runs()
    from dataclasses import replace

    from naas_abi.apps.nexus.apps.api.app.services.sysadmin.jobs import RunTrigger

    runs.append(
        replace(
            runs[2],
            run_id="sync:9",
            status="SUCCEEDED",
            trigger=RunTrigger("schedule"),
            fired_at=None,
            started_at="2026-10-02T08:50:00.100000+00:00",
            finished_at="2026-10-02T08:50:02+00:00",
        )
    )
    overview = run(_service(runs=InMemoryJobRunStore(runs)).overview())
    sync = next(j for j in overview.jobs if j.definition.name == "sync")

    assert sync.next_at is not None and sync.next_at.startswith("2026-10-02T09:10:00")


def test_overview_degrades_per_source():
    overview = run(
        _service(
            catalogs=[
                InMemoryJobCatalog(fixtures.job_definitions()[:2], source="engine"),
                SourceUnavailable("discovery", "nats.discovery is not configured"),
            ],
            runs=InMemoryJobRunStore(fail="document service down"),
            queue=InMemoryJobQueue(fail="no broker"),
        ).overview()
    )

    assert [j.definition.name for j in overview.jobs] == ["nightly", "sync"]
    assert overview.sources["discovery"].reason == "nats.discovery is not configured"
    assert overview.sources["runs"].available is False
    assert overview.sources["queue"].available is False
    assert all(j.recent == () and j.last_run is None and j.queued is None for j in overview.jobs)


def test_runs_page_across_job_modules_with_a_cursor():
    service = _service()

    first = run(service.runs(limit=2))
    second = run(service.runs(limit=2, before=first.next))
    failed = run(service.runs(statuses=["FAILED", "TIMED_OUT"]))
    one_job = run(service.runs(module="acme.jobs", job="nightly"))

    assert [r.run_id for r in first.runs] == ["sync:9", "report:1"]
    assert first.next == "2026-10-02T07:00:01+00:00"
    assert [r.run_id for r in second.runs] == ["nightly:3", "nightly:2"]
    assert [r.run_id for r in failed.runs] == ["report:1", "nightly:2"]
    assert failed.next is None
    assert [r.run_id for r in one_job.runs] == ["nightly:3", "nightly:2"]


def test_a_page_ending_on_a_queued_run_goes_on_from_the_last_that_started():
    from naas_abi.apps.nexus.apps.api.app.services.sysadmin.jobs import JobRun, RunTrigger

    queued = JobRun(
        "acme.jobs",
        "nightly",
        "nightly:4",
        "QUEUED",
        trigger=RunTrigger("manual"),
        fired_at="2026-10-02T09:00:00+00:00",
    )
    service = _service(runs=InMemoryJobRunStore([*fixtures.job_runs(), queued]))

    first = run(service.runs(module="acme.jobs", job="nightly", limit=3))

    # Newest first, the run not started yet last: the cursor is the last start, not None.
    assert [r.run_id for r in first.runs][-1] == "nightly:4"
    assert first.next == first.runs[-2].started_at


def test_runs_need_the_run_store():
    with pytest.raises(SourceUnavailable):
        run(_service(runs=SourceUnavailable("runs", "NATS mode is off")).runs())


def test_a_run_with_its_trace_link():
    found = run(_service().run("acme.jobs", "nightly:3"))

    assert found.run.result == {"rows": 3}
    assert found.trace_url == "http://jaeger:16686/trace/" + "b" * 32
    assert found.workflow is None
    assert run(_service().run("acme.jobs", "sync:9")).trace_url is None
    with pytest.raises(RunNotFound):
        run(_service().run("acme.jobs", "nightly:99"))


def test_trigger_is_audited_and_returns_the_run_id():
    control, audit = InMemoryJobControl(), InMemoryAuditLog()
    run_id = run(
        _service(control=control, audit=audit).trigger("u1", "acme.jobs", "nightly", {"full": True})
    )

    assert run_id == "nightly:101"
    assert control.triggered == [("acme.jobs", "nightly", {"full": True})]
    action = AdminAction("u1", "jobs", "trigger", "acme.jobs/nightly")
    assert audit.records == [AuditRecord(action, "requested"), AuditRecord(action, "succeeded")]


def test_unknown_jobs_cannot_be_triggered():
    control = InMemoryJobControl()
    with pytest.raises(JobNotFound):
        run(_service(control=control).trigger("u1", "acme.jobs", "nope", {}))
    assert control.triggered == []


def test_no_trigger_without_an_audit_record():
    control = InMemoryJobControl()
    with pytest.raises(AuditUnavailable):
        run(
            _service(control=control, audit=InMemoryAuditLog(fail="db down")).trigger(
                "u1", "acme.jobs", "nightly", {}
            )
        )
    assert control.triggered == []


def test_trigger_needs_nats():
    with pytest.raises(SourceUnavailable):
        run(
            _service(control=SourceUnavailable("jobs", "NATS mode is off")).trigger(
                "u1", "acme.jobs", "nightly", {}
            )
        )


def test_cancel_only_running_runs_and_audit_it():
    control, audit = InMemoryJobControl(), InMemoryAuditLog()
    service = _service(control=control, audit=audit)

    run(service.cancel("u1", "acme.jobs", "sync:9"))

    assert control.cancelled == [("acme.jobs", "sync", "sync:9")]
    assert audit.records[-1] == AuditRecord(
        AdminAction("u1", "jobs", "cancel", "acme.jobs/sync:9"), "succeeded"
    )
    with pytest.raises(RunNotCancellable) as exc:
        run(service.cancel("u1", "acme.jobs", "nightly:3"))
    assert exc.value.status == "SUCCEEDED"
    with pytest.raises(RunNotFound):
        run(service.cancel("u1", "acme.jobs", "nightly:99"))


def test_failures_since_a_time_newest_first():
    service = _service()

    recent = asyncio.run(service.failures(since="2026-10-02T00:00:00+00:00"))
    assert [r.run_id for r in recent.runs] == ["report:1"] and recent.count == 1
    assert recent.since == "2026-10-02T00:00:00+00:00"
    everything = asyncio.run(service.failures(since="2026-09-01T00:00:00+00:00"))
    assert [r.run_id for r in everything.runs] == ["report:1", "nightly:2"]
    assert everything.count == 2 and everything.more is False


def test_failures_default_to_the_last_day():
    failures = asyncio.run(_service().failures())

    assert failures.since == "2026-10-01T09:05:00+00:00"
    assert [r.run_id for r in failures.runs] == ["report:1"]


def test_failures_need_the_run_store():
    with pytest.raises(SourceUnavailable):
        asyncio.run(_service(runs=SourceUnavailable("runs", "down")).failures())


def _with_skipped_runs():
    from naas_abi.apps.nexus.apps.api.app.services.sysadmin.jobs import JobRun, RunTrigger

    skipped = [
        JobRun(
            "acme.jobs",
            "nightly",
            f"nightly:{n}",
            "SKIPPED",
            trigger=RunTrigger("schedule"),
            started_at=f"2026-10-02T08:0{n}:00+00:00",
            finished_at=f"2026-10-02T08:0{n}:01+00:00",
            skip_reason="nothing new",
        )
        for n in (5, 6)
    ]
    return InMemoryJobRunStore(fixtures.job_runs() + skipped)


def test_skipped_runs_are_hidden_unless_asked_for():
    service = _service(runs=_with_skipped_runs())

    default = run(service.runs(module="acme.jobs", job="nightly"))
    skipped = run(service.runs(statuses=["SKIPPED"]))
    everything = run(service.runs(module="acme.jobs", job="nightly", include_skipped=True))

    assert [r.run_id for r in default.runs] == ["nightly:3", "nightly:2"]
    assert [r.run_id for r in skipped.runs] == ["nightly:6", "nightly:5"]
    assert skipped.runs[0].skip_reason == "nothing new"
    assert [r.run_id for r in everything.runs] == [
        "nightly:6",
        "nightly:5",
        "nightly:3",
        "nightly:2",
    ]


def test_the_overview_shows_real_runs_and_when_a_job_last_had_nothing_to_do():
    overview = run(_service(runs=_with_skipped_runs()).overview())
    nightly = {j.definition.key: j for j in overview.jobs}["acme.jobs/nightly"]

    assert [r.run_id for r in nightly.recent] == ["nightly:3", "nightly:2"]
    assert nightly.last_run is not None and nightly.last_run.run_id == "nightly:3"
    assert nightly.last_skipped is not None and nightly.last_skipped.run_id == "nightly:6"


def test_skipped_runs_are_never_failures():
    found = run(_service(runs=_with_skipped_runs()).failures(since="2026-10-01T00:00:00+00:00"))

    assert all(r.status in ("FAILED", "TIMED_OUT") for r in found.runs)


# --- workflows ---------------------------------------------------------------------------


def _flows(**overrides):
    """The jobs fixtures plus acme.flows' workflows, runs and journals."""
    parts = {
        "catalogs": [
            InMemoryJobCatalog(fixtures.job_definitions() + fixtures.workflow_definitions())
        ],
        "runs": InMemoryJobRunStore(fixtures.job_runs() + fixtures.workflow_runs()),
        "steps": InMemoryStepStore(fixtures.workflow_steps()),
        "validator": InMemoryInputValidator(),
    }
    parts.update(overrides)
    return _service(**parts)


def test_the_overview_lists_workflows_beside_jobs_with_their_kind_and_schemas():
    jobs = {j.definition.key: j.definition for j in run(_flows().overview()).jobs}

    ingest = jobs["acme.flows/ingest"]
    assert ingest.kind == "workflow" and ingest.is_workflow
    assert ingest.input_schema == fixtures.INGEST_INPUT_SCHEMA
    assert ingest.output_schema == fixtures.INGEST_OUTPUT_SCHEMA
    assert ingest.triggers[0].input == {"filter": "news"}
    assert jobs["acme.flows/map_item"].input_schema is None
    assert jobs["acme.jobs/nightly"].kind == "job" and not jobs["acme.jobs/nightly"].is_workflow


def test_a_workflow_run_carries_its_steps_and_child_links():
    found = run(_flows().run("acme.flows", "ingest:5"))

    assert [(s.key, s.status, s.attempt) for s in found.workflow.steps] == [
        ("fetch", "SUCCEEDED", 2),
        ("map[0]", "SUCCEEDED", 1),
        ("map[1]", "FAILED", 1),
    ]
    assert found.workflow.steps[1].child.key == "acme.flows/map_item:1"
    assert found.workflow.steps[2].error.startswith("ChildRunFailed")
    assert found.run.result == {"count": 2}
    # A child run is a run like any other: its link opens its own detail.
    assert run(_flows().run("acme.flows", "map_item:2")).run.error == "ValueError: bad item"


def test_a_workflow_run_without_a_journal_still_answers():
    for steps in (None, InMemoryStepStore(fail="down"), SourceUnavailable("steps", "off")):
        found = run(_flows(steps=steps).run("acme.flows", "ingest:5"))

        assert found.run.status == "SUCCEEDED"
        assert found.workflow is not None and found.workflow.steps == ()


def test_a_large_workflow_result_is_cut_for_display_but_a_job_result_is_not():
    big = {"rows": ["x" * 100 for _ in range(400)]}
    runs = [
        replace_result(fixtures.workflow_runs()[1], big),
        replace_result(fixtures.job_runs()[1], big),
    ]
    service = _flows(runs=InMemoryJobRunStore(runs))

    cut = run(service.run("acme.flows", "ingest:5")).run.result
    assert cut["truncated"] is True and cut["bytes"] > RESULT_PREVIEW_BYTES
    assert len(cut["preview"]) == RESULT_PREVIEW_BYTES
    assert run(service.run("acme.flows", "ingest:5", preview=False)).run.result == big
    assert run(service.run("acme.jobs", "nightly:3")).run.result == big


def test_the_preview_is_cut_in_bytes_not_characters():
    result = {"text": "é" * 20_000}  # 2 bytes each: 40 KB of text in 20 000 characters

    cut = preview_result(result)

    assert cut["truncated"] is True and cut["bytes"] > 2 * 20_000
    assert len(cut["preview"].encode()) <= RESULT_PREVIEW_BYTES
    assert len(cut["preview"].encode()) >= RESULT_PREVIEW_BYTES - 1  # at most one split character
    assert cut["preview"].startswith('{"text": "é')


def test_a_cut_through_a_character_drops_it_instead_of_failing():
    # '{"s": "' is 7 bytes: a 3-byte character then straddles the limit.
    cut = preview_result({"s": "€" * 10_000})

    assert cut["preview"].encode() and "\ufffd" not in cut["preview"]
    assert len(cut["preview"].encode()) <= RESULT_PREVIEW_BYTES


def replace_result(job_run, result):
    from dataclasses import replace

    return replace(job_run, result=result)


def test_preview_keeps_small_and_empty_results_as_they_are():
    assert preview_result(None) is None
    assert preview_result({"count": 2}) == {"count": 2}
    assert preview_result("text") == "text"


def test_a_workflow_trigger_is_checked_against_its_input_schema_before_anything_happens():
    control, audit = InMemoryJobControl(), InMemoryAuditLog()
    validator = InMemoryInputValidator(
        {"bad": [SchemaIssue("/limit", "0 is less than the minimum of 1")]}
    )
    service = _flows(control=control, audit=audit, validator=validator)

    with pytest.raises(InvalidInput) as exc:
        run(service.trigger("u1", "acme.flows", "ingest", {"name": "bad"}))

    assert exc.value.issues == (SchemaIssue("/limit", "0 is less than the minimum of 1"),)
    assert control.triggered == [] and audit.records == []
    assert validator.seen == [(fixtures.INGEST_INPUT_SCHEMA, {"name": "bad"})]


def test_valid_input_starts_the_run_and_the_key_reaches_the_broker():
    control, audit = InMemoryJobControl(), InMemoryAuditLog()
    service = _flows(control=control, audit=audit)

    first = run(
        service.trigger(
            "u1", "acme.flows", "ingest", {"filter": "news"}, idempotency_key="k1", via="user"
        )
    )
    again = run(
        service.trigger("u1", "acme.flows", "ingest", {"filter": "news"}, idempotency_key="k1")
    )

    assert first == again == "ingest:101"
    assert control.keys == ["k1", "k1"]
    assert len(audit.records) == 4  # both starts are on record


def test_plain_jobs_and_workflows_without_a_schema_are_not_validated():
    validator = InMemoryInputValidator()
    service = _flows(validator=validator)

    run(service.trigger("u1", "acme.jobs", "nightly", {"anything": 1}))
    run(service.trigger("u1", "acme.flows", "map_item", {"anything": 1}))

    assert validator.seen == []


def test_a_personal_key_start_is_audited_for_its_user():
    audit = InMemoryAuditLog()

    run(
        _flows(audit=audit).trigger("u1", "acme.flows", "ingest", {"filter": "news"}, via="api_key")
    )

    assert [(r.action.actor_id, r.action.via, r.phase) for r in audit.records] == [
        ("u1", "api_key", "requested"),
        ("u1", "api_key", "succeeded"),
    ]
    assert audit.records[0].action.resource_id == "acme.flows/ingest"


def test_workflow_only_refuses_a_plain_job_and_an_unknown_name():
    control = InMemoryJobControl()
    service = _flows(control=control)

    for name in ("nightly", "nope"):
        with pytest.raises(WorkflowNotFound):
            run(service.trigger("u1", "acme.jobs", name, {}, workflow_only=True))
    assert issubclass(WorkflowNotFound, JobNotFound)
    assert control.triggered == []


def test_workflow_only_cancel_leaves_plain_job_runs_alone():
    control, audit = InMemoryJobControl(), InMemoryAuditLog()
    service = _flows(control=control, audit=audit)

    with pytest.raises(RunNotFound):
        run(service.cancel("u1", "acme.jobs", "sync:9", workflow_only=True))
    run(service.cancel("u1", "acme.flows", "ingest:6", via="api_key", workflow_only=True))

    assert control.cancelled == [("acme.flows", "ingest", "ingest:6")]
    assert [(r.action.via, r.phase) for r in audit.records] == [
        ("api_key", "requested"),
        ("api_key", "succeeded"),
    ]
    with pytest.raises(RunNotCancellable):
        run(service.cancel("u1", "acme.flows", "ingest:5", workflow_only=True))


def test_a_run_of_a_module_nobody_registers_is_a_workflow_run_when_it_has_a_journal():
    service = _flows(catalogs=[InMemoryJobCatalog([])])

    assert run(service.run("acme.flows", "ingest:5")).workflow is not None
    assert run(service.run("acme.jobs", "nightly:3")).workflow is None


def test_following_a_run_of_an_unregistered_module_lists_the_catalogs_once():
    class Counting(InMemoryJobCatalog):
        listed = 0

        async def list_jobs(self):
            Counting.listed += 1
            return await super().list_jobs()

    service = _flows(catalogs=[Counting([])])

    for _ in range(3):  # a run panel polling the run
        assert run(service.run("acme.jobs", "nightly:3")).workflow is None
        assert run(service.run("acme.flows", "ingest:5")).workflow is not None

    assert Counting.listed == 2  # once per (module, job), not once per poll


# --- overview cost (issue #1456) ---------------------------------------------------


class _CountingRunStore(InMemoryJobRunStore):
    """Counts the reads the overview makes, and how many run at once."""

    def __init__(self, *args, delay: float = 0.0, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.delay = delay
        self.module_reads: list[str] = []
        self.in_flight = 0
        self.max_in_flight = 0

    async def module_runs(self, module_id, jobs, *, recent=20):
        self.module_reads.append(module_id)
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            await asyncio.sleep(self.delay)
            return await super().module_runs(module_id, jobs, recent=recent)
        finally:
            self.in_flight -= 1


def test_the_overview_reads_each_module_once_not_each_job():
    store = _CountingRunStore(fixtures.job_runs())

    run(_service(runs=store, overview_ttl=0).overview())

    assert sorted(store.module_reads) == ["acme.jobs", "acme.other"]


def test_overview_reads_are_bounded(monkeypatch):
    from naas_abi.apps.nexus.apps.api.app.services.sysadmin import jobs_service
    from naas_abi.apps.nexus.apps.api.app.services.sysadmin.jobs import JobDefinition

    monkeypatch.setattr(jobs_service, "OVERVIEW_CONCURRENCY", 3)
    many = [JobDefinition(f"m{i:02d}", "job", "", "engine") for i in range(12)]
    store = _CountingRunStore(delay=0.01)

    overview = run(
        _service(catalogs=[InMemoryJobCatalog(many)], runs=store, overview_ttl=0).overview()
    )

    assert len(overview.jobs) == 12 and len(store.module_reads) == 12
    assert store.max_in_flight == 3


def test_concurrent_overviews_share_one_computation():
    store = _CountingRunStore(fixtures.job_runs(), delay=0.05)
    service = _service(runs=store, overview_ttl=0)

    async def three():
        return await asyncio.gather(service.overview(), service.overview(), service.overview())

    first, second, third = run(three())

    assert first is second is third
    assert sorted(store.module_reads) == ["acme.jobs", "acme.other"]


def test_the_overview_answers_again_until_it_expires_or_a_run_is_triggered():
    store = _CountingRunStore(fixtures.job_runs())
    service = _service(runs=store, overview_ttl=60)

    first = run(service.overview())
    assert run(service.overview()) is first
    assert len(store.module_reads) == 2

    run(service.trigger("admin-1", "acme.jobs", "nightly", {}))
    assert run(service.overview()) is not first
    assert len(store.module_reads) == 4


def test_a_caller_that_goes_away_does_not_cancel_the_shared_overview():
    store = _CountingRunStore(fixtures.job_runs(), delay=0.05)
    service = _service(runs=store, overview_ttl=0)

    async def scenario():
        leaving = asyncio.ensure_future(service.overview())
        staying = asyncio.ensure_future(service.overview())
        await asyncio.sleep(0.01)
        leaving.cancel()
        result = await staying
        return leaving.cancelled(), result

    cancelled, result = run(scenario())

    assert cancelled and len(result.jobs) == 3
    assert sorted(store.module_reads) == ["acme.jobs", "acme.other"]


def test_an_overview_started_before_a_trigger_is_not_kept_or_joined():
    store = _CountingRunStore(fixtures.job_runs(), delay=0.05)
    service = _service(runs=store, overview_ttl=60)

    async def scenario():
        before = asyncio.ensure_future(service.overview())
        await asyncio.sleep(0.01)
        await service.trigger("admin-1", "acme.jobs", "nightly", {})
        after = await service.overview()
        first = await before
        return first, after, await service.overview()

    first, after, cached = run(scenario())

    assert after is not first and cached is after
    assert len(store.module_reads) == 4


# --- paused schedules ---------------------------------------------------------------------


def test_pausing_a_schedule_is_audited_and_the_overview_says_so():
    from naas_abi.apps.nexus.apps.api.app.services.sysadmin.adapters.secondary.in_memory_jobs import (  # noqa: E501
        InMemoryJobPauses,
    )

    pauses, audit = InMemoryJobPauses(), InMemoryAuditLog()
    service = _service(pauses=pauses, audit=audit, overview_ttl=0)
    run(service.set_paused("u1", "acme.jobs", "nightly", True))

    assert pauses.paused_jobs == {"acme.jobs": {"nightly"}}
    action = AdminAction("u1", "jobs", "pause", "acme.jobs/nightly")
    assert audit.records == [AuditRecord(action, "requested"), AuditRecord(action, "succeeded")]
    jobs = {j.definition.key: j for j in run(service.overview()).jobs}
    assert jobs["acme.jobs/nightly"].paused is True
    assert jobs["acme.jobs/sync"].paused is False

    run(service.set_paused("u1", "acme.jobs", "nightly", False))
    assert pauses.paused_jobs == {"acme.jobs": set()}
    assert audit.records[-1].action.operation == "resume"


def test_the_overview_tells_an_automatic_pause_from_a_persons():
    from naas_abi.apps.nexus.apps.api.app.services.sysadmin.adapters.secondary.in_memory_jobs import (  # noqa: E501
        InMemoryJobPauses,
    )
    from naas_abi.apps.nexus.apps.api.app.services.sysadmin.jobs import JobPause

    auto = JobPause(
        by="auto", reason="RuntimeError: 402", failures=5, since="2026-12-11T09:00:00+00:00"
    )
    pauses = InMemoryJobPauses(pauses={("acme.jobs", "nightly"): auto})
    service = _service(pauses=pauses, overview_ttl=0)

    jobs = {j.definition.key: j for j in run(service.overview()).jobs}
    assert jobs["acme.jobs/nightly"].paused is True
    assert jobs["acme.jobs/nightly"].pause == auto and auto.automatic
    assert jobs["acme.jobs/sync"].pause is None

    run(service.set_paused("u1", "acme.jobs", "nightly", True))
    jobs = {j.definition.key: j for j in run(service.overview()).jobs}
    assert jobs["acme.jobs/nightly"].pause == JobPause(by="u1")


def test_only_a_schedule_is_paused():
    from naas_abi.apps.nexus.apps.api.app.services.sysadmin.adapters.secondary.in_memory_jobs import (  # noqa: E501
        InMemoryJobPauses,
    )
    from naas_abi.apps.nexus.apps.api.app.services.sysadmin.jobs import NotScheduled

    service = _service(pauses=InMemoryJobPauses())
    # report: an event job, no schedule.
    with pytest.raises(NotScheduled):
        run(service.set_paused("u1", "acme.other", "report", True))


def test_without_a_pause_store_nothing_is_paused_and_pausing_says_so():
    service = _service(overview_ttl=0)
    assert not any(j.paused for j in run(service.overview()).jobs)
    with pytest.raises(SourceUnavailable):
        run(service.set_paused("u1", "acme.jobs", "nightly", True))
