"""Agent sessions authorize every operation, in process and over NATS alike. A
session is personal: another user gets not found, the owner acts, a platform
admin lists every session and reads it, read only. Over NATS the caller is the
verified token's: a delegated token acts for its user only."""

from __future__ import annotations

import threading
from dataclasses import replace
from datetime import UTC, datetime
from typing import ClassVar

import pytest

from naas_abi_core.engine.call_context import (
    CallContext,
    as_service_account,
    current_call_context,
    service_account,
    use_call_context,
)
from naas_abi_core.engine.nats_test_tokens import TEST_TOKENS
from naas_abi_core.services.agent_session.adapters.primary.agent_session__primary_adapter__NATS import (
    AgentSessionPrimaryAdapterNATS,
)
from naas_abi_core.services.agent_session.adapters.secondary.AgentSessionSecondaryAdapterNATSClient import (
    AgentSessionSecondaryAdapterNATSClient,
)
from naas_abi_core.services.agent_session.adapters.secondary.StaticAdapters import (
    OfferCheckStaticAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    Answer,
    InvalidContentError,
    NotTakenOverError,
    SandboxPolicyConflictError,
    Session,
    SessionNotFoundError,
    SessionState,
    TakeoverUnsupportedError,
)
from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
    AllowedHost,
    HostPattern,
    Placement,
    SandboxPolicyDocument,
)
from naas_abi_core.services.agent_session.tests.nats_support import (
    RemoteService,
    Served,
    workspace_container,
)
from naas_abi_core.services.agent_session.tests.support import (
    FAKE,
    FAKE_TUI,
    build,
    wait_state,
)
from naas_abi_core.services.iam.IAMPorts import (
    PermissionDeniedError,
    ResourceNotFoundError,
)
from naas_abi_core.services.iam.names import PLATFORM, anywhere, resource_name
from naas_abi_core.services.iam.roles import MEMBER, PLATFORM_ADMIN
from naas_abi_core.services.iam.tests.authorization_contract import (
    JWT_SECRET,
    AuthorizationContract,
    contract_iam,
    nats_server,
    wire,
)
from naas_abi_core.services.iam.tests.iam_harness import NEXUS, IAMHarness, statement

T0 = datetime(2026, 12, 1, tzinfo=UTC)


class AgentSessionContract(AuthorizationContract):
    NOT_FOUND: ClassVar[tuple[type[BaseException], ...]] = (SessionNotFoundError,)

    @pytest.fixture
    def owner(self, contract_iam, tmp_path):
        service = wire(build(tmp_path), contract_iam)
        service.start_runner("engine-1")
        yield service
        service.stop_runner()

    def primary(self, owner):
        return AgentSessionPrimaryAdapterNATS(owner, JWT_SECRET)

    def facade(self, nats_url, identity):
        # The operations over NATS; a start in the workspace's container.
        return RemoteService(
            None,
            AgentSessionSecondaryAdapterNATSClient(
                nats_url, TEST_TOKENS.source(identity)
            ),
        )

    def close_facade(self, facade):
        facade._client.close_connection()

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
    """Over NATS a session starts in its workspace's container (the call's),
    which IAM knows: the create is checked on the name placed there."""

    ACTION = "agent_session:StartSession"
    # No session yet: over NATS a refused start is IAM's not-found (in process,
    # the service's own, a subclass of it).
    NOT_FOUND = (ResourceNotFoundError,)

    @pytest.fixture(autouse=True)
    def _transport(self, transport):
        self.over_nats = transport == "nats"

    def prepare(self, owner):
        owner.services.iam._register_catalog(NEXUS)
        IAMHarness(owner.services.iam).register("ws-1")

    def resource(self, owner):
        return resource_name(
            "agent_session",
            "session",
            [self.who, "-"],
            kind="path",
            container=workspace_container("ws-1") if self.over_nats else PLATFORM,
        )

    def call(self, service):
        return service.start(workspace_id="ws-1", profile_id="fake")

    def _grant(self, h, caller, *statements):
        """Placing the new session checks the create on its own name too (a
        container IAM knows): the caller's sessions there, as a role gives."""
        own = statement(
            "Allow",
            [self.ACTION],
            [f"{workspace_container('ws-1')}/agent_session:session/{self.who}/*"],
        )
        # A start uses a profile: the built-in ``fake``, in the call's container.
        use = statement(
            "Allow", ["agent_session:UseProfile"], anywhere("agent_session:profile/*")
        )
        h.grant(caller.id, *statements, use, *([own] if self.over_nats else []))


