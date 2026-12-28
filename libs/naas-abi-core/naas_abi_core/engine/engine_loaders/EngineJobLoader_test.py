import asyncio
import threading
from types import SimpleNamespace

import pytest
from naas_abi_core.engine.engine_configuration.EngineConfiguration import (
    DiscoveryConfiguration,
    NATSConfiguration,
    NATSJobsConfiguration,
)
from naas_abi_core.engine.engine_loaders.EngineJobLoader import (
    EngineJobLoader,
    as_async_handler,
)
from naas_abi_core.engine.nats_test_tokens import TEST_TOKENS
from naas_abi_core.module.jobs import JobDescriptor, JobsMixin, job

SECRET = TEST_TOKENS.verifier


class _Jobs(JobsMixin):
    _sync_jobs = True

    @job()
    def compact(self, ctx):
        """Compacts datasets."""
        return threading.current_thread().name


class _NoJobs(JobsMixin):
    _sync_jobs = True


class _Unbound(JobsMixin):
    _sync_jobs = True
    jobs = (JobDescriptor("declared_only"),)


class _Host:
    def __init__(self, transport, documents, module_id, project, handlers, **kwargs):
        self.module_id, self.project, self.handlers = module_id, project, handlers
        self.documents, self.kwargs = documents, kwargs
        self.started = self.closed = False

    async def start(self):
        self.started = True

    async def close(self):
        self.closed = True


def _config(**jobs):
    return NATSConfiguration(
        discovery=DiscoveryConfiguration(project="zen"),
        jobs=NATSJobsConfiguration(**jobs),
    )


def _loader(config, hosts):
    def host_factory(*args, **kwargs):
        hosts.append(_Host(*args, **kwargs))
        return hosts[-1]

    return EngineJobLoader(
        config,
        credentials=TEST_TOKENS.source("engine"),
        documents_factory=lambda transport, module_id: f"docs:{module_id}",
        host_factory=host_factory,
    )


def test_one_host_per_module_with_jobs_in_the_discovery_project():
    hosts: list[_Host] = []
    loader = _loader(_config(), hosts)

    loader.start(
        {"acme.jobs": _Jobs(), "acme.quiet": _NoJobs()}, document_available=True
    )
    try:
        assert [h.module_id for h in hosts] == ["acme.jobs"]
        (host,) = hosts
        assert host.started and host.project == "zen"
        assert host.documents == "docs:acme.jobs"
        assert set(host.handlers) == {"compact"}
        assert host.kwargs["instance_id"].startswith("engine-")
    finally:
        loader.stop()

    assert host.closed
    assert loader.hosts == []


def test_sync_handlers_run_in_their_own_interruptible_thread():
    from naas_abi_core.engine.engine_loaders.SyncJobRunner import SyncJobRunner
    from naas_abi_core.module.jobs import JobContext

    handler = as_async_handler(
        _Jobs()._job_handlers["compact"], interrupt_grace_seconds=2
    )

    async def run():
        ctx = JobContext("compact:1", "compact", 1, {"kind": "manual"}, {})
        return await handler(ctx), threading.current_thread().name

    worker, loop_thread = asyncio.run(run())
    assert isinstance(handler, SyncJobRunner)
    assert handler.interrupt_grace_seconds == 2
    assert worker == "abi-job-compact:1" != loop_thread


@pytest.mark.parametrize("synchronous", [True, False])
def test_engine_jobs_run_as_the_engine_for_nobody(synchronous):
    from naas_abi_core.engine.call_context import (
        CallContext,
        current_call_context,
        service_account,
        use_call_context,
        user,
    )
    from naas_abi_core.engine.engine_loaders.EngineJobLoader import as_engine
    from naas_abi_core.module.jobs import JobContext

    def sync_job(ctx):
        return current_call_context()

    async def async_job(ctx):
        return current_call_context()

    handler = as_engine(as_async_handler(sync_job if synchronous else async_job))

    async def run():
        ctx = JobContext("report:1", "report", 1, {"kind": "manual"}, {})
        return await handler(ctx)

    leaked = CallContext(principal=service_account("api"), on_behalf_of=user("u"))
    with use_call_context(leaked):
        seen = asyncio.run(run())
    assert seen.principal == service_account("engine")
    assert seen.user is None


