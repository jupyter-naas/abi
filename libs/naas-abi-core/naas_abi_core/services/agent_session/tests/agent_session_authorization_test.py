"""Agent sessions authorize every operation, in process (the NATS contract
comes with the NATS adapters). A session is personal: another user gets not
found, the owner acts, a platform admin lists every session and reads it, read
only."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from naas_abi_core.engine.call_context import (
    CallContext,
    as_service_account,
    service_account,
    use_call_context,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    Answer,
    Session,
    SessionNotFoundError,
    SessionState,
)
from naas_abi_core.services.agent_session.tests.support import (
    build,
    wait_state,
)
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.iam.names import anywhere
from naas_abi_core.services.iam.roles import MEMBER, PLATFORM_ADMIN
from naas_abi_core.services.iam.tests.authorization_contract import (
    AuthorizationContract,
    contract_iam,
    wire,
)
from naas_abi_core.services.iam.tests.iam_harness import NEXUS, IAMHarness, statement

T0 = datetime(2026, 12, 1, tzinfo=UTC)


class AgentSessionContract(AuthorizationContract):
    NOT_FOUND = (SessionNotFoundError,)

    @pytest.fixture(params=["in_process"])
    def transport(self, request):
        return request.param

    @pytest.fixture
    def owner(self, contract_iam, tmp_path):
        service = wire(build(tmp_path), contract_iam)
        service.start_runner("engine-1")
        yield service
        service.stop_runner()

    @pytest.fixture(autouse=True)
    def _caller(self, caller):
        self.who = caller.id if caller.kind == "user" else (caller.name or caller.id)

    def stored(self, owner, principal: str) -> str:
        """An idle session of ``principal``, written directly (no agent)."""
        session = owner.store.create_session(
            Session(
                id=f"s-{principal}",
                owner=principal,
                workspace_id="ws-1",
                profile_id="fake",
                state=SessionState.IDLE,
                created_at=T0,
                updated_at=T0,
                last_activity_at=T0,
            )
        )
        return session.id


class TestGetSession(AgentSessionContract):
    ACTION = "agent_session:GetSession"

    def prepare(self, owner):
        self.session = self.stored(owner, "engine")

    def resource(self, owner):
        return f"abi:agent_session:session/engine/{self.session}"

    def call(self, service):
        return service.get(self.session)


class TestReadEvents(AgentSessionContract):
    ACTION = "agent_session:ReadEvents"

    def prepare(self, owner):
        self.session = self.stored(owner, "engine")

    def resource(self, owner):
        return f"abi:agent_session:session/engine/{self.session}"

    def call(self, service):
        return service.events(self.session)


class TestStartSession(AgentSessionContract):
    ACTION = "agent_session:StartSession"

    def resource(self, owner):
        return f"abi:agent_session:session/{self.who}/-"

    def call(self, service):
        return service.start(workspace_id="ws-1", profile_id="fake")


class TestCancel(AgentSessionContract):
    """A write of the caller's own session (only the owner acts on one)."""

    ACTION = "agent_session:Cancel"

    def prepare(self, owner):
        self.session = self.stored(owner, self.who)

    def resource(self, owner):
        return f"abi:agent_session:session/{self.who}/{self.session}"

    def call(self, service):
        return service.cancel(self.session)


# -- ownership, placement, the admin view -----------------------------------------------


@pytest.fixture
def world(tmp_path):
    iam = contract_iam()
    h = IAMHarness(iam)
    service = wire(build(tmp_path), iam)
    service.start_runner("engine-1")
    yield service, h
    service.stop_runner()


def _own_sessions(h: IAMHarness, principal_id: str) -> None:
    h.grant(
        principal_id,
        statement(
            "Allow",
            ["agent_session:*"],
            anywhere(f"agent_session:session/{principal_id}/*"),
        ),
    )


def test_another_user_gets_not_found_and_the_owner_acts(world):
    service, h = world
    alice, bob = h.user("alice"), h.user("bob")
    _own_sessions(h, alice.id)
    _own_sessions(h, bob.id)
    with h.as_(actor="api", on_behalf_of=alice):
        session = service.start(
            workspace_id="ws-1", profile_id="fake", prompt="permission"
        )
    assert session.owner == alice.id  # the call's user, never a request field
    wait_state(service, session.id, "waiting")
    with h.as_(actor="api", on_behalf_of=bob):
        for call in (
            lambda: service.get(session.id),
            lambda: service.events(session.id),
            lambda: service.stream(session.id),
            lambda: service.prompt(session.id, "text"),
            lambda: service.answer(session.id, "r", Answer(option_id="allow")),
            lambda: service.cancel(session.id),
            lambda: service.resume(session.id),
            lambda: service.close(session.id),
        ):
            with pytest.raises(SessionNotFoundError):
                call()
        assert service.list().items == []
    with h.as_(actor="api", on_behalf_of=alice):
        assert [s.id for s in service.list().items] == [session.id]
        assert service.cancel(session.id) is True
        wait_state(service, session.id, "idle")
        assert service.close(session.id).state == SessionState.CLOSED


def test_a_platform_admin_lists_every_session_and_reads_it_only(world):
    service, h = world
    alice, admin = h.user("alice"), h.user("root")
    _own_sessions(h, alice.id)
    h.attach(PLATFORM_ADMIN, admin.id)
    with h.as_(actor="api", on_behalf_of=alice):
        session = service.start(workspace_id="ws-1", profile_id="fake")
    wait_state(service, session.id, "idle")
    bob = h.user("bob")
    _own_sessions(h, bob.id)
    with h.as_(actor="api", on_behalf_of=bob):
        assert service.list_all().items == []  # filtered per session: not bob's
    with h.as_(actor="api", on_behalf_of=admin):
        assert service.list().items == []  # its own: none
        assert [s.id for s in service.list_all().items] == [session.id]
        assert service.get(session.id).owner == alice.id
        assert service.events(session.id)
        for call in (
            lambda: service.prompt(session.id, "text"),
            lambda: service.cancel(session.id),
            lambda: service.resume(session.id),
            lambda: service.close(session.id),
            lambda: service.answer(session.id, "r", Answer(option_id="allow")),
        ):
            with pytest.raises(PermissionDeniedError):
                call()
    assert service.store.get_session(session.id).state == SessionState.IDLE


def test_a_session_is_placed_in_the_container_of_the_start_call(world):
    service, h = world
    h.iam._register_catalog(NEXUS)
    ws_1 = h.register("ws-1")
    alice = h.user("alice")
    # A workspace member reaches its own sessions there, through its role.
    h.attach(MEMBER, alice.id, scope=ws_1)
    with use_call_context(
        CallContext(
            principal=service_account("api"),
            on_behalf_of=h.context(alice).principal,
            container=ws_1,
        )
    ):
        session = service.start(workspace_id="ws-1", profile_id="fake")
        assert session.container == ws_1
        wait_state(service, session.id, "idle")
        assert service.get(session.id).id == session.id
    assert h.iam.resolve_placement("agent_session", f"{alice.id}/{session.id}") == ws_1
    bob = h.user("bob")
    h.attach(MEMBER, bob.id, scope=ws_1)
    # A member of the same workspace: another person's session is not found.
    with h.as_(actor="api", on_behalf_of=bob), pytest.raises(SessionNotFoundError):
        service.get(session.id)


def test_an_anonymous_call_starts_nothing(world):
    service, _h = world
    with pytest.raises((SessionNotFoundError, PermissionDeniedError)):
        service.start(workspace_id="ws-1", profile_id="fake")
    with as_service_account("engine"):
        assert service.list_all().items == []
