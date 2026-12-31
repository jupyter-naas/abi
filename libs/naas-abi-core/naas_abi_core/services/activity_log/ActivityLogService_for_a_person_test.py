"""What is done for a person is in the person's log, also when the call could not record it itself: the person has no
access any more (they left, they are suspended, or their account is deleted), the key has a narrow scope, or a
coordinator acts for them."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from naas_abi_core import logger
from naas_abi_core.engine.call_context import (
    CallContext,
    Principal,
    as_service_account,
    current_call_context,
    use_call_context,
)
from naas_abi_core.services.activity_log.ActivityLogPort import ActivityEvent
from naas_abi_core.services.activity_log.ActivityLogService import ActivityLogService
from naas_abi_core.services.activity_log.adapters.secondary.ActivityLogSqliteAdapter import (
    ActivityLogSqliteAdapter,
)
from naas_abi_core.services.iam.agent_accounts import coordinator_account_name
from naas_abi_core.services.iam.IAMPorts import KeyRefusedError
from naas_abi_core.services.iam.tests.authorization_contract import contract_iam, wire
from naas_abi_core.services.iam.tests.iam_harness import NEXUS, IAMHarness, statement


@pytest.fixture
def h() -> IAMHarness:
    return IAMHarness(contract_iam())


@pytest.fixture
def log(h, tmp_path) -> Iterator[ActivityLogService]:
    service = ActivityLogService(ActivityLogSqliteAdapter(data_dir=str(tmp_path)))
    yield wire(service, h.iam)
    with as_service_account("engine"):
        service.shutdown()


@pytest.fixture
def lines() -> Iterator[list[str]]:
    seen: list[str] = []
    handler = logger.add(lambda message: seen.append(str(message)), level="WARNING")
    yield seen
    logger.remove(handler)


def _types(h: IAMHarness, log: ActivityLogService, person: str) -> list[str]:
    with h.as_(actor="engine"):
        return [e.event_type for e in log.query(person)]


@pytest.mark.parametrize("change", ["suspend_principal", "delete_principal"])
def test_the_engine_records_for_a_person_who_was_removed(h, log, lines, change):
    alice = h.user("alice")
    h.admin(change, alice.id)
    event = ActivityEvent(actor_id="another", event_type="agent_session.closed")
    with h.as_(actor="engine", on_behalf_of=alice):
        assert log.record_checked(event) is True
        log.record(event)
    assert _types(h, log, alice.id) == ["agent_session.closed"] * 2
    assert lines == []


@pytest.mark.parametrize("account", ["api", "engine"])
def test_what_a_key_with_a_narrow_scope_does_is_recorded(h, log, lines, account):
    """The key of an agent's session names no log in its scope: the agent's move is in its person's log all the same."""
    alice = h.user("alice")
    scope = (statement("Allow", ["work:MoveTask"], ["*"]),)
    event = ActivityEvent(actor_id="another", event_type="work.agent_move")
    with h.as_(actor=account, on_behalf_of=alice, scope=scope):
        own = f"abi:activity_log:actor/{alice.id}"
        assert not h.iam.authorize("activity_log:Record", own).allowed
        assert log.record_checked(event) is True
    assert _types(h, log, alice.id) == ["work.agent_move"]
    assert lines == []


def test_a_facade_makes_no_call_for_the_person(h):
    """A log served by another process: the call goes as the engine alone, as no key is given for a person who is not
    active, with the person as the event's actor."""
    calls: list[tuple[str | None, list[str]]] = []

    class Client:
        def record(self, event: ActivityEvent) -> None:
            raise KeyRefusedError()

        def record_many(self, events: list[ActivityEvent]) -> None:
            person = current_call_context().on_behalf_of
            calls.append((person.id if person else None, [e.actor_id for e in events]))

    alice = h.user("alice")
    client: Any = Client()
    with h.as_(actor="engine", on_behalf_of=alice):
        assert ActivityLogService(client).record_checked(
            ActivityEvent(actor_id=alice.id, event_type="x")
        )
    assert calls == [(None, [alice.id])]


def test_a_person_who_was_removed_records_nothing_themselves(h, log):
    alice = h.user("alice")
    h.admin("suspend_principal", alice.id)
    with h.as_(alice):
        assert (
            log.record_checked(ActivityEvent(actor_id=alice.id, event_type="x"))
            is False
        )
    assert _types(h, log, alice.id) == []


def test_what_a_coordinator_does_for_its_person_is_in_the_person_s_log(h, log, lines):
    h.iam._register_catalog(NEXUS)
    alice = h.user("alice")
    workspace = h.register("ws-1", "org-1")
    h.attach("builtin.member", alice.id, workspace)
    name = coordinator_account_name("org-1", alice.id, "workspace:ws-1")
    with as_service_account("work"):
        account = h.iam.create_agent_account(name, reach=[workspace])
    event = ActivityEvent(actor_id="another", event_type="agent_session.started")
    context = CallContext(
        principal=Principal(id=account.id, kind="service_account", name=name),
        on_behalf_of=Principal(id=alice.id, kind="user"),
    )
    with use_call_context(context):
        assert log.record_checked(event) is True
    assert _types(h, log, alice.id) == ["agent_session.started"]
    assert lines == []