class TestCancel(AgentSessionContract):
    """A write of the caller's own session (only the owner acts on one)."""

    ACTION = "agent_session:Cancel"

    def prepare(self, owner):
        self.session = self.stored(owner, self.who)

    def resource(self, owner):
        return f"abi:agent_session:session/{self.who}/{self.session}"

    def call(self, service):
        return service.cancel(self.session)


class TestTakeOver(AgentSessionContract):
    """``TakeOver`` guards the takeover, the give-back and the terminal: a
    write of the caller's own session. The stored session's profile has no
    TUI and no agent runs: a caller past the check gets the service's own
    refusal, not IAM's."""

    ACTION = "agent_session:TakeOver"

    def prepare(self, owner):
        self.session = self.stored(owner, self.who)

    def resource(self, owner):
        return f"abi:agent_session:session/{self.who}/{self.session}"

    def call(self, service):
        with pytest.raises(TakeoverUnsupportedError):
            service.take_over(self.session)
        with pytest.raises(NotTakenOverError):
            service.give_back(self.session)
        with pytest.raises(NotTakenOverError):
            service.attach_terminal(self.session, cols=80, rows=24)


class TestAddFile(AgentSessionContract):
    """A write of the caller's own session; over NATS, refused at the
    upload's open."""

    ACTION = "agent_session:AddFile"

    def prepare(self, owner):
        self.session = self.stored(owner, self.who)

    def resource(self, owner):
        return f"abi:agent_session:session/{self.who}/{self.session}"

    def call(self, service):
        return service.add_file(
            self.session, name="a.txt", content_type="text/plain", data=b"a"
        )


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
            [
                *anywhere(f"agent_session:session/{principal_id}/*"),
                *anywhere("agent_session:profile/*"),
            ],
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
            lambda: service.stop(session.id),
            lambda: service.resume(session.id),
            lambda: service.close(session.id),
            lambda: service.take_over(session.id),
            lambda: service.give_back(session.id),
            lambda: service.attach_terminal(session.id, cols=80, rows=24),
        ):
            with pytest.raises(SessionNotFoundError):
                call()
        assert service.list().items == []
    with h.as_(actor="api", on_behalf_of=alice):
        assert [s.id for s in service.list().items] == [session.id]
        assert service.cancel(session.id) is True
        wait_state(service, session.id, "idle")
        assert service.close(session.id).state == SessionState.CLOSED


def test_a_platform_admin_lists_reads_and_ends_every_session_only(world):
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
            lambda: service.resume(session.id),
            lambda: service.answer(session.id, "r", Answer(option_id="allow")),
            lambda: service.take_over(session.id),
            lambda: service.give_back(session.id),
            lambda: service.attach_terminal(session.id, cols=80, rows=24),
        ):
            with pytest.raises(PermissionDeniedError):
                call()
        assert service.store.get_session(session.id).state == SessionState.IDLE
        # To end it is theirs: a turn, its agent, the session.
        assert service.cancel(session.id) is False  # no turn now
        assert service.stop(session.id).state == SessionState.STOPPED
        assert service.close(session.id).state == SessionState.CLOSED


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


# -- over NATS ------------------------------------------------------------------------


@pytest.fixture
def remote_world(tmp_path):
    """The service on its NATS primary, with IAM and a registered workspace."""
    with nats_server() as url:
        iam = contract_iam()
        h = IAMHarness(iam)
        iam._register_catalog(NEXUS)
        ws = h.register("ws-1")
        service = wire(build(tmp_path), iam)
        service.start_runner("engine-1")
        served = Served(service, url)
        try:
            yield served, h, ws
        finally:
            served.stop()
            service.stop_runner()


def _in(h: IAMHarness, ws: str, **who):
    return use_call_context(replace(h.context(**who), container=ws))


