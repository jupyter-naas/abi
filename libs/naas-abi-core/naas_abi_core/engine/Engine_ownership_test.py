"""Engine.load and shutdown with the ownership lease (NATS mode)."""

import asyncio
import threading
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from naas_abi_core.engine.engine_loaders.EngineOwnershipLoader import _in_thread
from naas_abi_core.engine.nats_sessions import SessionHost
from naas_abi_core.engine.ownership.adapters.secondary.lease_memory import InMemoryLease
from naas_abi_core.engine.ownership.ownership_service import (
    Claim,
    EngineAlreadyServing,
    EngineOwnership,
    OwnershipState,
    OwnershipTiming,
)
from naas_abi_core.engine.ownership.ownership_service_test import FlakyLease
from naas_abi_core.engine.ownership.tests.lease__secondary_adapter__generic_test import (
    holder,
)
from naas_abi_core.services.vector_store.VectorStoreService import VectorStoreService

CONFIG = (
    "api: {}\n"
    "global_config: {ai_mode: cloud, skip_ontology_loading: true}\n"
    "modules: []\n"
    "services: {secret: {secret_adapters: []}}\n"
    "nats: {service_key: abi_sk_aaaaaaaaaaaaaaaa_dGVzdC1vbmx5LXNlcnZpY2Uta2V5}\n"
)


def primary(order: list[str]) -> MagicMock:
    adapter = MagicMock()
    adapter.stop = AsyncMock(side_effect=lambda: order.append("stop_primary"))
    return adapter


class SessionPrimary(SessionHost):
    """A primary that owns sessions (transfers, streams), recording its handover."""

    def __init__(self, order: list[str], *, stuck: bool = False):
        self.order, self.stuck = order, stuck

    async def stop_accepting(self) -> None:
        self.order.append("stop_accepting")

    async def sessions_finished(self) -> None:
        self.order.append("sessions_finished")
        if self.stuck:
            await asyncio.Event().wait()

    async def stop(self) -> None:
        self.order.append("stop_sessions")


@pytest.fixture
def parts(monkeypatch):
    from naas_abi_core.engine.Engine import Engine
    from naas_abi_core.engine.engine_loaders.EngineJobLoader import EngineJobLoader
    from naas_abi_core.engine.engine_loaders.EngineNATSLoader import EngineNATSLoader
    from naas_abi_core.engine.engine_loaders.EngineOwnershipLoader import (
        EngineOwnershipLoader,
    )

    order: list[str] = []
    found = SimpleNamespace(
        order=order,
        claim=MagicMock(return_value=Claim.SERVING),
        keep=MagicMock(),
        take_over=MagicMock(),
        release=MagicMock(side_effect=lambda: order.append("release")),
        close=MagicMock(side_effect=lambda: order.append("close_lease")),
        start_jobs=MagicMock(side_effect=lambda *a, **k: order.append("start_jobs")),
        stop_jobs=MagicMock(side_effect=lambda: order.append("stop_jobs")),
        expose=MagicMock(side_effect=lambda services: [primary(order)]),
        backfill=MagicMock(),
    )
    # The endpoints are stubbed: built-in modules must not query them.
    monkeypatch.setattr(Engine, "on_initialized", lambda self: None)
    monkeypatch.setattr(EngineOwnershipLoader, "claim", found.claim)
    monkeypatch.setattr(EngineOwnershipLoader, "keep", found.keep)
    monkeypatch.setattr(
        EngineOwnershipLoader, "take_over_in_background", found.take_over
    )
    monkeypatch.setattr(EngineOwnershipLoader, "release", found.release)
    monkeypatch.setattr(EngineOwnershipLoader, "close", found.close)
    monkeypatch.setattr(EngineJobLoader, "start", found.start_jobs)
    monkeypatch.setattr(EngineJobLoader, "stop", found.stop_jobs)
    monkeypatch.setattr(EngineNATSLoader, "expose_services", found.expose)
    monkeypatch.setattr(
        "naas_abi_core.services.vector_store.CollectionModelBackfill."
        "start_collection_model_backfill",
        found.backfill,
    )
    monkeypatch.setattr(EngineNATSLoader, "expose_overflow", lambda self, primaries: [])
    monkeypatch.setattr(
        "naas_abi_core.engine.nats_runtime.run_coro",
        lambda coro, *a, **k: __import__("asyncio").run(coro),
    )
    monkeypatch.setattr("naas_abi_core.engine.nats_runtime.close", MagicMock())
    # A client engine's agent memory is the serving engine's: no broker here.
    monkeypatch.setattr(
        "naas_abi_core.services.agent.DocumentCheckpointSaver.DocumentCheckpointSaver.setup",
        lambda self: None,
    )
    return found


