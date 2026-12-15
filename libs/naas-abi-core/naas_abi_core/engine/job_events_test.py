"""What the engine records of a module's jobs (#1868): the trigger, schedules
and cancel its broker control writes (``JobRunChange``), and the run an engine
module's host starts (``RunStarted``), for the caller; nothing when refused."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from naas_abi_core.engine.call_context import (
    CallContext,
    Principal,
    current_call_context,
)
from naas_abi_core.engine.engine_loaders.EngineJobLoader import job_authorizer
from naas_abi_core.engine.job_delegation_test import _api, _host_token, _world
from naas_abi_core.engine.nats_broker_control import BrokerControl, Refused, _Request
from naas_abi_core.services.discovery.ontologies.modules.DiscoveryEventOntology import (
    JobRunChange,
)
from naas_abi_core.services.discovery.ontologies.modules.ModuleRunEventOntology import (
    RunStarted,
)
from naas_abi_core.services.iam.tests.iam_harness import IAMHarness, statement
from naas_abi_sdk.transport import RPCError


class RecordingSink:
    def __init__(self) -> None:
        self.recorded: list[tuple[Any, CallContext]] = []

    def emit(self, event: Any) -> None:
        self.recorded.append((event, current_call_context()))

    @property
    def events(self) -> list[Any]:
        return [event for event, _ in self.recorded]


class _JetStream:
    def __init__(self, duplicate: bool = False) -> None:
        self.duplicate = duplicate
        self.published: list[str] = []

    async def publish(self, subject, body, headers=None, stream=None):
        self.published.append(subject)
        return SimpleNamespace(seq=7, duplicate=self.duplicate)


class _Connection:
    max_payload = 1 << 20

    def __init__(self) -> None:
        self.published: list[str] = []

    async def publish(self, subject, body, headers=None):
        self.published.append(subject)


def _control(iam, sink) -> BrokerControl:
    control = BrokerControl(iam, iam.verifier(), "nats://unused", events=sink)
    control._nc = _Connection()
    return control


def _trusted(control: BrokerControl, user=None) -> _Request:
    """``api``, for ``user`` or no one: the trusted caller Nexus is."""
    iam = control.iam
    api = iam.store.find_service_account("api")
    assert api is not None
    context = CallContext(
        principal=Principal(id=api.id, kind="service_account", name="api"),
        on_behalf_of=Principal(id=user, kind="user") if user else None,
    )
    return _Request(control, context, None)


FIELDS = {"project": "acme", "module_id": "people", "job": "nightly"}


def test_a_stored_trigger_is_recorded_once_for_the_caller():
    iam, *_ = _world()
    sink = RecordingSink()
    control = _control(iam, sink)
    request = _trusted(control)

    answer = asyncio.run(control._trigger(_JetStream(), dict(FIELDS), request))

    assert answer == {"seq": 7, "duplicate": False}
    ((event, context),) = sink.recorded
    assert isinstance(event, JobRunChange)
    assert (
        event.operation,
        event.project,
        event.module_id,
        event.job_name,
        event.run_id,
        event.trigger_kind,
    ) == ("trigger", "acme", "people", "nightly", "nightly:7", "manual")
    assert context.principal.name == "api"


def test_a_duplicate_trigger_stores_nothing_and_records_nothing():
    iam, *_ = _world()
    sink = RecordingSink()
    control = _control(iam, sink)
    asyncio.run(
        control._trigger(_JetStream(duplicate=True), dict(FIELDS), _trusted(control))
    )
    assert sink.events == []


def test_a_refused_trigger_or_cancel_records_nothing():
    iam, module, *_ = _world()
    sink = RecordingSink()
    control = _control(iam, sink)
    as_module = CallContext(
        principal=Principal(id=module.id, kind="service_account", name=module.name)
    )
    # A module whose broker grants do not cover the job.
    refused = _Request(
        control,
        as_module,
        SimpleNamespace(may_trigger=lambda subject: False, may_cancel=lambda s: False),
    )
    with pytest.raises(Refused):
        asyncio.run(control._trigger(_JetStream(), dict(FIELDS), refused))
    with pytest.raises(Refused):
        asyncio.run(control._cancel({**FIELDS, "run_id": "nightly:3"}, refused))
    assert sink.events == []


def test_a_cancel_is_recorded_with_its_run():
    iam, *_ = _world()
    sink = RecordingSink()
    control = _control(iam, sink)
    asyncio.run(control._cancel({**FIELDS, "run_id": "nightly:3"}, _trusted(control)))
    ((event, _),) = sink.recorded
    assert (event.operation, event.job_name, event.run_id) == (
        "cancel",
        "nightly",
        "nightly:3",
    )


def test_schedules_written_are_recorded_with_their_count(monkeypatch):
    from naas_abi_sdk import job_host

    async def nothing(*args, **kwargs):
        return None

    monkeypatch.setattr(job_host, "ensure_stream", nothing)
    monkeypatch.setattr(job_host, "set_schedules", nothing)
    iam, module, *_ = _world()
    sink = RecordingSink()
    control = _control(iam, sink)
    as_module = CallContext(
        principal=Principal(id=module.id, kind="service_account", name=module.name)
    )
    granted = SimpleNamespace(hosted_jobs={("acme", "nightly")})

    async def allowed(caller, action, resource):
        return True

    control.allowed = allowed  # type: ignore[method-assign]
    schedules = [{"Nats-Schedule": "@every 1h"}, {"Nats-Schedule": "@daily"}]
    asyncio.run(
        control._job(
            _JetStream(),
            "set_schedules",
            {"project": "acme", "job": "nightly", "schedules": schedules},
            _Request(control, as_module, granted),
        )
    )
    ((event, context),) = sink.recorded
    assert (event.operation, event.module_id, event.job_name, event.schedule_count) == (
        "schedule",
        "people",
        "nightly",
        2,
    )
    assert event.run_id is None
    assert context.principal.id == module.id


def test_a_broken_event_log_never_fails_a_trigger():
    class Broken:
        def emit(self, event):
            raise RuntimeError("event log down")

    iam, *_ = _world()
    control = _control(iam, Broken())
    answer = asyncio.run(
        control._trigger(_JetStream(), dict(FIELDS), _trusted(control))
    )
    assert answer["seq"] == 7


def test_an_engine_module_s_host_records_the_run_it_starts_for_the_caller():
    iam, module, bob, _, api = _world()
    sink = RecordingSink()
    authorize = job_authorizer(
        iam,
        iam.verifier(),
        "acme",
        "legacy",
        "job/legacy",
        frozenset({"pipeline.load"}),
        events=sink,
    )

    def ask(operation: str, job: str, caller: Principal, user):
        headers = {"Nats-Auth-Token": _host_token(iam, caller, user)}
        return asyncio.run(authorize(operation, job, f"{job}:1", headers, None))

    ask("trigger", "nightly", _api(api), bob)
    ask("trigger", "pipeline.load", _api(api), bob)
    assert [(type(e), e.run_kind, e.module_scope, e.run_id) for e in sink.events] == [
        (RunStarted, "job", "job/legacy/nightly", "nightly:1"),
        (RunStarted, "pipeline", "pipeline/legacy/pipeline.load", "pipeline.load:1"),
    ]
    # For the user the trigger was stored for.
    assert all(c.user is not None and c.user.id == bob.id for _, c in sink.recorded)

    sink.recorded.clear()
    # A cancel starts nothing; a refused trigger starts nothing.
    IAMHarness(iam).grant(
        bob.id,
        statement(
            "Allow", ["discovery:CancelJobRun"], ["abi:discovery:job_run/acme/legacy/*"]
        ),
    )
    ask("cancel", "nightly", _api(api), bob)
    as_module = Principal(id=module.id, kind="service_account", name=module.name)
    with pytest.raises(RPCError):
        ask("trigger", "nightly", as_module, None)
    assert sink.events == []