def test_async_handlers_are_used_as_is():
    async def handler(ctx):
        return None

    assert as_async_handler(handler) is handler


def test_declared_jobs_need_handlers():
    loader = _loader(_config(), [])

    with pytest.raises(ValueError, match="declared_only"):
        loader.start({"acme.unbound": _Unbound()}, document_available=True)
    loader.stop()


def test_jobs_need_the_document_service_for_run_records():
    loader = _loader(_config(), [])

    with pytest.raises(ValueError, match="document service"):
        loader.start({"acme.jobs": _Jobs()}, document_available=False)
    loader.stop()


def test_disabled_or_non_nats_engines_host_nothing():
    for config in (_config(enabled=False), None):
        hosts: list[_Host] = []
        loader = _loader(config, hosts)
        loader.start({"acme.jobs": _Jobs()}, document_available=True)
        loader.stop()
        assert hosts == []


def test_project_defaults_without_discovery():
    hosts: list[_Host] = []
    loader = _loader(NATSConfiguration(), hosts)

    loader.start({"acme.jobs": _Jobs()}, document_available=True)
    loader.stop()

    assert hosts[0].project == "default"


def test_engine_adds_dataset_maintenance_as_a_kernel_job_owner_in_nats_mode():
    from naas_abi_core.engine.Engine import Engine
    from naas_abi_core.services.dataset.DatasetMaintenanceJobs import (
        DATASET_JOBS_OWNER,
        DatasetMaintenanceJobs,
    )

    def engine(nats):
        e = Engine.__new__(Engine)
        e._Engine__configuration = SimpleNamespace(nats=nats)  # type: ignore[attr-defined]
        e._Engine__nats_dependencies = None  # type: ignore[attr-defined]
        e._Engine__modules = {"acme.jobs": _Jobs()}  # type: ignore[attr-defined]
        e._Engine__services = SimpleNamespace(  # type: ignore[attr-defined]
            dataset_available=lambda: True,
            dataset=object(),
            triple_store_snapshot_available=lambda: False,
            all=[],
        )
        return e

    nats = engine(_config())
    owners = nats.job_owners()
    assert set(owners) == {"acme.jobs", DATASET_JOBS_OWNER}
    assert isinstance(owners[DATASET_JOBS_OWNER], DatasetMaintenanceJobs)
    assert nats.hosts_jobs
    legacy = engine(None)
    assert set(legacy.job_owners()) == {"acme.jobs"}
    assert not legacy.hosts_jobs
    assert not engine(_config(enabled=False)).hosts_jobs


class _TriggeringHost(_Host):
    async def trigger(self, name, payload=None, *, idempotency_key=None):
        return (name, payload, idempotency_key, threading.current_thread().name)


def test_a_module_triggers_its_own_jobs_while_its_host_runs():
    from naas_abi_core.engine.engine_loaders.EngineJobLoader import LOOP_THREAD_NAME
    from naas_abi_sdk.jobs import JobsNotHosted

    hosts: list = []
    loader = EngineJobLoader(
        _config(),
        credentials=TEST_TOKENS.source("engine"),
        documents_factory=lambda transport, module_id: None,
        host_factory=lambda *a, **k: (
            hosts.append(_TriggeringHost(*a, **k)) or hosts[-1]
        ),
    )
    module = _Jobs()
    with pytest.raises(JobsNotHosted):
        module.trigger_job("compact")

    loader.start({"acme.jobs": module}, document_available=True)
    try:
        # From a request thread: runs on the jobs loop, never the caller's.
        assert module.trigger_job("compact", {"x": 1}, idempotency_key="k") == (
            "compact",
            {"x": 1},
            "k",
            LOOP_THREAD_NAME,
        )
    finally:
        loader.stop()

    with pytest.raises(JobsNotHosted):
        module.trigger_job("compact")


