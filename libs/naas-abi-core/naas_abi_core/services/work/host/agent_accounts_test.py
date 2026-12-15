"""The accounts of the work agents, as the work service keeps them: made at the first switch-on, suspended at a
switch-off and made active again at the next, deleted with their coordinator; each change and each consent in the
history; a delegation minted in process for each action, from the consent, never stored."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

import jwt
import pytest

from naas_abi_core.engine.call_context import (
    as_service_account,
    current_call_context,
    use_call_context,
)
from naas_abi_core.engine.nats_auth import AGENT_AUDIENCE
from naas_abi_core.engine.nats_test_tokens import TEST_TOKENS
from naas_abi_core.services.iam import agent_accounts, roles
from naas_abi_core.services.iam.IAMPorts import (
    TOKEN_TYPE_SESSION,
    PermissionDeniedError,
    TokenExchange,
)
from naas_abi_core.services.iam.tests.authorization_contract import contract_iam
from naas_abi_core.services.iam.tests.iam_harness import NEXUS, IAMHarness
from naas_abi_core.services.work.host.agent_accounts import AgentAccounts, NotActing
from naas_abi_core.services.work.host.history import InMemoryHistory

ORG = "org-1"


@dataclass(frozen=True)
class Consent:
    by: str
    at: datetime = datetime(2026, 12, 14, tzinfo=UTC)


class World:
    def __init__(self) -> None:
        self.iam = contract_iam()
        self.h = IAMHarness(self.iam)
        self.iam._register_catalog(NEXUS)
        self.workspace = self.h.register("ws-1", ORG)
        with as_service_account("engine"):
            self.p3 = self.iam.register_container(
                "work", "project", "3", parent=self.workspace
            ).name
            self.p4 = self.iam.register_container(
                "work", "project", "4", parent=self.workspace
            ).name
        self.alice = self.h.user("alice")
        self.bob = self.h.user("bob")
        for person in (self.alice, self.bob):
            self.h.attach(roles.MEMBER, person.id, self.workspace)
        self.history = InMemoryHistory()
        self.accounts = AgentAccounts(self.iam, self.history)
        self.name = agent_accounts.coordinator_account_name(
            ORG, self.alice.id, "project:3"
        )

    def switch_on(self, person=None, name=None):
        with self.h.as_(actor="api", on_behalf_of=person or self.alice):
            return self.accounts.switch_on(name or self.name, [self.p3])

    def allowed(self, action: str, resource: str) -> bool:
        return self.iam.authorize(action, resource).allowed

    def actions(self) -> list[tuple[str | None, str]]:
        return [(who, action) for who, action, _ in self.history.records]


@pytest.fixture
def world() -> World:
    return World()


def test_its_person_switches_it_on_and_consents(world):
    account = world.switch_on()
    assert (account.name, account.owner_id, account.status) == (
        world.name,
        world.alice.id,
        "active",
    )
    assert world.actions() == [
        (world.alice.id, "agent_account_created"),
        (world.alice.id, "coordinator_consent_given"),
    ]
    attributes = world.history.records[0][2]
    assert attributes["account_id"] == account.id
    assert attributes["person"] == world.alice.id
    assert attributes["reach"] == [world.p3]


def test_nobody_else_switches_it_on(world):
    with pytest.raises(PermissionDeniedError, match="Only its person"):
        world.switch_on(person=world.bob)
    with as_service_account("engine"), pytest.raises(PermissionDeniedError):
        world.accounts.switch_on(world.name, [world.p3])
    assert world.iam.store.find_service_account(world.name) is None
    assert world.history.records == []


def test_its_person_in_their_own_session_switches_it_on(world):
    with world.h.as_(world.alice):
        assert world.accounts.switch_on(world.name, [world.p3]).status == "active"


def test_code_that_acts_for_its_person_gives_no_consent(world):
    """Only the person gives the consent, in their own call: never a work agent's account that acts for them (one of
    their coordinators switching on another), nor the work service or the engine."""
    world.switch_on()
    other = agent_accounts.coordinator_account_name(ORG, world.alice.id, "workspace:w9")
    with (
        world.accounts.acting(world.name, Consent(by=world.alice.id)),
        pytest.raises(PermissionDeniedError, match="in their own call"),
    ):
        world.accounts.switch_on(other, [world.p3])
    for account in (roles.WORK_ACCOUNT, "engine"):
        with (
            world.h.as_(actor=account, on_behalf_of=world.alice),
            pytest.raises(PermissionDeniedError),
        ):
            world.accounts.switch_on(other, [world.p3])
    assert world.iam.store.find_service_account(other) is None
    assert [action for _who, action in world.actions()] == [
        "agent_account_created",
        "coordinator_consent_given",
    ]


def test_a_thread_or_a_master_opens_from_its_coordinators_consent(world):
    world.switch_on()
    consent = Consent(by=world.alice.id)
    thread = agent_accounts.thread_account_name(ORG, world.alice.id, "org-1:7")
    master = agent_accounts.master_account_name(ORG, world.alice.id)
    with world.accounts.acting(world.name, consent):
        assert world.accounts.open_from(thread, [world.p3], consent).status == "active"
    with as_service_account(roles.WORK_ACCOUNT):
        assert (
            world.accounts.open_from(
                master,
                [agent_accounts.parse_account(master).organisation_container],
                consent,
            ).status
            == "active"
        )
    # No consent of its own: it is the coordinator's.
    assert [action for _who, action in world.actions()][2:] == [
        "agent_account_created",
        "agent_account_created",
    ]
    with world.h.as_(world.alice), pytest.raises(ValueError, match="open_from"):
        world.accounts.switch_on(thread, [world.p3])
    with pytest.raises(ValueError, match="switch_on"):
        world.accounts.open_from(world.name, [world.p3], consent)
    other = agent_accounts.thread_account_name(ORG, world.alice.id, "org-1:8")
    for given, reason in (
        (None, "no_consent"),
        (Consent(by=world.bob.id), "consent_of_another"),
    ):
        with pytest.raises(NotActing) as refused:
            world.accounts.open_from(other, [world.p3], given)
        assert refused.value.reason == reason
    assert world.iam.store.find_service_account(other) is None


def test_each_action_runs_under_a_delegation_from_the_consent(world):
    account = world.switch_on()
    with world.accounts.acting(world.name, Consent(by=world.alice.id)) as context:
        assert current_call_context() is context
        assert (context.principal.id, context.principal.name) == (
            account.id,
            world.name,
        )
        assert (
            context.on_behalf_of is not None
            and context.on_behalf_of.id == world.alice.id
        )
        claims = jwt.decode(
            context.delegated_token, options={"verify_signature": False}
        )
        assert (claims["aud"], claims["sub"], claims["act"]["sub"]) == (
            AGENT_AUDIENCE,
            world.alice.id,
            account.id,
        )
        # Both sides decide: in its scope, and nowhere else.
        assert world.allowed("work:MoveTask", f"{world.p3}/work:task/1")
        assert not world.allowed("work:MoveTask", f"{world.p4}/work:task/1")
    # Never kept: the next block gets its own.
    assert current_call_context().delegated_token is None


@pytest.mark.parametrize(
    "consent, reason",
    [(None, "no_consent"), ("bob", "consent_of_another")],
)
def test_no_consent_no_delegation(world, consent, reason):
    world.switch_on()
    given = None if consent is None else Consent(by=world.bob.id)
    with pytest.raises(NotActing) as refused, world.accounts.acting(world.name, given):
        pass
    assert refused.value.reason == reason
    assert "does not act" in str(refused.value)


def test_a_switch_off_revokes_the_consent_and_stops_it_at_once(world):
    world.switch_on()
    consent = Consent(by=world.alice.id)
    with world.accounts.acting(world.name, consent) as before:
        pass
    with world.h.as_(actor="api", on_behalf_of=world.alice):
        world.accounts.switch_off(world.name)
        assert (
            world.accounts.switch_off(world.name).status == "suspended"
        )  # again: nothing more
    with (
        pytest.raises(NotActing, match="switched it off") as refused,
        world.accounts.acting(world.name, consent),
    ):
        pass
    assert refused.value.reason == "switched_off"
    # A delegation made before is denied at its next check.
    with use_call_context(before):
        assert not world.allowed("work:GetTask", f"{world.p3}/work:task/1")
    # The next switch-on makes it active again: the same account.
    again = world.switch_on()
    assert again.status == "active"
    assert world.actions()[2:] == [
        (world.alice.id, "coordinator_consent_revoked"),
        (world.alice.id, "agent_account_suspended"),
        (world.alice.id, "agent_account_resumed"),
        (world.alice.id, "coordinator_consent_given"),
    ]


@pytest.mark.parametrize(
    "method, reason",
    [("suspend_principal", "person_suspended"), ("delete_principal", "person_deleted")],
)
def test_a_person_suspended_or_deleted_gets_no_delegation(world, method, reason):
    world.switch_on()
    world.h.admin(method, world.alice.id)
    with (
        pytest.raises(NotActing) as refused,
        world.accounts.acting(world.name, Consent(by=world.alice.id)),
    ):
        pass
    assert refused.value.reason == reason


def test_it_is_deleted_with_its_coordinator(world):
    world.switch_on()
    with as_service_account(roles.WORK_ACCOUNT):
        deleted = world.accounts.delete(world.name, "project_deleted")
        assert world.accounts.delete(world.name, "project_deleted").status == "deleted"
    assert deleted is not None and deleted.status == "deleted"
    with (
        pytest.raises(NotActing) as refused,
        world.accounts.acting(world.name, Consent(by=world.alice.id)),
    ):
        pass
    assert refused.value.reason == "account_deleted"
    assert world.actions()[2:] == [
        (roles.WORK_ACCOUNT, "coordinator_consent_revoked"),
        (roles.WORK_ACCOUNT, "agent_account_deleted"),
    ]
    assert world.history.records[-1][2]["why"] == "project_deleted"


def test_a_delete_after_a_switch_off_revokes_no_consent_again(world):
    world.switch_on()
    with world.h.as_(actor="api", on_behalf_of=world.alice):
        world.accounts.switch_off(world.name)
    with as_service_account(roles.WORK_ACCOUNT):
        world.accounts.delete(world.name, "left_organisation")
    assert [action for _who, action in world.actions()][2:] == [
        "coordinator_consent_revoked",
        "agent_account_suspended",
        "agent_account_deleted",
    ]


def test_a_thread_follows_its_task_to_another_project(world):
    name = agent_accounts.thread_account_name(ORG, world.alice.id, "org-1:7")
    consent = Consent(by=world.alice.id)
    world.accounts.open_from(name, [world.p3], consent)
    with world.accounts.acting(name, consent):
        assert not world.allowed("work:GetTask", f"{world.p4}/work:task/2")
    with as_service_account(roles.WORK_ACCOUNT):
        world.accounts.follow(name, [world.p3, world.p4])
    with world.accounts.acting(name, consent):
        assert world.allowed("work:GetTask", f"{world.p4}/work:task/2")
    assert world.history.records[-1][1] == "agent_account_reach"


def test_over_nats_the_delegation_travels_as_it_is(world, monkeypatch):
    """A call over NATS for the account's person carries the delegation, never the engine's own for the person: the
    account's side still decides there. An account's context without one calls nothing."""
    from naas_abi_core.engine.call_context import CallContext, Principal
    from naas_abi_core.engine.nats_rpc import NatsRPCClient

    world.switch_on()
    client = NatsRPCClient("nats://unused:4222", TEST_TOKENS.source("engine"))
    try:
        with world.accounts.acting(world.name, Consent(by=world.alice.id)) as context:
            assert (
                client._current_token(client._served_user()) == context.delegated_token
            )
        bare = CallContext(
            principal=Principal(
                id=context.principal.id, kind="service_account", name=world.name
            ),
            on_behalf_of=context.on_behalf_of,
        )
        for context in (bare, CallContext(principal=bare.principal)):
            with (
                use_call_context(context),
                pytest.raises(PermissionDeniedError, match="its delegation"),
            ):
                client._current_token(client._served_user())
    finally:
        client.close()


def test_a_stream_read_in_another_thread_still_sends_the_delegation(world, monkeypatch):
    """A stream records who acts when it opens: frames read in another thread, outside the block, still carry the
    account's delegation, never the engine's own for the person (wider: the account's policy would not apply)."""
    import threading
    from types import SimpleNamespace

    from naas_abi_proto.transfer.v1 import transfer_pb2

    from naas_abi_core.engine.nats_rpc import NatsRPCClient

    world.switch_on()
    client = NatsRPCClient("nats://unused:4222", TEST_TOKENS.source("engine"))
    sent = []
    replies = {
        transfer_pb2.OpenResponse: transfer_pb2.OpenResponse(id="s", chunk_bytes=1024),
        transfer_pb2.StartResponse: transfer_pb2.StartResponse(),
        transfer_pb2.ReadResponse: transfer_pb2.ReadResponse(done=True),
        transfer_pb2.CloseResponse: transfer_pb2.CloseResponse(),
    }

    def fake_call(subject, request, response_cls, **kwargs):
        sent.append(
            client._current_token(kwargs["user"], kwargs["scope"], kwargs["acting"])
        )
        return replies[response_cls]

    monkeypatch.setattr(client, "_call", fake_call)
    monkeypatch.setattr(
        client,
        "_run_coro",
        lambda coro, **_: (coro.close(), SimpleNamespace(max_payload=1 << 20))[1],
    )
    try:
        with world.accounts.acting(world.name, Consent(by=world.alice.id)) as context:
            stream = client._transfer_stream("abi.t", "get", b"", lambda e: None)
            frames = stream.__enter__()
        reader = threading.Thread(
            target=lambda: (list(frames), stream.__exit__(None, None, None))
        )
        reader.start()
        reader.join()
    finally:
        client.close()
    assert len(sent) >= 3 and set(sent) == {context.delegated_token}


def test_the_next_hop_sends_the_delegation_on(world):
    """A host that serves the account's call keeps its verified delegation on the context, so a call it makes over
    NATS for the person sends it on unchanged: never the engine's own, never an internal error. A first party's
    delegation is not kept (its host's own carries the user)."""
    from naas_abi_core.engine.nats_identity import AUTH_HEADER, caller_context
    from naas_abi_core.engine.nats_rpc import NatsRPCClient

    world.switch_on()
    verifier = world.iam.verifier(("abi:nats", AGENT_AUDIENCE))
    with world.accounts.acting(world.name, Consent(by=world.alice.id)) as context:
        token = context.delegated_token
    served = caller_context({AUTH_HEADER: token}, verifier)
    assert (served.principal.name, served.delegated_token) == (world.name, token)
    client = NatsRPCClient("nats://unused:4222", TEST_TOKENS.source("engine"))
    try:
        with use_call_context(served):
            assert client._current_token(client._served_user()) == token
    finally:
        client.close()
    with as_service_account("engine"):
        engine_delegation = world.iam.exchange_token(
            TokenExchange(
                subject_token=world.alice.id,
                subject_token_type=TOKEN_TYPE_SESSION,
                audience=AGENT_AUDIENCE,
            )
        ).token
    assert (
        caller_context({AUTH_HEADER: engine_delegation}, verifier).delegated_token
        is None
    )


def test_a_delegation_past_half_its_life_is_renewed(world):
    """A long block keeps its delegation alive: at half its life, the engine's source renews it at IAM (the same
    account and person, at most eight hours from its start), and the call sends the renewal."""
    from naas_abi_core.engine.nats_auth import RenewingTokenSource
    from naas_abi_core.engine.nats_credentials import renewal
    from naas_abi_core.engine.nats_rpc import NatsRPCClient

    account = world.switch_on()
    now = [0.0]
    source = RenewingTokenSource(
        "engine",
        lambda: world.iam.issue_service_token("engine"),
        renew=renewal(world.iam, "engine"),
        clock=lambda: now[0],
    )
    client = NatsRPCClient("nats://unused:4222", source)
    try:
        with world.accounts.acting(world.name, Consent(by=world.alice.id)) as context:
            first = context.delegated_token
            claims = jwt.decode(first, options={"verify_signature": False})
            now[0] = claims["iat"] + 1
            assert client._current_token(client._served_user()) == first
            now[0] = (claims["iat"] + claims["exp"]) / 2 + 1
            renewed = client._current_token(client._served_user())
            assert renewed != first
            assert client._current_token(client._served_user()) == renewed
            # Near the end of the renewal's life: renewed again, from the renewal (the first token is past its
            # life by then).
            later = jwt.decode(renewed, options={"verify_signature": False})
            now[0] = later["exp"] - 1
            third = client._current_token(client._served_user())
            assert third not in (first, renewed)
    finally:
        client.close()
    for token in (renewed, third):
        again = jwt.decode(token, options={"verify_signature": False})
        assert (again["aud"], again["sub"], again["act"]["sub"]) == (
            AGENT_AUDIENCE,
            world.alice.id,
            account.id,
        )
