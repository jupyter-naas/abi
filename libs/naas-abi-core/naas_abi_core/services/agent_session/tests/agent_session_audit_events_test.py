"""The audit events of the session, machine and login operations: each
operation that an action authorizes records its domain event, with ids and
counts only (never a question's text, a token or a login's name)."""

from __future__ import annotations

import pytest

from naas_abi_core.services.agent_session.AgentSessionPorts import EventKind
from naas_abi_core.services.agent_session.LoginPorts import (
    CLAUDE_CODE_TOKEN,
    LoginNotFoundError,
)
from naas_abi_core.services.agent_session.ontologies.modules.AgentSessionEventOntology import (
    AgentSessionQuestionAsked,
    AgentSessionQuestionWithdrawn,
    AgentSessionResumed,
    AllMachinesListed,
    AllSessionsListed,
    LoginCreated,
    LoginDeleted,
    LoginUpdated,
)
from naas_abi_core.services.agent_session.tests.login_support import (
    fake_token,
    login_world,
)
from naas_abi_core.services.agent_session.tests.machine_support import (
    RecordedEvents,
    as_user,
    enrolled,
    machine_world,
)
from naas_abi_core.services.agent_session.tests.support import (
    build,
    of_kind,
    wait_for,
    wait_state,
    wait_turn_end,
)
from naas_abi_core.services.iam.names import anywhere
from naas_abi_core.services.iam.roles import PLATFORM_ADMIN
from naas_abi_core.services.iam.tests.authorization_contract import (
    contract_iam,
    wire,
)
from naas_abi_core.services.iam.tests.iam_harness import IAMHarness, statement


@pytest.fixture
def world(tmp_path):
    iam = contract_iam()
    h = IAMHarness(iam)
    events = RecordedEvents()
    service = wire(build(tmp_path), iam, events=events)
    service.start_runner("engine-1")
    yield service, h, events
    service.stop_runner()


def _own_sessions(h: IAMHarness, principal_id: str) -> None:
    h.grant(
        principal_id,
        statement(
            "Allow",
            ["agent_session:*"],
            [
                *anywhere(f"agent_session:session/{principal_id}/*"),
                *anywhere("agent_session:profile/*"),
            ],
        ),
    )


def test_a_resume_is_recorded(world):
    service, h, events = world
    alice = h.user("alice")
    _own_sessions(h, alice.id)
    with h.as_(actor="api", on_behalf_of=alice):
        session = service.start(
            workspace_id="ws-1", profile_id="fake", prompt="stderr exit"
        )
        turn = wait_for(
            lambda: (of_kind(service, session.id, EventKind.TURN_START) or [None])[0]
        )
        wait_turn_end(service, session.id, turn.data["turn_id"])
        wait_state(service, session.id, "stopped")
        assert events.of(AgentSessionResumed) == []
        service.resume(session.id)
    (resumed,) = events.of(AgentSessionResumed)
    assert (resumed.user, resumed.session_id) == (alice.id, session.id)
    assert (resumed.workspace_id, resumed.profile_id) == ("ws-1", "fake")


def test_a_question_is_recorded_by_its_request_never_its_text(world):
    service, h, events = world
    alice = h.user("alice")
    _own_sessions(h, alice.id)
    with h.as_(actor="api", on_behalf_of=alice):
        session = service.start(workspace_id="ws-1", profile_id="fake")
        wait_state(service, session.id, "idle")
        turn = service.prompt(session.id, "hold")
        wait_state(service, session.id, "running")
        request_id = service.ask(
            session.id, "Which colour is secret?", choices=["crimson", "teal"]
        )
        assert service.withdraw_question(session.id, request_id) is True
        # Not open any more: nothing more is recorded.
        assert service.withdraw_question(session.id, request_id) is False
        service.cancel(session.id)
        wait_turn_end(service, session.id, turn)
    (asked,) = events.of(AgentSessionQuestionAsked)
    assert (asked.user, asked.session_id) == (alice.id, session.id)
    assert (asked.request_id, asked.choice_count) == (request_id, 2)
    (withdrawn,) = events.of(AgentSessionQuestionWithdrawn)
    assert withdrawn.request_id == request_id
    recorded = repr(events.emitted)
    for text in ("Which colour", "crimson", "teal"):
        assert text not in recorded