def new_engine(**engine):
    from naas_abi_core.engine.Engine import Engine

    if not engine:
        return Engine(CONFIG)
    settings = ", ".join(f"{key}: {value}" for key, value in engine.items())
    return Engine(
        CONFIG.replace(
            "nats: {service_key: ",
            f"nats: {{engine: {{{settings}}}, service_key: ",
        )
    )


def test_a_serving_engine_exposes_hosts_jobs_and_keeps_its_lease(parts):
    engine = new_engine()

    engine.load()

    parts.expose.assert_called_once()
    parts.start_jobs.assert_called_once()
    parts.keep.assert_called_once()
    parts.take_over.assert_not_called()
    # The store it owns: the collections' models are backfilled from their vectors.
    parts.backfill.assert_called_once()
    (store,) = parts.backfill.call_args.args
    assert isinstance(store, VectorStoreService)
    engine.shutdown()


def test_a_client_engine_serves_nothing_and_hosts_no_jobs(parts):
    parts.claim.return_value = None
    engine = new_engine()

    engine.load()

    parts.expose.assert_not_called()
    parts.start_jobs.assert_not_called()
    parts.keep.assert_not_called()
    parts.take_over.assert_not_called()
    parts.backfill.assert_not_called()  # the serving engine's store
    engine.shutdown()


def test_a_client_engine_reaches_every_service_through_nats_and_loads_none(
    parts, monkeypatch
):
    from naas_abi_core.engine.context import get_default_agent_checkpointer
    from naas_abi_core.engine.engine_loaders.EngineServiceLoader import (
        EngineServiceLoader,
    )
    from naas_abi_core.engine.nats_rpc import NatsRPCClient
    from naas_abi_core.services.bus.adapters.secondary.NATSJetStreamAdapter import (
        NATSJetStreamAdapter,
    )
    from naas_abi_core.services.model_registry.adapters.secondary.model_registry_client import (
        ModelRegistryNATSClient,
    )

    monkeypatch.setattr(
        EngineServiceLoader,
        "load_services",
        MagicMock(side_effect=AssertionError("a client engine loads no service")),
    )
    parts.claim.return_value = None
    engine = new_engine()

    engine.load()

    services = engine.services
    for name in (
        "object_storage",
        "document",
        "dataset",
        "kv",
        "email",
        "activity_log",
        "coding_environment",
        "source_control",
        "vector_store",
        "events",
        "triple_store",
    ):
        assert isinstance(getattr(services, name).adapter, NatsRPCClient), name
    assert all(isinstance(a, NatsRPCClient) for a in services.secret.adapters)
    assert all(isinstance(a, NatsRPCClient) for _, a in services.cache.adapters)
    assert isinstance(services.bus.adapter, NATSJetStreamAdapter)
    assert isinstance(services.model_registry, ModelRegistryNATSClient)
    # Agents keep their memory in the serving engine's document service.
    memory = get_default_agent_checkpointer()
    assert isinstance(memory.documents.adapter, NatsRPCClient)
    parts.expose.assert_not_called()
    engine.shutdown()


def test_a_client_engine_carries_users_with_an_iam_that_calls_by_its_key_alone(
    parts,
):
    """The engine's tokens carry the users it serves through the serving
    engine's IAM, and that IAM is called with the engine's own key: asked
    through the delegating source, a delegation would wait on itself."""
    parts.claim.return_value = None
    engine = new_engine()

    engine.load()

    credentials = engine._Engine__credentials
    iam = engine._Engine__client_iam
    assert credentials._delegate is not None
    assert iam._credentials is not credentials
    assert iam._credentials._delegate is None
    assert iam._credentials.identity == credentials.identity == "engine"
    engine.shutdown()
    assert engine._Engine__client_iam is None


def test_a_client_engine_leaves_the_ontologies_to_the_serving_engine(
    parts, monkeypatch
):
    from naas_abi_core.engine.engine_loaders.EngineOntologyLoader import (
        EngineOntologyLoader,
    )

    load_ontologies = MagicMock()
    monkeypatch.setattr(EngineOntologyLoader, "load_ontologies", load_ontologies)
    parts.claim.return_value = None
    engine = new_engine()
    engine.configuration.global_config.skip_ontology_loading = False

    engine.load()

    load_ontologies.assert_not_called()
    engine.shutdown()