def test_retention_comes_from_the_jobs_configuration():
    from datetime import timedelta

    hosts: list[_Host] = []
    loader = _loader(
        _config(
            retention={
                "max_age_days": 3,
                "max_runs_per_job": 50,
                "skipped_max_age_minutes": 15,
            }
        ),
        hosts,
    )

    loader.start({"acme.jobs": _Jobs()}, document_available=True)
    try:
        retention = hosts[0].kwargs["retention"]
    finally:
        loader.stop()

    assert retention.max_age == timedelta(days=3)
    assert retention.max_runs_per_job == 50
    assert retention.skipped_max_age == timedelta(minutes=15)


def test_retention_defaults_keep_a_week_and_skipped_runs_an_hour():
    retention = NATSJobsConfiguration().retention.to_retention()

    assert (retention.max_age.days, retention.max_runs_per_job) == (7, 1000)
    assert retention.skipped_max_age.total_seconds() == 3600


def test_auto_pause_comes_from_the_jobs_configuration():
    from datetime import timedelta

    hosts: list[_Host] = []
    loader = _loader(
        _config(
            auto_pause={
                "failures": 3,
                "min_span_minutes": 30,
                "probe_every_hours": 2,
            }
        ),
        hosts,
    )

    loader.start({"acme.jobs": _Jobs()}, document_available=True)
    try:
        auto_pause = hosts[0].kwargs["auto_pause"]
    finally:
        loader.stop()

    assert auto_pause.enabled and auto_pause.failures == 3
    assert auto_pause.min_span == timedelta(minutes=30)
    assert auto_pause.probe_every == timedelta(hours=2)


def test_auto_pause_defaults_pause_after_five_failures_over_an_hour():
    from datetime import timedelta

    auto_pause = NATSJobsConfiguration().auto_pause.to_auto_pause()

    assert auto_pause.enabled and auto_pause.failures == 5
    assert auto_pause.min_span == timedelta(hours=1)
    assert auto_pause.probe_every == timedelta(hours=6)


def test_a_modules_jobs_run_as_their_own_account_not_the_engine() -> None:
    from naas_abi_core.engine.call_context import current_call_context
    from naas_abi_core.engine.engine_loaders.EngineJobLoader import (
        as_async_handler,
        as_engine,
        job_identity,
    )
    from naas_abi_core.services.iam import roles
    from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import (
        IAMStoreMemory,
    )
    from naas_abi_core.services.iam.IAMService import IAMService

    iam = IAMService(IAMStoreMemory())
    iam.bootstrap()
    identity = job_identity(iam, "acme.jobs")
    assert identity == "job/acme.jobs"
    assert job_identity(iam, "acme.jobs") == identity  # idempotent
    account = iam.store.find_service_account(identity)
    assert account is not None
    assert [
        a.policy_id for a in iam.store.list_attachments(principal_id=account.id)
    ] == [roles.JOB]
    # No IAM of this engine's own: the engine itself.
    assert job_identity(None, "acme.jobs") == "engine"

    seen: list[str] = []

    async def job(ctx):
        seen.append(current_call_context().principal.name)

    import asyncio

    asyncio.run(as_engine(as_async_handler(job), identity)(None))
    assert seen == ["job/acme.jobs"]


def test_hosts_read_the_runs_of_other_modules_through_the_engines_documents():
    hosts: list[_Host] = []
    loader = _loader(_config(), hosts)

    loader.start({"acme.jobs": _Jobs()}, document_available=True)
    try:
        resolver = hosts[0].kwargs["module_documents"]
        assert resolver("acme.jobs") == "docs:acme.jobs"
        assert resolver("acme.other") == "docs:acme.other"
        assert resolver("acme.other") is resolver("acme.other")
    finally:
        loader.stop()


def test_a_sync_workflow_is_hosted_with_a_flow_context_that_blocks_on_the_host_loop():
    from naas_abi_core.engine.engine_loaders.SyncJobRunner import SyncJobRunner
    from naas_abi_core.module.workflows import SyncFlowContext, workflow

    class Flows(JobsMixin):
        _sync_jobs = True

        @workflow()
        def report(self, ctx: SyncFlowContext, inp: dict) -> dict:
            return {}

    hosts: list[_Host] = []
    loader = _loader(_config(), hosts)

    loader.start({"acme.flows": Flows()}, document_available=True)
    try:
        descriptor, handler = hosts[0].handlers["report"]
    finally:
        loader.stop()

    assert descriptor.kind == "workflow"
    runner = handler.__wrapped__  # as_engine: it runs as the module's job account
    assert isinstance(runner, SyncJobRunner)
    assert runner.context_factory is SyncFlowContext