def test_a_platform_admin_listing_every_session_is_recorded(world):
    service, h, events = world
    alice, bob, admin = h.user("alice"), h.user("bob"), h.user("root")
    _own_sessions(h, alice.id)
    _own_sessions(h, bob.id)
    h.attach(PLATFORM_ADMIN, admin.id)
    with h.as_(actor="api", on_behalf_of=alice):
        session = service.start(workspace_id="ws-1", profile_id="fake")
    wait_state(service, session.id, "idle")
    with h.as_(actor="api", on_behalf_of=bob):
        assert service.list_all().items == []
    assert events.of(AllSessionsListed) == []  # it read no one's session
    with h.as_(actor="api", on_behalf_of=admin):
        assert len(service.list_all(workspace_id="ws-1").items) == 1
    (listed,) = events.of(AllSessionsListed)
    assert (listed.user, listed.workspace_id, listed.count) == (admin.id, "ws-1", 1)


def test_a_platform_admin_listing_every_machine_is_recorded(tmp_path):
    w = machine_world(tmp_path)
    enrolled(w, w.alice)
    with as_user(w.bob):
        assert w.service.machines.list_all().items == []
    assert w.events.of(AllMachinesListed) == []
    with as_user(w.admin):
        assert len(w.service.machines.list_all(include_removed=True).items) == 1
    (listed,) = w.events.of(AllMachinesListed)
    assert (listed.user, listed.include_removed, listed.count) == (
        w.admin.id,
        True,
        1,
    )


def test_each_change_of_a_login_is_recorded_never_its_token_or_name(tmp_path):
    w = login_world(tmp_path)
    first = w.add(w.alice, name="Personal plan")
    second = w.add(w.alice, name="Second plan")
    logins = w.service.logins
    with as_user(w.alice):
        logins.rename_login(first.id, "Renamed plan")
        logins.replace_token(first.id, fake_token("y"))
        logins.replace_token(first.id, fake_token("z"), name="Renamed plan")
        logins.replace_token(first.id, fake_token("w"), name="Other plan")
        logins.set_order(CLAUDE_CODE_TOKEN, [second.id, first.id])
        logins.remove_login(second.id)
    created = w.events.of(LoginCreated)
    assert [(e.user, e.login_id) for e in created] == [
        (w.alice.id, first.id),
        (w.alice.id, second.id),
    ]
    assert {e.login_kind for e in created} == {CLAUDE_CODE_TOKEN}
    updated = w.events.of(LoginUpdated)
    assert [(e.login_id, e.change) for e in updated] == [
        (first.id, "name"),
        (first.id, "token"),
        (first.id, "token"),  # the same name: only the token changed
        (first.id, "token,name"),
        (None, "order"),
    ]
    (deleted,) = w.events.of(LoginDeleted)
    assert (deleted.user, deleted.login_id) == (w.alice.id, second.id)
    recorded = repr(w.events.emitted)
    for value in (
        fake_token(),
        fake_token("y"),
        fake_token("z"),
        fake_token("w"),
        "Personal",
        "Second",
        "Renamed",
        "Other",
    ):
        assert value not in recorded


def test_a_refused_change_of_a_login_records_nothing(tmp_path):
    w = login_world(tmp_path)
    login = w.add(w.alice)
    before = len(w.events.emitted)
    with as_user(w.bob):
        for call in (
            lambda: w.service.logins.rename_login(login.id, "Not mine"),
            lambda: w.service.logins.remove_login(login.id),
        ):
            with pytest.raises(LoginNotFoundError):
                call()
    assert len(w.events.emitted) == before