def test_over_nats_another_user_gets_not_found_and_the_owner_acts(remote_world):
    served, h, ws = remote_world
    client = served.client("api")
    alice, bob = h.user("alice"), h.user("bob")
    _own_sessions(h, alice.id)
    _own_sessions(h, bob.id)
    with _in(h, ws, actor="api", on_behalf_of=alice):
        session = client.start(
            workspace_id="ws-1", profile_id="fake", prompt="permission"
        )
    # The delegated user, never the actor or a request field.
    assert session.owner == alice.id and session.container == ws
    wait_state(served.service, session.id, "waiting")
    with _in(h, ws, actor="api", on_behalf_of=bob):
        for call in (
            lambda: client.get(session.id),
            lambda: client.events(session.id),
            lambda: client.stream(session.id),
            lambda: client.prompt(session.id, "text"),
            lambda: client.answer(session.id, "r", Answer(option_id="allow")),
            lambda: client.cancel(session.id),
            lambda: client.stop(session.id),
            lambda: client.resume(session.id),
            lambda: client.close(session.id),
            lambda: client.take_over(session.id),
            lambda: client.give_back(session.id),
            lambda: client.attach_terminal(session.id, cols=80, rows=24),
        ):
            with pytest.raises(SessionNotFoundError):
                call()
        assert client.list().items == []
    with _in(h, ws, actor="api", on_behalf_of=alice):
        assert [s.id for s in client.list().items] == [session.id]
        with client.stream(session.id) as stream:
            first = stream.read(timeout=10)
            assert first is not None and first.seq == 1
        assert client.cancel(session.id) is True
        wait_state(served.service, session.id, "idle")
        assert client.close(session.id).state == SessionState.CLOSED


def test_over_nats_a_delegated_token_acts_for_its_user_only(remote_world):
    """``api`` carries the user it serves in a delegation: it reaches that
    user's sessions only. A module's own token carries no user: naming one in
    its call context gives it nothing of that user's."""
    served, h, ws = remote_world
    alice, bob = h.user("alice"), h.user("bob")
    _own_sessions(h, alice.id)
    _own_sessions(h, bob.id)
    api = served.client("api")
    with _in(h, ws, actor="api", on_behalf_of=alice):
        mine = api.start(workspace_id="ws-1", profile_id="fake")
    with _in(h, ws, actor="api", on_behalf_of=bob):
        theirs = api.start(workspace_id="ws-1", profile_id="fake")
    with _in(h, ws, actor="api", on_behalf_of=alice):
        assert api.get(mine.id).owner == alice.id
        with pytest.raises(SessionNotFoundError):
            api.get(theirs.id)
        assert [s.id for s in api.list().items] == [mine.id]
    h.service_account("some-module")
    module = served.client("some-module")
    with _in(h, ws, actor="some-module", on_behalf_of=alice):
        with pytest.raises(SessionNotFoundError):
            module.get(mine.id)
        assert module.list().items == []


# -- terminal takeover: only the owner holds a terminal ------------------------------


def _with_a_tui(service, h, owner):
    """A session of ``owner`` with a TUI, its first turn ended."""
    with h.as_(actor="api", on_behalf_of=owner):
        session = service.start(
            workspace_id="ws-1", profile_id="fake-tui", prompt="hello"
        )
    wait_state(service, session.id, "idle")
    return session


def _terminal_world(tmp_path, iam):
    service = wire(build(tmp_path, profiles=(FAKE, FAKE_TUI)), iam)
    service.start_runner("engine-1")
    return service


def test_only_the_owner_takes_over_and_holds_a_terminal(tmp_path):
    iam = contract_iam()
    h = IAMHarness(iam)
    service = _terminal_world(tmp_path, iam)
    try:
        alice, bob, admin = h.user("alice"), h.user("bob"), h.user("root")
        _own_sessions(h, alice.id)
        _own_sessions(h, bob.id)
        h.attach(PLATFORM_ADMIN, admin.id)
        session = _with_a_tui(service, h, alice)
        with h.as_(actor="api", on_behalf_of=alice):
            assert service.take_over(session.id).state == SessionState.TAKEN_OVER
        with h.as_(actor="api", on_behalf_of=bob):
            for call in (
                lambda: service.attach_terminal(session.id, cols=80, rows=24),
                lambda: service.give_back(session.id),
            ):
                with pytest.raises(SessionNotFoundError):
                    call()
        with h.as_(actor="api", on_behalf_of=admin):
            # It lists and reads the session, lease included; no terminal.
            listed = service.list_all().items
            assert [s.lease.holder for s in listed if s.lease] == [alice.id]
            for call in (
                lambda: service.attach_terminal(session.id, cols=80, rows=24),
                lambda: service.give_back(session.id),
            ):
                with pytest.raises(PermissionDeniedError):
                    call()
        with h.as_(actor="api", on_behalf_of=alice):
            with service.attach_terminal(session.id, cols=80, rows=24) as tab:
                assert tab.receive(timeout=10) is not None
            assert service.give_back(session.id).state == SessionState.IDLE
    finally:
        service.stop_runner()