def test_a_declared_workflow_without_a_handler_fails_the_load():
    class Unbound(JobsMixin):
        _sync_jobs = True
        jobs = (JobDescriptor("flow", kind="workflow"),)

    loader = _loader(_config(), [])

    with pytest.raises(ValueError, match="flow"):
        loader.start({"acme.unbound": Unbound()}, document_available=True)
    loader.stop()


def test_workflows_of_any_module_are_reachable_without_hosting_any_job():
    from naas_abi_sdk.workflows import WorkflowProxy

    hosts: list[_Host] = []
    loader = _loader(_config(), hosts)

    loader.start({"acme.quiet": _NoJobs()}, document_available=True)
    proxy = loader.workflow("acme.remote", "report")
    try:
        assert isinstance(proxy, WorkflowProxy)
        assert proxy.module_id == "acme.remote" and proxy.project == "zen"
        assert proxy.descriptor.kind == "workflow" and proxy.name == "report"
        assert hosts == []
    finally:
        loader.stop()


def test_workflows_need_nats_mode():
    from naas_abi_core.module.jobs import JobsNotHosted

    with pytest.raises(JobsNotHosted):
        _loader(None, []).workflow("acme.remote", "report")


def _bare_engine(Engine, nats):
    """An engine with only what its job loader reads: the NATS block, its own
    credentials, and no IAM of its own."""
    e = Engine.__new__(Engine)
    e._Engine__configuration = SimpleNamespace(nats=nats)  # type: ignore[attr-defined]
    e._Engine__services = SimpleNamespace(  # type: ignore[attr-defined]
        iam_available=lambda: False, events_available=lambda: False
    )
    e._Engine__credentials = TEST_TOKENS.source("engine")  # type: ignore[attr-defined]
    e._Engine__job_loader = None  # type: ignore[attr-defined]
    e._Engine__job_loader_lock = threading.Lock()  # type: ignore[attr-defined]
    return e


def test_engines_hand_out_workflows_and_modules_ask_for_declared_dependencies():
    from naas_abi_core.engine.Engine import Engine
    from naas_abi_core.engine.EngineProxy import EngineProxy
    from naas_abi_core.module.jobs import JobsNotHosted
    from naas_abi_core.module.Module import ModuleDependencies

    def engine(nats):
        return _bare_engine(Engine, nats)

    nats = engine(_config())
    try:
        proxy = EngineProxy(
            nats,
            "acme.caller",
            ModuleDependencies(modules=["acme.remote#soft", "acme.other"], services=[]),
        )
        for module_id in ("acme.remote", "acme.other"):
            assert proxy.get_workflow(module_id, "report").module_id == module_id
        with pytest.raises(PermissionError, match="acme.stranger"):
            proxy.get_workflow("acme.stranger", "report")
        unlocked = EngineProxy(
            nats, "acme.platform", ModuleDependencies([], []), unlocked=True
        )
        assert unlocked.get_workflow("acme.stranger", "report").name == "report"
    finally:
        nats._Engine__job_loader.stop()  # type: ignore[attr-defined]

    legacy = EngineProxy(
        engine(None), "acme.caller", ModuleDependencies(["acme.other"], [])
    )
    with pytest.raises(JobsNotHosted):
        legacy.get_workflow("acme.other", "report")


def test_an_engine_makes_its_loader_on_the_first_workflow_call():
    from naas_abi_core.engine.Engine import Engine

    e = _bare_engine(Engine, _config())
    try:
        e.workflow("acme.remote", "report")
        made = e._Engine__job_loader  # type: ignore[attr-defined]
        assert made is not None
    finally:
        made.stop()