def test_a_standby_engine_serves_and_hosts_jobs_only_after_the_handover(parts):
    parts.claim.return_value = Claim.STANDBY
    engine = new_engine()

    engine.load()

    parts.expose.assert_not_called()
    parts.start_jobs.assert_not_called()
    parts.backfill.assert_not_called()
    start_serving = parts.take_over.call_args.args[0]
    start_serving()
    parts.expose.assert_called_once()
    parts.start_jobs.assert_called_once()
    parts.backfill.assert_called_once()
    engine.shutdown()


def test_an_engine_that_finds_another_serving_fails_before_loading_services(
    parts, monkeypatch
):
    from naas_abi_core.engine.engine_loaders.EngineServiceLoader import (
        EngineServiceLoader,
    )

    load_services = MagicMock()
    monkeypatch.setattr(EngineServiceLoader, "load_services", load_services)
    parts.claim.side_effect = EngineAlreadyServing(holder("other"))
    engine = new_engine()

    with pytest.raises(EngineAlreadyServing):
        engine.load()

    load_services.assert_not_called()
    parts.expose.assert_not_called()
    engine.shutdown()
    parts.close.assert_called_once()


def test_a_load_that_fails_after_the_claim_releases_the_lease_and_stops_serving(
    parts, monkeypatch
):
    from naas_abi_core.engine.engine_loaders.EngineModuleLoader import (
        EngineModuleLoader,
    )

    def broken_module(*args, **kwargs):
        parts.order.append("load_modules")
        raise ImportError("a module failed to import")

    monkeypatch.setattr(EngineModuleLoader, "load_modules", broken_module)
    engine = new_engine()

    with pytest.raises(ImportError):
        engine.load()

    # Served, then failed: nothing may keep the kernel subjects or the lease.
    assert parts.order == ["load_modules", "release", "stop_primary", "close_lease"]
    parts.start_jobs.assert_not_called()
    parts.keep.assert_not_called()
    engine.shutdown()
    assert parts.order[-1] == "close_lease"


def test_fencing_stops_serving_and_restoring_serves_again(parts):
    engine = new_engine()
    engine.load()
    callbacks = parts.keep.call_args.kwargs

    callbacks["on_fenced"]()
    assert parts.order[-1] == "stop_primary"

    callbacks["on_restored"]()
    assert parts.expose.call_count == 2
    engine.shutdown()


def with_work(engine, order: list[str]) -> MagicMock:
    """A work service on the loaded engine, recording its starts and stops."""
    work = MagicMock()
    work.start.side_effect = lambda owner, **_: order.append("start_work")
    work.stop.side_effect = lambda **_: order.append("stop_work")
    engine._Engine__services._Services__work = work
    return work


def work_switched(engine) -> None:
    """Waits for the starts and stops of the work host that the lease callbacks queued."""
    engine._Engine__switch_work(lambda: None).result(10)


def test_fencing_releases_the_work_lease_and_restoring_takes_it_again(parts):
    engine = new_engine()
    engine.load()
    work = with_work(engine, parts.order)
    callbacks = parts.keep.call_args.kwargs
    parts.order.clear()

    # The work lease is in the document store, which a fenced engine may still reach: it goes all the same, so
    # that the engine that serves now serves the work service too.
    callbacks["on_fenced"]()
    work_switched(engine)
    assert parts.order == ["stop_primary", "stop_work"]

    callbacks["on_restored"]()
    work_switched(engine)
    assert parts.order[-1] == "start_work"
    (owner,) = work.start.call_args.args
    assert owner == engine.instance_id
    # The work host's own loop ticks the schedules; with jobs, after the kernel job.
    assert work.start.call_args.kwargs == {"job_ticks": engine.hosts_jobs}
    engine.shutdown()