def test_over_nats_only_the_owner_takes_over_and_holds_a_terminal(tmp_path):
    with nats_server() as url:
        iam = contract_iam()
        h = IAMHarness(iam)
        iam._register_catalog(NEXUS)
        ws = h.register("ws-1")
        service = _terminal_world(tmp_path, iam)
        served = Served(service, url)
        try:
            client = served.client("api")
            alice, bob, admin = h.user("alice"), h.user("bob"), h.user("root")
            _own_sessions(h, alice.id)
            _own_sessions(h, bob.id)
            h.attach(PLATFORM_ADMIN, admin.id)
            with _in(h, ws, actor="api", on_behalf_of=alice):
                session = client.start(
                    workspace_id="ws-1", profile_id="fake-tui", prompt="hello"
                )
            wait_state(service, session.id, "idle")
            with (
                _in(h, ws, actor="api", on_behalf_of=bob),
                pytest.raises(SessionNotFoundError),
            ):
                client.take_over(session.id)
            with (
                _in(h, ws, actor="api", on_behalf_of=admin),
                pytest.raises(PermissionDeniedError),
            ):
                client.take_over(session.id)
            with _in(h, ws, actor="api", on_behalf_of=alice):
                taken = client.take_over(session.id)
                assert taken.lease is not None and taken.lease.holder == alice.id
            for who, refused in (
                (bob, SessionNotFoundError),
                (admin, PermissionDeniedError),
            ):
                with _in(h, ws, actor="api", on_behalf_of=who):
                    for call in (
                        lambda: client.attach_terminal(session.id, cols=80, rows=24),
                        lambda: client.give_back(session.id),
                    ):
                        with pytest.raises(refused):
                            call()
            with (
                _in(h, ws, actor="api", on_behalf_of=alice),
                client.attach_terminal(session.id, cols=80, rows=24) as tab,
            ):
                assert tab.receive(timeout=10) is not None
                tab.give_back()
                while not tab.ended:
                    tab.receive(timeout=10)
            wait_state(service, session.id, "idle")
        finally:
            served.stop()
            service.stop_runner()


class _PerCaller(OfferCheckStaticAdapter):
    """The workspace offers the feature; only the callers in ``users`` may use it."""

    def __init__(self) -> None:
        super().__init__()
        self.users: set[str] = set()

    def caller_may_use(self, container: str | None) -> bool:
        from naas_abi_core.engine.call_context import current_call_context

        caller = current_call_context().on_behalf_of
        return caller is not None and caller.id in self.users


def test_a_caller_kept_from_the_feature_holds_no_terminal_and_gives_back(tmp_path):
    """Each line in the TUI is a model turn: ``attach_terminal`` checks the
    caller's use of the feature, as a prompt does. ``give_back`` stays: it
    gives the agent back."""
    iam = contract_iam()
    h = IAMHarness(iam)
    service = _terminal_world(tmp_path, iam)
    offers = _PerCaller()
    service.register_offer_check(offers)
    try:
        alice = h.user("alice")
        _own_sessions(h, alice.id)
        offers.users.add(alice.id)
        session = _with_a_tui(service, h, alice)
        with h.as_(actor="api", on_behalf_of=alice):
            service.take_over(session.id)
        offers.users.clear()
        with h.as_(actor="api", on_behalf_of=alice):
            with pytest.raises(
                PermissionDeniedError, match="may not use agent sessions"
            ):
                service.attach_terminal(session.id, cols=80, rows=24)
            assert service.give_back(session.id).state == SessionState.IDLE
    finally:
        service.stop_runner()


