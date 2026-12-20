"""A work agent's account (a coordinator, a thread's agent, a Master) acts on agent sessions on behalf of its person:
what it starts is the person's session, with the account recorded as its starter and in the audit events; it answers
and prompts its person's run sessions in its scope, and nobody else's; alone, it owns nothing."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

import pytest

from naas_abi_core.engine.call_context import (
    CallContext,
    Principal,
    as_service_account,
    current_call_context,
    use_call_context,
)
from naas_abi_core.services.agent_session.adapters.secondary.StaticAdapters import (
    OfferCheckStaticAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    Answer,
    EventKind,
    McpKeyRefusedError,
    SessionNotFoundError,
    SessionState,
)
from naas_abi_core.services.agent_session.ontologies.modules.AgentSessionEventOntology import (
    AgentSessionAnswered,
    AgentSessionPrompted,
    AgentSessionStarted,
)
from naas_abi_core.services.agent_session.tests.machine_support import RecordedEvents
from naas_abi_core.services.agent_session.tests.own_logins import (
    login_catalog,
    login_services,
    own_login,
)
from naas_abi_core.services.agent_session.tests.support import (
    FAKE,
    build,
    wait_request,
    wait_state,
    wait_turn_end,
)
from naas_abi_core.services.iam import agent_accounts, roles
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.iam.tests.authorization_contract import (
    contract_iam,
    wire,
)
from naas_abi_core.services.iam.tests.iam_harness import NEXUS, IAMHarness
from naas_abi_core.services.work.host.agent_accounts import AgentAccounts, NotActing

ORG = "org-1"


@dataclass(frozen=True)
class Consent:
    by: str
    at: datetime = datetime(2026, 12, 14, tzinfo=UTC)


class _Offers(OfferCheckStaticAdapter):
    """Every workspace offers the feature; the people in ``users`` may use it. Records whom it was asked about."""

    def __init__(self) -> None:
        super().__init__()
        self.users: set[str] = set()
        self.seen: list[CallContext] = []

    def caller_may_use(self, container: str | None) -> bool:
        context = current_call_context()
        self.seen.append(context)
        return context.user is not None and context.user.id in self.users


class World:
    def __init__(self, tmp_path) -> None:
        self.iam = contract_iam()
        self.iam._register_catalog(NEXUS)
        self.h = IAMHarness(self.iam)
        self.events = RecordedEvents()
        # A coordinator runs on its person's own login: the fake program takes one, and Alice has one.
        self.service = wire(
            build(
                tmp_path,
                profiles=login_catalog(FAKE),
                **login_services(lambda: datetime.now(UTC)),
            ),
            self.iam,
            events=self.events,
        )
        self.offers = _Offers()
        self.service.register_offer_check(self.offers)
        self.workspace = self.h.register("ws-1", ORG)
        with as_service_account("engine"):
            self.project = self.iam.register_container(
                "work", "project", "3", parent=self.workspace
            ).name
            self.other_project = self.iam.register_container(
                "work", "project", "4", parent=self.workspace
            ).name
        self.alice, self.bob = self.h.user("alice"), self.h.user("bob")
        for person in (self.alice, self.bob):
            self.h.attach(roles.MEMBER, person.id, self.workspace)
            self.offers.users.add(person.id)
        self.accounts = AgentAccounts(self.iam)
        self.name = agent_accounts.coordinator_account_name(
            ORG, self.alice.id, "project:3"
        )
        with self.h.as_(actor="api", on_behalf_of=self.alice):
            self.account = self.accounts.switch_on(self.name, [self.project])
        self.consent = Consent(by=self.alice.id)
        self.login = own_login(self.service, self.alice)

    def as_person(self, person, container: str | None = None):
        context = self.h.context(actor="api", on_behalf_of=person)
        return use_call_context(replace(context, container=container or self.project))

    def coordinator(self, container: str | None = None):
        """The coordinator's delegation, in ``container`` (its project by default)."""
        return _Inside(
            self.accounts.acting(self.name, self.consent), container or self.project
        )

    def run_session(self, person, prompt: str | None = None):
        """A run session of ``person`` in the project, started by them (as a run's is)."""
        with self.as_person(person):
            session = self.service.start(
                workspace_id="ws-1", profile_id="fake", prompt=prompt
            )
        return session


class _Inside:
    """``acting`` made in a container, as the work host makes each call in its place."""

    def __init__(self, acting, container: str) -> None:
        self._acting, self._container = acting, container
        self._inner: Any = None

    def __enter__(self) -> CallContext:
        context = self._acting.__enter__()
        self._inner = use_call_context(replace(context, container=self._container))
        return self._inner.__enter__()

    def __exit__(self, *exc) -> None:
        assert self._inner is not None
        self._inner.__exit__(*exc)
        self._acting.__exit__(*exc)


@pytest.fixture
def world(tmp_path):
    world = World(tmp_path)
    world.service.start_runner("engine-1")
    yield world
    world.service.stop_runner()


def test_a_start_by_its_coordinator_is_the_person_s_session(world):
    with world.coordinator():
        session = world.service.start(workspace_id="ws-1", profile_id="fake")
    assert session.owner == world.alice.id  # never the account
    assert session.started_by == world.account.id
    assert world.service.store.get_session(session.id).started_by == world.account.id
    [started] = world.events.of(AgentSessionStarted)
    assert (started.user, started.actor) == (world.alice.id, world.account.id)
    # The feature's use was checked for the person, not for the account.
    assert world.offers.seen[-1].principal.id == world.alice.id
    assert world.offers.seen[-1].on_behalf_of is None
    wait_state(world.service, session.id, "idle")
    # On her own login, never the organisation's key.
    assert world.service.store.get_session(session.id).credential == world.login.id
    # The person reads and acts on it as on any of their sessions.
    with world.as_person(world.alice):
        assert world.service.get(session.id).owner == world.alice.id
        assert world.service.close(session.id).state == SessionState.CLOSED