def test_threads_asking_at_once_share_one_loader_one_loop_and_one_connection():
    from naas_abi_core.engine.Engine import Engine

    e = _bare_engine(Engine, _config())
    start, proxies = threading.Barrier(8), []

    def ask(i):
        start.wait()
        proxies.append(e.workflow(f"acme.m{i % 2}", "report"))

    threads = [threading.Thread(target=ask, args=(i,)) for i in range(8)]
    try:
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        loader = e._Engine__job_loader  # type: ignore[attr-defined]
        assert len(proxies) == 8
        assert len({id(p.transport) for p in proxies}) == 1
        assert len({id(p._loop) for p in proxies}) == 1
        assert len({id(p._documents) for p in proxies if p.module_id == "acme.m0"}) == 1
    finally:
        e._Engine__job_loader.stop()  # type: ignore[attr-defined]
    assert loader._loop is None and loader._transport is None


def _job_iam():
    from naas_abi_core.services.document.iam_catalog import CATALOG as DOCUMENT
    from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import (
        IAMStoreMemory,
    )
    from naas_abi_core.services.iam.IAMService import IAMService

    iam = IAMService(IAMStoreMemory())
    iam.bootstrap()
    iam._register_catalog(DOCUMENT)
    return iam


def _holds_jobs(iam, module_id: str) -> bool:
    from naas_abi_core.services.iam import roles

    account = iam.store.find_service_account(roles.job_account_name(module_id))
    return roles.JOB in {
        a.policy_id for a in iam.store.list_attachments(principal_id=account.id)
    }


@pytest.mark.parametrize("jobs", [{}, {"enabled": False}])
def test_a_module_that_leaves_the_engine_frees_its_id_for_a_remote_module(jobs):
    """#1676: the jobs account of a module this engine no longer loads drops
    ``builtin.job``, so the module, moved to a remote container, holds its id.
    The account is kept: the module may come back, and gets it back."""
    from naas_abi_core.engine.call_context import as_service_account
    from naas_abi_core.engine.engine_loaders.EngineJobLoader import job_identity
    from naas_abi_core.services.iam.IAMPorts import IAMConflictError
    from naas_abi_core.services.iam.tests.iam_harness import IAMHarness
    from naas_abi_sdk.module import ModuleDependencies
    from naas_abi_sdk.permissions import default_manifest

    iam = _job_iam()
    h = IAMHarness(iam)
    # A previous start hosted the jobs of both modules.
    job_identity(iam, "acme.jobs")
    moved = iam.store.find_service_account(job_identity(iam, "acme.moved"))
    remote = h.service_account("module/zen/acme.moved")
    manifest = default_manifest(ModuleDependencies(services=("document",)))
    with h.as_(remote), pytest.raises(IAMConflictError, match="engine module"):
        iam.submit_manifest("acme.moved", "zen", manifest)

    hosts: list[_Host] = []
    loader = EngineJobLoader(
        _config(**jobs),
        credentials=TEST_TOKENS.source("engine"),
        documents_factory=lambda transport, module_id: f"docs:{module_id}",
        host_factory=lambda *a, **k: hosts.append(_Host(*a, **k)) or hosts[-1],
        iam=iam,
    )
    # acme.moved is no longer configured; acme.quiet (no jobs) never had an account.
    loader.start(
        {"acme.jobs": _Jobs(), "acme.quiet": _NoJobs()}, document_available=True
    )
    loader.stop()

    assert _holds_jobs(iam, "acme.jobs")
    assert not _holds_jobs(iam, "acme.moved")
    with h.as_(remote):
        iam.submit_manifest("acme.moved", "zen", manifest)
    h.admin("approve_manifest", remote.id)
    assert h.allowed("document:Put", "abi:document:document/acme.moved/c/d", remote)

    # Back in the engine: the same account, its id the engine's again.
    with as_service_account("engine"):
        assert job_identity(iam, "acme.moved") == moved.name
    assert iam.store.find_service_account(moved.name).id == moved.id
    assert not h.allowed("document:Put", "abi:document:document/acme.moved/c/d", remote)


def test_an_engine_without_iam_of_its_own_retires_nothing():
    from naas_abi_core.engine.engine_loaders.EngineJobLoader import job_identity

    iam = _job_iam()
    job_identity(iam, "acme.moved")
    # The loader finds no IAM through its modules (a client-role engine, tests).
    loader = _loader(_config(), [])
    loader.start({"acme.jobs": _Jobs()}, document_available=True)
    loader.stop()
    assert _holds_jobs(iam, "acme.moved")