def test_over_nats_a_caller_kept_from_the_feature_holds_no_terminal(tmp_path):
    with nats_server() as url:
        iam = contract_iam()
        h = IAMHarness(iam)
        iam._register_catalog(NEXUS)
        ws = h.register("ws-1")
        service = _terminal_world(tmp_path, iam)
        offers = _PerCaller()
        service.register_offer_check(offers)
        served = Served(service, url)
        try:
            client = served.client("api")
            alice = h.user("alice")
            _own_sessions(h, alice.id)
            offers.users.add(alice.id)
            with _in(h, ws, actor="api", on_behalf_of=alice):
                session = client.start(
                    workspace_id="ws-1", profile_id="fake-tui", prompt="hello"
                )
            wait_state(service, session.id, "idle")
            with _in(h, ws, actor="api", on_behalf_of=alice):
                client.take_over(session.id)
            offers.users.clear()
            with _in(h, ws, actor="api", on_behalf_of=alice):
                with pytest.raises(
                    PermissionDeniedError, match="may not use agent sessions"
                ):
                    client.attach_terminal(session.id, cols=80, rows=24)
                assert service.runner._lives[session.id].tui.tab_count == 0
                assert client.give_back(session.id).state == SessionState.IDLE
        finally:
            served.stop()
            service.stop_runner()


# -- sandbox policies -------------------------------------------------------------------


class SandboxPolicyContract(AgentSessionContract):
    """The policy of the call's container: the workspace ``ws-1``, which IAM
    knows. A refused call names no session: IAM's not-found."""

    NOT_FOUND = (ResourceNotFoundError,)

    def prepare(self, owner):
        owner.services.iam._register_catalog(NEXUS)
        IAMHarness(owner.services.iam).register("ws-1")

    def resource(self, owner):
        return f"{workspace_container('ws-1')}/agent_session:sandbox_policy/-"

    def call(self, service):
        context = replace(current_call_context(), container=workspace_container("ws-1"))
        with use_call_context(context):
            return self.operation(service)

    def operation(self, service):
        raise NotImplementedError


class TestGetSandboxPolicy(SandboxPolicyContract):
    ACTION = "agent_session:GetSandboxPolicy"

    def operation(self, service):
        document = service.get_sandbox_policy()
        assert document.container == workspace_container("ws-1")
        return document


class TestEffectiveSandboxPolicy(SandboxPolicyContract):
    ACTION = "agent_session:GetSandboxPolicy"

    def operation(self, service):
        return service.effective_sandbox_policy()


class TestUpdateSandboxPolicy(SandboxPolicyContract):
    ACTION = "agent_session:UpdateSandboxPolicy"

    def operation(self, service):
        saved = service.update_sandbox_policy(
            SandboxPolicyDocument(
                container="",
                allowed=(AllowedHost("pypi.org", binaries=("/usr/bin/python3",)),),
                blocked=(HostPattern("*.bad.example", 443),),
            ),
            if_version=0,
        )
        assert saved.document.version == 1
        assert saved.document.allowed[0].binaries == ("/usr/bin/python3",)
        assert saved.document.blocked == (HostPattern("*.bad.example", 443),)
        return saved


class AccessRequestContract(SandboxPolicyContract):
    """An access request of a session of ``engine`` in ``ws-1``: its sandbox
    denied a host. ``ApproveAccess`` on the sandbox policy of ``ws-1``."""

    def prepare(self, owner):
        super().prepare(owner)
        placement = Placement("org-1", "ws-1")
        owner.policy_ops.writer.add("w1.a", placement, owner="engine")
        session = owner.store.create_session(
            Session(
                id="s-engine",
                owner="engine",
                workspace_id="ws-1",
                profile_id="fake",
                state=SessionState.IDLE,
                created_at=T0,
                updated_at=T0,
                last_activity_at=T0,
                container=workspace_container("ws-1"),
                environment_id="w1.a",
            )
        )
        chunk = owner.policy_ops.writer.propose("w1.a", "api.example.com")
        owner.access_watchers.drain("w1.a", session.id)
        self.session = session.id
        (self.request,) = owner.access_ops.store.list(placement=placement).items
        assert self.request.chunk_id == chunk.id


class TestAnswerAccess(AccessRequestContract):
    ACTION = "agent_session:ApproveAccess"

    def operation(self, service):
        answered = service.answer_access(self.session, self.request.id, approve=True)
        assert (answered.state, answered.scope) == ("approved", "sandbox")
        return answered