def test_the_forge_access_runs_only_while_the_engine_serves(parts, monkeypatch):
    """Started with the lease, halted at once when a fence starts, and stopped for good
    at the shutdown, also after a start that the lease callbacks queued."""
    from naas_abi_core.services.source_control import forge_access_host

    made: list[MagicMock] = []

    def host(source_control, iam, settings, uses) -> MagicMock:
        made.append(MagicMock(uses=uses, settings=settings))
        return made[-1]

    monkeypatch.setattr(forge_access_host, "ForgeAccessHost", host)
    engine = new_engine()
    nexus = MagicMock()
    engine.register_git_token_uses("nexus", nexus)
    engine.load()
    callbacks = parts.keep.call_args.kwargs
    (first,) = made
    first.start.assert_called_once()
    assert first.settings.mode == "enforce"
    assert first.uses["nexus"] is nexus
    late = MagicMock()
    engine.register_git_token_uses("late", late)
    first.add_uses.assert_called_once_with("late", late)

    busy = threading.Event()
    engine._Engine__switch_work(lambda: busy.wait(10))
    callbacks["on_fenced"]()
    first.halt.assert_called_once()  # before the queue gets to the stop
    first.stop.assert_not_called()
    callbacks["on_restored"]()
    busy.set()
    engine.shutdown()

    first.stop.assert_called_once()
    (_, second) = made
    assert set(second.uses) >= {"nexus", "late"}
    second.stop.assert_called_once()


def test_a_client_engine_never_touches_the_forge(parts, monkeypatch):
    from naas_abi_core.services.source_control import forge_access_host

    host = MagicMock()
    monkeypatch.setattr(forge_access_host, "ForgeAccessHost", host)
    parts.claim.return_value = None
    engine = new_engine()
    engine.load()
    engine.shutdown()
    host.assert_not_called()


def test_a_lost_lease_releases_the_work_lease_before_the_process_stops(
    parts, monkeypatch
):
    terminate = MagicMock(side_effect=lambda: parts.order.append("terminate"))
    monkeypatch.setattr(
        "naas_abi_core.engine.engine_loaders.EngineOwnershipLoader._terminate_process",
        terminate,
    )
    engine = new_engine()
    engine.load()
    with_work(engine, parts.order)
    parts.order.clear()

    engine._Engine__ownership._lost()

    assert parts.order == ["stop_work", "terminate"]
    engine.shutdown()


def test_a_fence_while_a_work_call_runs_still_lets_the_engine_lease_be_renewed(parts):
    """The work host waits for its calls in flight at a stop, for longer than the fence time: the fence callback
    does not wait for it, so the renewals go on, and the engine serves again once NATS answers."""
    engine = new_engine()
    engine.load()
    callbacks = parts.keep.call_args.kwargs
    call_ends = threading.Event()
    stopping = threading.Event()
    work = with_work(engine, parts.order)

    def stop_after_the_call(**_) -> None:
        stopping.set()
        assert call_ends.wait(10)
        parts.order.append("stop_work")

    work.stop.side_effect = stop_after_the_call
    timing = OwnershipTiming(lease_seconds=0.4, standby_timeout_seconds=5)

    async def scenario() -> None:
        lease = FlakyLease(InMemoryLease())
        ownership = EngineOwnership(lease, holder("me"), timing)
        assert await ownership.claim() is Claim.SERVING
        keeping = asyncio.create_task(
            ownership.keep(
                on_fenced=_in_thread(callbacks["on_fenced"], "on_fenced"),
                on_restored=_in_thread(callbacks["on_restored"], "on_restored"),
            )
        )
        lease.failing = True
        await asyncio.sleep(timing.lease_seconds * 0.75)
        assert ownership.state is OwnershipState.FENCED
        assert await asyncio.to_thread(stopping.wait, 5)

        # NATS answers again while the work call still runs: the lease is renewed.
        lease.failing = False
        await asyncio.sleep(timing.lease_seconds)
        assert ownership.state is OwnershipState.SERVING
        assert not call_ends.is_set()
        assert (await lease.read()).holder == holder("me")
        call_ends.set()
        await ownership.release()
        await keeping

    asyncio.run(scenario())
    work_switched(engine)
    # The work host starts again only after its stop ended.
    assert parts.order[-2:] == ["stop_work", "start_work"]
    engine.shutdown()


def test_shutdown_stops_the_work_host_after_what_the_lease_callbacks_queued(parts):
    engine = new_engine()
    engine.load()
    with_work(engine, parts.order)
    callbacks = parts.keep.call_args.kwargs
    busy = threading.Event()
    engine._Engine__switch_work(lambda: busy.wait(10))  # what the callbacks queue waits
    parts.order.clear()
    callbacks["on_fenced"]()
    callbacks["on_restored"]()
    assert [step for step in parts.order if step.endswith("_work")] == []
    busy.set()

    engine.shutdown()

    work_order = [step for step in parts.order if step.endswith("_work")]
    assert work_order == ["stop_work", "start_work", "stop_work"]