def test_a_start_for_another_person_is_refused(world):
    with world.coordinator() as context:
        bob = Principal(id=world.bob.id, kind="user")
        for_bob = replace(context, on_behalf_of=bob, delegated_token=None)
        with (
            use_call_context(for_bob),
            pytest.raises((PermissionDeniedError, SessionNotFoundError)),
        ):
            world.service.start(workspace_id="ws-1", profile_id="fake")
    with as_service_account("engine"):
        assert world.service.list_all().items == []


def test_a_person_kept_from_the_feature_keeps_their_coordinator_from_it(world):
    world.offers.users.discard(world.alice.id)
    with (
        world.coordinator(),
        pytest.raises(PermissionDeniedError, match="may not use agent sessions"),
    ):
        world.service.start(workspace_id="ws-1", profile_id="fake")


def test_after_a_switch_off_it_starts_nothing(world):
    with world.coordinator() as before:
        pass
    with world.h.as_(actor="api", on_behalf_of=world.alice):
        world.accounts.switch_off(world.name)
    with pytest.raises(NotActing, match="switched it off"), world.coordinator():
        pass
    # A delegation made before the switch-off is denied at its next check.
    with (
        use_call_context(before),
        pytest.raises((PermissionDeniedError, SessionNotFoundError)),
    ):
        world.service.start(workspace_id="ws-1", profile_id="fake")


def test_it_answers_and_prompts_a_run_session_of_its_person(world):
    session = world.run_session(world.alice, prompt="permission")
    request = wait_request(world.service, session.id, EventKind.PERMISSION)
    with world.coordinator():
        world.service.answer(
            session.id, request.data["request_id"], Answer(option_id="allow")
        )
    wait_turn_end(world.service, session.id, request.turn_id)
    wait_state(world.service, session.id, "idle")
    with world.coordinator():
        assert world.service.get(session.id).owner == world.alice.id
        turn = world.service.prompt(session.id, "carry on")
    wait_turn_end(world.service, session.id, turn)
    [answered] = world.events.of(AgentSessionAnswered)
    assert (answered.user, answered.actor) == (world.alice.id, world.account.id)
    prompted = world.events.of(AgentSessionPrompted)[-1]
    assert (prompted.user, prompted.actor) == (world.alice.id, world.account.id)
    # The person's own acts have no actor.
    assert world.events.of(AgentSessionStarted)[0].actor is None


def test_a_run_session_of_another_person_is_refused(world):
    session = world.run_session(world.bob)
    wait_state(world.service, session.id, "idle")
    with world.coordinator():
        for call in (
            lambda: world.service.get(session.id),
            lambda: world.service.prompt(session.id, "text"),
            lambda: world.service.answer(session.id, "r", Answer(option_id="allow")),
            lambda: world.service.cancel(session.id),
            lambda: world.service.resume(session.id),
            lambda: world.service.close(session.id),
        ):
            with pytest.raises((SessionNotFoundError, PermissionDeniedError)):
                call()


def test_a_run_session_of_its_person_outside_its_scope_is_refused(world):
    with world.as_person(world.alice, world.other_project):
        session = world.service.start(workspace_id="ws-1", profile_id="fake")
    wait_state(world.service, session.id, "idle")
    with (
        world.coordinator(),
        pytest.raises((SessionNotFoundError, PermissionDeniedError)),
    ):
        world.service.prompt(session.id, "text")


def test_alone_it_owns_no_session(world):
    alone = CallContext(
        principal=Principal(
            id=world.account.id, kind="service_account", name=world.name
        ),
        container=world.project,
    )
    with (
        use_call_context(alone),
        pytest.raises(PermissionDeniedError, match="never owns a session"),
    ):
        world.service.start(workspace_id="ws-1", profile_id="fake")
    # Named by its id only (as a token names it): IAM gives its name.
    by_id = replace(
        alone, principal=Principal(id=world.account.id, kind="service_account")
    )
    with (
        use_call_context(by_id),
        pytest.raises(PermissionDeniedError, match="never owns a session"),
    ):
        world.service.start(workspace_id="ws-1", profile_id="fake")
    # Each owning call names its own action, and the MCP route refuses with its own error.
    with (
        use_call_context(alone),
        pytest.raises(PermissionDeniedError) as refused,
    ):
        world.service.list()
    assert refused.value.action == "agent_session:ListSessions"
    with use_call_context(alone), pytest.raises(McpKeyRefusedError):
        world.service.mcp_session(f"abi:agent_session:session/{world.alice.id}/s1")


def test_the_activity_log_names_the_account_that_acted(world):
    from types import SimpleNamespace

    entries = []
    log = SimpleNamespace(record=entries.append)
    wired = world.service._services
    world.service._services = SimpleNamespace(
        activity_log=log, activity_log_available=lambda: True
    )
    try:
        with world.coordinator() as context:
            world.service._record_activity("agent_session.test", {"a": 1})
    finally:
        world.service._services = wired
    (entry,) = entries
    assert entry.actor_id == world.alice.id
    assert entry.attributes == {"a": 1, "acting_account": context.principal.id}
