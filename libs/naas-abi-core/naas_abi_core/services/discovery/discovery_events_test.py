"""Discovery's domain events (#1868): recorded once a change is made, for the
caller, never on a refusal or a failure."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from naas_abi_core.engine.call_context import (
    CallContext,
    Principal,
    as_service_account,
    current_call_context,
    service_account,
)
from naas_abi_core.services.agent.ontologies.modules.AgentEventOntology import (
    AgentRunCancelled,
)
from naas_abi_core.services.discovery.discovery_service import (
    DiscoveryError,
    DiscoveryService,
)
from naas_abi_core.services.discovery.discovery_service_test import (
    MemoryRegistry,
    registration,
)
from naas_abi_core.services.discovery.ontologies.modules.DiscoveryEventOntology import (
    ModuleRegistered,
    ModuleUnregistered,
)
from naas_abi_core.services.discovery.ontologies.modules.ModuleRunEventOntology import (
    RunStarted,
)
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.iam.tests.authorization_contract import contract_iam
from naas_abi_core.services.iam.tests.iam_harness import IAMHarness, statement
from naas_abi_proto.discovery.v1 import discovery_pb2 as pb

PROVIDER = "provider-identity"


class RecordingSink:
    """An ``EventService``'s ``emit``: each event with the call it was made in."""

    def __init__(self) -> None:
        self.recorded: list[tuple[Any, CallContext]] = []

    def emit(self, event: Any) -> None:
        self.recorded.append((event, current_call_context()))

    @property
    def events(self) -> list[Any]:
        return [event for event, _ in self.recorded]


class BrokenSink:
    def emit(self, event: Any) -> None:
        raise RuntimeError("event log down")


def _service(**kwargs: Any) -> tuple[DiscoveryService, RecordingSink]:
    sink = RecordingSink()
    return DiscoveryService(
        MemoryRegistry(), clock=lambda: 0.0, events=sink, **kwargs
    ), sink


def _provider() -> pb.RegisterRequest:
    req = registration("research", "instance")
    req.descriptor.agents.add(
        name="Researcher", contract_major=1, capabilities=["agent.invoke.v1"]
    )
    for name, kind in (
        ("ingest", ""),
        ("sync", "workflow"),
        ("pipeline.load", "workflow"),
    ):
        job = req.descriptor.jobs.add(
            name=name, contract_major=1, max_concurrency=1, max_attempts=1
        )
        if kind:
            job.kind = kind
        else:
            job.triggers.add(kind="cron", spec="0 0 6 * * *")
    return req


async def _ready(service: DiscoveryService) -> pb.RegisterRequest:
    req = _provider()
    await service.register(req, PROVIDER)
    await service.renew(
        pb.RenewRequest(
            instance_id="instance", lease_token=req.lease_token, initialized=True
        ),
        PROVIDER,
    )
    return req


def _for_user(user_id: str) -> CallContext:
    return CallContext(
        principal=service_account("api"),
        on_behalf_of=Principal(id=user_id, kind="user"),
    )


def test_a_new_registration_is_recorded_once_never_its_repetition():
    async def scenario():
        service, sink = _service()
        req = registration("research", "r-1")
        await service.register(req, "research")
        await service.register(req, "research")  # the same instance again

        assert len(sink.events) == 1
        (event,) = sink.events
        assert isinstance(event, ModuleRegistered)
        assert (event.module_id, event.instance_id) == ("research", "r-1")
        # Only metadata: the lease token never travels.
        assert req.lease_token not in event.model_dump_json()

    asyncio.run(scenario())


def test_a_refused_registration_records_nothing():
    async def scenario():
        service, sink = _service()
        await service.register(registration("research", "r-1"), "research")
        sink.recorded.clear()
        # Another principal may not take a module id another one holds.
        with pytest.raises(DiscoveryError):
            await service.register(registration("research", "r-2"), "intruder")
        assert sink.events == []

    asyncio.run(scenario())


def test_unregistering_and_evicting_are_recorded_with_their_cause():
    async def scenario():
        service, sink = _service()
        mine, stuck = registration("research", "r-1"), registration("research", "r-2")
        for req in (mine, stuck):
            await service.register(req, "research")
        sink.recorded.clear()

        await service.unregister(
            pb.UnregisterRequest(instance_id="r-1", lease_token=mine.lease_token),
            "research",
        )
        # Gone already: nothing removed, nothing recorded.
        await service.unregister(
            pb.UnregisterRequest(instance_id="r-1", lease_token=mine.lease_token),
            "research",
        )
        await service.evict(pb.EvictRequest(instance_id="r-2"), "engine")

        assert [
            (type(e), e.module_id, e.instance_id, e.cause) for e in sink.events
        ] == [
            (ModuleUnregistered, "research", "r-1", "unregistered"),
            (ModuleUnregistered, "research", "r-2", "evicted"),
        ]

    asyncio.run(scenario())


def test_a_refused_unregistration_or_eviction_records_nothing():
    async def scenario():
        service, sink = _service()
        await service.register(registration("research", "r-1"), "research")
        sink.recorded.clear()
        with pytest.raises(DiscoveryError):
            await service.unregister(
                pb.UnregisterRequest(instance_id="r-1", lease_token="wrong" * 8),
                "research",
            )
        with pytest.raises(DiscoveryError, match="PERMISSION_DENIED"):
            await service.evict(pb.EvictRequest(instance_id="r-1"), "other-module")
        with pytest.raises(DiscoveryError, match="INSTANCE_NOT_FOUND"):
            await service.evict(pb.EvictRequest(instance_id="missing"), "engine")
        assert sink.events == []

    asyncio.run(scenario())