def test_shutdown_releases_the_lease_after_jobs_and_before_the_primaries(parts):
    engine = new_engine()
    engine.load()
    parts.order.clear()

    engine.shutdown()
    engine.shutdown()

    assert parts.order == ["stop_jobs", "release", "stop_primary", "close_lease"]


def test_a_rollout_on_local_backends_fails_before_any_backend_opens(monkeypatch):
    from naas_abi_core.engine.Engine import Engine
    from naas_abi_core.engine.engine_loaders.EngineOwnershipLoader import (
        EngineOwnershipLoader,
    )
    from naas_abi_core.engine.engine_loaders.EngineServiceLoader import (
        EngineServiceLoader,
    )
    from naas_abi_core.engine.ownership.ownership_service import (
        LocalBackendsCannotHandOver,
    )

    monkeypatch.setenv("ABI_ROLLOUT_ID", "v2")
    load_services = MagicMock()
    monkeypatch.setattr(EngineServiceLoader, "load_services", load_services)
    lease = MagicMock(side_effect=AssertionError("the lease must not be touched"))
    monkeypatch.setattr(EngineOwnershipLoader, "_jetstream_ownership", lease)
    engine = Engine(CONFIG)  # every service on its default, local adapter

    with pytest.raises(LocalBackendsCannotHandOver) as raised:
        engine.load()

    assert "document" in raised.value.local_backends
    load_services.assert_not_called()
    lease.assert_not_called()
    engine.shutdown()


def test_the_lease_and_the_sessions_carry_the_engine_instance_id(parts, monkeypatch):
    from naas_abi_core.engine.engine_loaders.EngineOwnershipLoader import (
        EngineOwnershipLoader,
    )
    from naas_abi_core.engine.nats_transfer import TransferHost

    loaders: list[EngineOwnershipLoader] = []

    def claim(self):
        loaders.append(self)
        return Claim.STANDBY

    async def no_frames(*args):
        if False:
            yield b""

    hosts: list[TransferHost] = []

    def expose(services):
        hosts.append(TransferHost("t", "s", no_frames, operations=("get",)))
        return []

    monkeypatch.setattr(EngineOwnershipLoader, "claim", claim)
    parts.expose.side_effect = expose
    engine = new_engine()

    engine.load()
    start_serving = parts.take_over.call_args.args[0]
    start_serving()  # the standby took the lease

    assert loaders[0].holder.instance_id == engine.instance_id
    assert hosts[0].owner == engine.instance_id
    assert new_engine().instance_id != engine.instance_id
    engine.shutdown()


def test_shutdown_ends_the_shared_subjects_before_the_sessions(parts):
    parts.expose.side_effect = lambda services: [
        SessionPrimary(parts.order),
        primary(parts.order),
    ]
    engine = new_engine()
    engine.load()
    parts.order.clear()

    engine.shutdown()

    assert parts.order == [
        "stop_jobs",
        "release",
        "stop_accepting",
        "stop_primary",
        "sessions_finished",
        "sessions_finished",  # again: a call answered meanwhile may park its reply
        "stop_sessions",
        "close_lease",
    ]


def test_sessions_still_open_at_the_drain_deadline_are_closed(parts):
    parts.expose.side_effect = lambda services: [
        SessionPrimary(parts.order, stuck=True)
    ]
    engine = new_engine(drain_seconds=0.3)
    engine.load()
    parts.order.clear()

    started = time.monotonic()
    engine.shutdown()

    assert 0.3 <= time.monotonic() - started < 3
    assert parts.order[-2:] == ["stop_sessions", "close_lease"]


def test_fencing_closes_the_sessions_at_once(parts):
    parts.expose.side_effect = lambda services: [
        SessionPrimary(parts.order, stuck=True)
    ]
    engine = new_engine()
    engine.load()
    parts.order.clear()

    started = time.monotonic()
    parts.keep.call_args.kwargs["on_fenced"]()

    assert time.monotonic() - started < 1
    assert parts.order == ["stop_sessions"]
    engine.shutdown()


def test_without_drain_time_shutdown_closes_the_sessions_at_once(parts):
    parts.expose.side_effect = lambda services: [
        SessionPrimary(parts.order, stuck=True)
    ]
    engine = new_engine(drain_seconds=0)
    engine.load()
    parts.order.clear()

    engine.shutdown()

    assert parts.order == ["stop_jobs", "release", "stop_sessions", "close_lease"]