class TestListAccessRequests(AccessRequestContract):
    ACTION = "agent_session:ApproveAccess"

    def operation(self, service):
        page = service.list_access_requests(state="pending")
        assert [r.id for r in page.items] == [self.request.id]
        return page


def test_a_sandbox_policy_call_names_its_own_container_over_nats(tmp_path):
    """Over NATS the container is the call's (the request's context): a
    ``container`` that names another one is refused."""
    iam = contract_iam()
    h = IAMHarness(iam)
    iam._register_catalog(NEXUS)
    ws_1, ws_2 = h.register("ws-1"), h.register("ws-2")
    service = wire(build(tmp_path), iam)
    admin = h.user("ada")
    from naas_abi_core.services.iam.roles import ADMIN

    h.attach(ADMIN, admin.id, scope=ws_1)
    with nats_server() as url:
        served = Served(service, url)
        try:
            client = served.client("api")
            inside_1 = CallContext(
                principal=service_account("api"),
                on_behalf_of=h.context(admin).principal,
                container=ws_1,
            )
            with use_call_context(inside_1):
                with pytest.raises(InvalidContentError, match="container"):
                    client.get_sandbox_policy(container=ws_2)
                saved = client.update_sandbox_policy(
                    SandboxPolicyDocument(
                        container="", allowed=(AllowedHost("a.example.com"),)
                    )
                )
                assert saved.document.container == ws_1
                assert (saved.updated, saved.failed, saved.pending) == (0, 0, 0)
                # A write still going on when the answer goes is pending.
                release = threading.Event()
                writer = service.policy_ops.writer
                write = writer.write
                writer.write = lambda *a: (release.wait(10), write(*a))[1]
                writer.add("w1.a", Placement("org-1", "ws-1"))
                service.policy_ops.apply_seconds = 0.2
                try:
                    saved = client.update_sandbox_policy(
                        SandboxPolicyDocument(
                            container="",
                            allowed=(AllowedHost("a.example.com"),),
                            blocked=(HostPattern("b.example.com"),),
                        )
                    )
                finally:
                    release.set()
                assert (saved.updated, saved.failed, saved.pending) == (0, 0, 1)
                with pytest.raises(SandboxPolicyConflictError):
                    client.update_sandbox_policy(
                        SandboxPolicyDocument(container=""), if_version=0
                    )
                effective = client.effective_sandbox_policy()
                assert [r.host for r in effective.policy.rules] == ["a.example.com"]
                assert effective.policy.hash
            with (
                use_call_context(replace(inside_1, container=ws_2)),
                pytest.raises((PermissionDeniedError, ResourceNotFoundError)),
            ):
                client.get_sandbox_policy()
        finally:
            served.stop()


def test_an_open_stream_ends_when_its_reader_loses_the_right_and_not_on_a_failed_read(
    world, monkeypatch
):
    """A stream opened with the right is read for hours: the right is asked again."""
    from naas_abi_core.services.agent_session import AgentSessionService as module

    monkeypatch.setattr(module.EventStream, "CHECK_SECONDS", 0.05)
    service, h = world
    alice, root = h.user("alice"), h.user("root")
    _own_sessions(h, alice.id)
    h.attach(PLATFORM_ADMIN, root.id)
    with h.as_(actor="api", on_behalf_of=alice):
        session = service.start(workspace_id="ws-1", profile_id=FAKE.id)
    wait_state(service, session.id, "idle")
    with h.as_(actor="api", on_behalf_of=root):
        stream = service.stream(session.id)
    # The reader's loop runs outside the call that opened it, as a response does.
    while stream.read(timeout=0.3) is not None:
        pass
    assert not stream.ended

    check = service._check
    monkeypatch.setattr(
        service, "_check", lambda *a: (_ for _ in ()).throw(TimeoutError())
    )
    assert stream.read(timeout=0.3) is None and not stream.ended
    monkeypatch.setattr(service, "_check", check)

    h.admin("detach_policy", PLATFORM_ADMIN, root.id)
    assert stream.read(timeout=1) is None
    assert stream.ended
    with h.as_(actor="api", on_behalf_of=alice):
        service.prompt(session.id, "text for alice alone")
    assert stream.read(timeout=0.3) is None