def test_an_agent_run_cancel_is_recorded_for_the_caller_never_a_poll():
    async def scenario():
        service, sink = _service()
        req = await _ready(service)
        sink.recorded.clear()

        def poll(operation: str) -> pb.AuthorizeAgentRequest:
            return pb.AuthorizeAgentRequest(
                instance_id="instance",
                lease_token=req.lease_token,
                agent_name="Researcher",
                operation=operation,
                invocation_id="run-1",
                run_owner="ada",
            )

        for operation in ("status", "event"):
            await service.authorize_agent(poll(operation), PROVIDER, _for_user("ada"))
        assert sink.events == []

        await service.authorize_agent(poll("cancel"), PROVIDER, _for_user("ada"))
        ((event, context),) = sink.recorded
        assert isinstance(event, AgentRunCancelled)
        assert (event.module_id, event.agent_name, event.invocation_id) == (
            "research",
            "Researcher",
            "run-1",
        )
        assert context.user is not None and context.user.id == "ada"

    asyncio.run(scenario())


def test_a_refused_agent_run_cancel_records_nothing():
    async def scenario():
        iam = contract_iam()
        h = IAMHarness(iam)
        service, sink = _service(iam=iam)
        with as_service_account("engine"):
            req = await _ready(service)
        ada, bob = h.user("ada"), h.user("bob")
        for user in (ada, bob):
            h.attach("builtin.platform.member", user.id)
        sink.recorded.clear()
        cancel = pb.AuthorizeAgentRequest(
            instance_id="instance",
            lease_token=req.lease_token,
            agent_name="Researcher",
            operation="cancel",
            invocation_id="run-1",
            run_owner=ada.id,
        )
        # Bob cannot reach Ada's run.
        with pytest.raises(DiscoveryError, match="INVOCATION_NOT_FOUND"):
            await service.authorize_agent(cancel, PROVIDER, _for_user(bob.id))
        assert sink.events == []
        await service.authorize_agent(cancel, PROVIDER, _for_user(ada.id))
        assert [type(e) for e in sink.events] == [AgentRunCancelled]

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "job,kind",
    [("ingest", "job"), ("sync", "workflow"), ("pipeline.load", "pipeline")],
)
def test_a_run_a_module_s_host_starts_is_recorded_with_its_module_scope(job, kind):
    async def scenario():
        service, sink = _service()
        req = await _ready(service)
        sink.recorded.clear()
        await service.authorize_job(
            pb.AuthorizeJobRequest(
                instance_id="instance",
                lease_token=req.lease_token,
                job_name=job,
                operation="trigger",
                run_id=f"{job}:7",
            ),
            PROVIDER,
            _for_user("ada"),
        )
        ((event, context),) = sink.recorded
        assert isinstance(event, RunStarted)
        assert (
            event.run_kind,
            event.module_scope,
            event.module_id,
            event.run_name,
            event.run_id,
            event.project,
        ) == (kind, f"{kind}/research/{job}", "research", job, f"{job}:7", "default")
        assert context.user is not None and context.user.id == "ada"

    asyncio.run(scenario())


def test_a_job_cancel_or_a_refused_trigger_starts_no_run():
    async def scenario():
        iam = contract_iam()
        h = IAMHarness(iam)
        service, sink = _service(iam=iam)
        with as_service_account("engine"):
            req = await _ready(service)
        sink.recorded.clear()

        def job(operation: str, run_id: str = "") -> pb.AuthorizeJobRequest:
            return pb.AuthorizeJobRequest(
                instance_id="instance",
                lease_token=req.lease_token,
                job_name="sync",
                operation=operation,
                run_id=run_id,
            )

        careful = h.user("careful")
        h.attach("builtin.platform.member", careful.id)
        h.grant(
            careful.id,
            statement(
                "Deny",
                ["discovery:TriggerJob"],
                ["abi:discovery:job/default/research/sync"],
            ),
        )
        with pytest.raises(PermissionDeniedError):
            await service.authorize_job(job("trigger"), PROVIDER, _for_user(careful.id))

        module = h.service_account("caller-module")
        h.grant(
            module.id,
            statement(
                "Allow",
                ["discovery:CancelJobRun"],
                ["abi:discovery:job_run/default/research/*"],
            ),
        )
        # A cancel is the engine's JobRunChange (broker control), never a start.
        await service.authorize_job(
            job("cancel", "sync:3"),
            PROVIDER,
            CallContext(principal=service_account("caller-module")),
        )
        assert sink.events == []

    asyncio.run(scenario())


def test_a_broken_event_log_never_fails_the_change():
    async def scenario():
        service = DiscoveryService(
            MemoryRegistry(), clock=lambda: 0.0, events=BrokenSink()
        )
        req = registration("research", "r-1")
        await service.register(req, "research")
        await service.unregister(
            pb.UnregisterRequest(instance_id="r-1", lease_token=req.lease_token),
            "research",
        )

    asyncio.run(scenario())


def test_without_an_event_sink_nothing_is_recorded_and_nothing_fails():
    async def scenario():
        service = DiscoveryService(MemoryRegistry(), clock=lambda: 0.0)
        req = await _ready(service)
        await service.authorize_job(
            pb.AuthorizeJobRequest(
                instance_id="instance",
                lease_token=req.lease_token,
                job_name="ingest",
                operation="trigger",
            ),
            PROVIDER,
            _for_user("ada"),
        )
        await service.evict(pb.EvictRequest(instance_id="instance"), "engine")

    asyncio.run(scenario())
