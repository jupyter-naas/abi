"""IAM's action log (#1865): what enforcement records, and when.

ADR 20261209_activity_permissions_bridge, points 6 and 7: every allowed write
and admin action once its call succeeded (``ActionPerformed``, typed with its
action class), every refusal where it is made (``ActionDenied``), never a probe,
a filtered listing, an allowed read, nor the log's own writes."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from naas_abi_core.engine.call_context import (
    CallContext,
    as_service_account,
    use_call_context,
)
from naas_abi_core.engine.nats_dispatch import DomainRPCDispatcher
from naas_abi_core.services.event.adapters.secondary.EventSQLiteAdapter import (
    EventSQLiteAdapter,
)
from naas_abi_core.services.event.EventService import EventService
from naas_abi_core.services.iam import action_log
from naas_abi_core.services.iam.action_log import ActionLogPolicy
from naas_abi_core.services.iam.IAMPorts import (
    PermissionDeniedError,
    ResourceNotFoundError,
)
from naas_abi_core.services.iam.IAMService import IAMService
from naas_abi_core.services.iam.ontologies.modules.ActionEventOntology import (
    ActionDenied,
    ActionPerformed,
)
from naas_abi_core.services.iam.tests.iam_harness import (
    IAMHarness,
    graph,
    statement,
)

ABI = "http://ontology.naas.ai/abi/"
TRACE = "0af7651916cd43dd8448eb211c80319c"
G = graph("sales")


class _Sink:
    def __init__(self) -> None:
        self.batches: list[list[Any]] = []

    def __call__(self, events: list[Any]) -> None:
        self.batches.append(list(events))

    @property
    def events(self) -> list[Any]:
        return [event for batch in self.batches for event in batch]


@pytest.fixture
def sink() -> _Sink:
    return _Sink()


def _log(sink: _Sink, **policy: Any) -> action_log.ActionLog:
    log = action_log.configure(ActionLogPolicy(**policy), sink)
    assert log is not None
    return log


@pytest.fixture
def bob(h: IAMHarness):
    h.register()
    bob = h.user("bob")
    h.grant(
        bob.id,
        statement(
            "Allow", ["triple_store:Query", "triple_store:Insert"], ["*"], sid="Work"
        ),
        statement("Deny", ["triple_store:DropGraph"], ["*"], sid="NoDrops"),
    )
    return bob


def _as(h: IAMHarness, record) -> Any:
    context = h.context(record)
    return use_call_context(
        CallContext(principal=context.principal, trace_id=TRACE, container=None)
    )


def test_nothing_is_noted_until_the_log_is_configured(iam, h, bob, sink):
    with _as(h, bob):
        iam.require("triple_store:Insert", G)
    log = _log(sink)
    log.flush()
    assert sink.events == []


def test_an_allowed_write_is_recorded_once_its_call_returned(iam, h, bob, sink):
    log = _log(sink)
    with _as(h, bob), action_log.action_scope():
        iam.require("triple_store:Insert", G)
        log.flush()
        assert sink.events == []  # still running
    log.flush()

    [event] = sink.events
    assert isinstance(event, ActionPerformed)
    assert event.action_name == "triple_store:Insert"
    assert event.action_class == f"{ABI}action/triple_store/Insert"
    assert event.access_level == "write"
    assert event.resource_name == G
    assert event.outcome == "performed"
    assert event.decision_reason == "allow"
    assert event.statement_sid == "Work"
    assert event.policy_id is not None
    assert event.decided_by == "actor"
    assert event.actor_id == bob.id
    assert event.principal_id == bob.id
    assert event.trace_id == TRACE
    assert event.duration_ms is not None and event.duration_ms >= 0


def test_a_call_that_raises_records_nothing_it_was_allowed(iam, h, bob, sink):
    log = _log(sink)
    with pytest.raises(RuntimeError), _as(h, bob), action_log.action_scope():
        iam.require("triple_store:Insert", G)
        raise RuntimeError("the backend failed")
    log.flush()
    assert sink.events == []
    assert log.stats()["discarded"] == 1


def test_a_failed_scope_records_nothing(iam, h, bob, sink):
    log = _log(sink)
    with _as(h, bob), action_log.action_scope() as scope:
        iam.require("triple_store:Insert", G)
        scope.fail()  # an HTTP error status
    log.flush()
    assert sink.events == []


def test_a_nested_call_hands_its_actions_to_the_outer_one(iam, h, bob, sink):
    log = _log(sink)
    with pytest.raises(RuntimeError), _as(h, bob), action_log.action_scope():
        with action_log.action_scope():
            iam.require("triple_store:Insert", G)
        log.flush()
        assert sink.events == []
        raise RuntimeError("the outer call failed")
    log.flush()
    assert sink.events == []


def test_the_same_action_on_the_same_resource_is_recorded_once_per_call(
    iam, h, bob, sink
):
    log = _log(sink)
    with _as(h, bob), action_log.action_scope():
        iam.require("triple_store:Insert", G)
        iam.require("triple_store:Insert", G)
        iam.require("triple_store:Insert", graph("hr"))
    log.flush()
    assert [e.resource_name for e in sink.events] == [G, graph("hr")]


def test_without_a_boundary_an_allowed_action_is_recorded_at_once(iam, h, bob, sink):
    log = _log(sink)
    with _as(h, bob):
        iam.require("triple_store:Insert", G)
    log.flush()
    assert [type(e) for e in sink.events] == [ActionPerformed]


def test_allowed_reads_are_not_recorded_unless_sampled(iam, h, bob, sink):
    log = _log(sink)
    with _as(h, bob), action_log.action_scope():
        iam.require("triple_store:Query", G)
    log.flush()
    assert sink.events == []

    log = _log(sink, read_sample_rate=1.0)
    with _as(h, bob), action_log.action_scope():
        iam.require("triple_store:Query", G)
    log.flush()
    assert [(e.action_name, e.access_level) for e in sink.events] == [
        ("triple_store:Query", "read")
    ]


def test_a_refusal_is_recorded_where_it_is_made_with_the_deny_that_made_it(
    iam, h, bob, sink
):
    log = _log(sink)
    with pytest.raises(RuntimeError), _as(h, bob), action_log.action_scope():
        with pytest.raises(PermissionDeniedError):
            iam.require("triple_store:DropGraph", G)
        raise RuntimeError("the call fails with its refusal")
    log.flush()

    [event] = sink.events
    assert isinstance(event, ActionDenied)
    assert event.action_name == "triple_store:DropGraph"
    assert event.action_class == f"{ABI}action/triple_store/DropGraph"
    assert event.access_level == "admin"
    assert event.outcome == "denied"
    assert event.decision_reason == "explicit_deny"
    assert event.statement_sid == "NoDrops"
    assert event.policy_id is not None
    assert event.actor_id == bob.id
    assert event.trace_id == TRACE
    assert event.duration_ms is not None


def test_a_hidden_resource_is_a_refusal_too(iam, h, sink):
    h.register()
    stranger = h.user("stranger")
    log = _log(sink)
    with _as(h, stranger), pytest.raises(ResourceNotFoundError):
        iam.require("triple_store:Query", G)
    log.flush()

    [event] = sink.events
    assert isinstance(event, ActionDenied)
    assert (event.outcome, event.decision_reason) == ("not_found", "implicit_deny")
    assert event.policy_id is None


def test_probes_and_listings_record_nothing(iam, h, bob, sink):
    log = _log(sink)
    with _as(h, bob), action_log.action_scope():
        iam.authorize("triple_store:DropGraph", G)
        iam.authorize("triple_store:Insert", G)
        iam.filter("triple_store:DropGraph", [G])
    log.flush()
    assert sink.events == []


def test_the_logs_own_writes_and_the_engines_bookkeeping_are_not_actions(iam, h, sink):
    log = _log(sink)
    with as_service_account("engine"), action_log.action_scope():
        iam.require("triple_store:Insert", G)
    action_log.allowed("event:Append", "abi:event:event_type/x")
    action_log.denied("event:Append", "abi:event:event_type/x", visible=True)
    action_log.denied("activity_log:Record", "abi:activity_log:actor/x", visible=True)
    log.flush()
    assert sink.events == []
    assert log.stats()["skipped_principal"] == 1


def test_a_heartbeats_runs_are_not_recorded_its_refusals_are(sink):
    from naas_abi_core.services.discovery.iam_catalog import CATALOG as DISCOVERY

    assert next(a for a in DISCOVERY.actions if a.name == "Renew").heartbeat
    log = _log(sink)
    lease = "abi:discovery:module/p/m"
    with as_service_account("module-runner"):
        action_log.allowed("discovery:Renew", lease)
        action_log.allowed("discovery:Register", lease)
        action_log.denied("discovery:Renew", lease, visible=True)
    log.flush()
    assert [(type(e), e.action_name) for e in sink.events] == [
        (ActionPerformed, "discovery:Register"),
        (ActionDenied, "discovery:Renew"),
    ]
    assert log.stats()["heartbeat"] == 1


def test_denials_can_be_turned_off(iam, h, sink):
    h.register()
    stranger = h.user("stranger")
    log = _log(sink, denials=False)
    with _as(h, stranger), pytest.raises(ResourceNotFoundError):
        iam.require("triple_store:Query", G)
    log.flush()
    assert sink.events == []


def test_a_disabled_log_is_not_configured(sink):
    assert action_log.configure(ActionLogPolicy(enabled=False), sink) is None
    assert action_log.current() is None


def test_a_nats_dispatch_is_a_boundary(iam, h, bob, sink):
    log = _log(sink)
    dispatcher = DomainRPCDispatcher("test", max_workers=1)

    def insert(_: object) -> None:
        iam.require("triple_store:Insert", G)

    def failing(_: object) -> None:
        iam.require("triple_store:Insert", graph("hr"))
        raise ValueError("the backend refused the data")

    async def run() -> None:
        with _as(h, bob):
            await dispatcher.call(insert, None)
            with pytest.raises(ValueError):
                await dispatcher.call(failing, None)

    try:
        asyncio.run(run())
    finally:
        dispatcher.close()
    log.flush()
    assert [e.resource_name for e in sink.events] == [G]


def test_the_records_reach_the_event_log_in_one_batch(
    tmp_path, iam: IAMService, h, bob
):
    """End to end in process: the engine's event log stores them (one
    ``append_many``), and they read back typed, as Activity lists them."""
    events = EventService(EventSQLiteAdapter(str(tmp_path / "events.sqlite")))

    def send(batch: list[Any]) -> None:
        with as_service_account("engine"):
            events.publish_many(batch)

    log = action_log.configure(ActionLogPolicy(), send)
    assert log is not None
    with _as(h, bob), action_log.action_scope():
        iam.require("triple_store:Insert", G)
        with pytest.raises(PermissionDeniedError):
            iam.require("triple_store:DropGraph", G)
    log.flush()

    stored = events.query_stored()
    assert {row.event_type for row in stored} == {
        f"{ABI}ActionPerformed",
        f"{ABI}ActionDenied",
    }
    denied = events.query(ActionDenied)
    assert [(e.action_name, e.statement_sid, e.actor_id) for e in denied] == [
        ("triple_store:DropGraph", "NoDrops", bob.id)
    ]
    assert log.stats()["sent"] == 2
