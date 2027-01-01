"""The stop of all agents, the check of the live ones, and an administrator who ends
the session of another person (``AGENTS.md``, "The stop of all agents" and "The
check of the live agents").

* a platform administrator stops every live agent, and none starts until a person
  allows them again, also after a restart of the engine;
* a workspace administrator ends a session of another person in their workspace,
  and reads nothing of it;
* an agent whose person is suspended, or whose workspace offers it no more, ends at
  the next check;
* a read that failed stops nothing and starts nothing."""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest

from naas_abi_core.engine.call_context import (
    CallContext,
    as_service_account,
    service_account,
    use_call_context,
)
from naas_abi_core.services.agent_session import AgentSessionRunner as runner_module
from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreInMemoryAdapter import (
    SessionStoreInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.StaticAdapters import (
    FakeClock,
    OfferCheckStaticAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    AgentsStop,
    AgentsStopNotReadError,
    AgentsStoppedError,
    Answer,
    EventKind,
    FeatureNotOfferedError,
    OfferNotReadError,
    ServiceNotRunningError,
    SessionNotFoundError,
    SessionState,
    StartedFor,
    StoreConflict,
    UsageWait,
)
from naas_abi_core.services.agent_session.AgentSessionRunner import RunnerSettings
from naas_abi_core.services.agent_session.LoginPorts import UsageWindow
from naas_abi_core.services.agent_session.ontologies.modules.AgentSessionEventOntology import (
    AgentSessionCancelled,
    AgentSessionClosed,
    AgentSessionOfferRefused,
    AllAgentsAllowedAgain,
    AllAgentsStopped,
)
from naas_abi_core.services.agent_session.tests.agent_session_access_requests_test import (
    World,
)
from naas_abi_core.services.agent_session.tests.agent_session_races_test import (
    SlowTransport,
)
from naas_abi_core.services.agent_session.tests.own_logins import (
    add_login,
    login_catalog,
    login_services,
)
from naas_abi_core.services.agent_session.tests.support import (
    FAKE,
    FAKE_TUI,
    Sandboxes,
    assert_numbered,
    of_kind,
    wait_for,
    wait_state,
)
from naas_abi_core.services.iam.IAMPorts import (
    PermissionDeniedError,
    ResourceNotFoundError,
)
from naas_abi_core.services.iam.roles import ADMIN, MEMBER, OWNER, PLATFORM_ADMIN
from naas_abi_core.services.iam.tests.iam_harness import statement

REASON = "A leaked key"


class SwitchStore(SessionStoreInMemoryAdapter):
    """The read of the stop of all agents fails while ``unread``, or that many
    times."""

    def __init__(self) -> None:
        super().__init__()
        self.unread: bool | int = False

    def get_agents_stop(self) -> AgentsStop:
        if self.unread:
            if self.unread is not True:
                self.unread -= 1
            raise RuntimeError("the store is down")
        return super().get_agents_stop()


class Platform(World):
    def __init__(self, tmp_path: Any, **options: Any) -> None:
        self.offers = OfferCheckStaticAdapter()
        self.store = options.pop("store", None) or SwitchStore()
        options.setdefault("settings", RunnerSettings(idle_check_seconds=0))
        options.setdefault("profiles", (FAKE, FAKE_TUI))
        options.setdefault("clock", FakeClock())
        super().__init__(
            tmp_path,
            offers=self.offers,
            store=self.store,
            **options,
        )
        self.root = self.h.user("root")
        self.h.attach(PLATFORM_ADMIN, self.root.id)

    def begun(self, prompt: str | None = None, **options: Any) -> str:
        """A session of ``owen``: in a turn (``wait``), or idle."""
        given = {"workspace_id": "ws-1", "profile_id": "fake", **options}
        container = given.pop("container", None)
        with self.call(self.owner, container):
            session = self.service.start(prompt=prompt, **given)
        state = {"wait": "running", "permission": "waiting"}.get(prompt or "", "idle")
        self.until(session.id, state)
        return session.id

    def until(self, session_id: str, state: str) -> None:
        wait_for(
            lambda: self.service.store.get_session(session_id).state == state,
            what=f"{session_id} to be {state}",
        )

    def state(self, session_id: str) -> str:
        return self.service.store.get_session(session_id).state.value

    def errors(self, session_id: str) -> list[str]:
        with as_service_account("engine"):
            return [
                e.data["code"]
                for e in of_kind(self.service, session_id, EventKind.ERROR)
            ]

    def recorded(self, kind: type) -> list[Any]:
        return self.audit.of(kind)


@pytest.fixture
def make(tmp_path):
    made: list[Platform] = []

    def platform(**options: Any) -> Platform:
        made.append(Platform(tmp_path, **options))
        return made[-1]

    yield platform
    for each in made:
        each.close()


@pytest.fixture
def world(make) -> Platform:
    return make()


# -- the stop of all agents ---------------------------------------------------------


def test_a_platform_admin_ends_every_live_agent_and_none_starts(world):
    turn, asks, idle = world.begun("wait"), world.begun("permission"), world.begun()
    taken = world.begun(profile_id="fake-tui")
    with world.call(world.owner):
        world.service.take_over(taken)

    with world.call(world.root):
        stop = world.service.stop_all_agents(f"  {REASON} ")
        assert world.service.agents_stop() == stop

    assert (stop.stopped, stop.by, stop.reason) == (True, world.root.id, REASON)
    assert stop.ended == 4 and stop.at is not None
    assert world.service.runner.live_count() == 0
    for session_id in (turn, asks, idle, taken):
        # Ended before the call returned, each with the reason.
        assert world.state(session_id) == "stopped"
        assert "agents_stopped" in world.errors(session_id)
        assert world.service.store.get_session(session_id).open_requests == ()
        with as_service_account("engine"):
            assert_numbered(world.service, session_id)
    with world.call(world.owner):
        [end] = of_kind(world.service, turn, EventKind.TURN_END)
        assert end.data["stop_reason"] == "interrupted"
        for start in (
            lambda: world.service.start(workspace_id="ws-1", profile_id="fake"),
            lambda: world.service.prompt(idle, "text"),
            lambda: world.service.resume(idle),
            lambda: world.service.take_over(taken),
        ):
            with pytest.raises(AgentsStoppedError, match="platform administrator"):
                start()
    assert world.service.runner.live_count() == 0
    [event] = world.recorded(AllAgentsStopped)
    assert (event.user, event.reason, event.count) == (world.root.id, REASON, 4)


def test_only_a_person_starts_the_agents_again_and_no_session_by_itself(world):
    session_id = world.begun("wait")
    with world.call(world.root):
        world.service.stop_all_agents(REASON)
        lifted = world.service.allow_agents_again("The key is rotated")
        assert world.service.allow_agents_again() == lifted  # nothing to end
    assert not lifted.stopped and lifted.reason == "The key is rotated"
    world.service.runner.check_standing()
    world.service.runner.check_idle()
    world.service.runner.continue_waits()
    assert world.state(session_id) == "stopped"
    assert world.service.runner.live_count() == 0

    with world.call(world.owner):
        turn = world.service.prompt(session_id, "text")
    assert turn
    world.until(session_id, "idle")
    [event] = world.recorded(AllAgentsAllowedAgain)
    assert (event.user, event.reason) == (world.root.id, "The key is rotated")


def test_the_stop_holds_after_a_restart_of_the_engine(world):
    session_id = world.begun("wait")
    with world.call(world.root):
        world.service.stop_all_agents(REASON)
    world.service.stop_runner()
    world.service.start_runner("engine-2")

    world.service.runner.check_standing()
    assert world.state(session_id) == "stopped"
    with world.call(world.owner), pytest.raises(AgentsStoppedError):
        world.service.prompt(session_id, "text")
    with world.call(world.root):
        assert world.service.agents_stop().stopped
    assert world.service.runner.live_count() == 0


def test_an_agent_that_opens_during_the_stop_is_ended(make, tmp_path):
    slow = Opening(tmp_path / "slow", open_delay=0.5)
    world = make(transport=slow)
    with world.call(world.owner):
        session = world.service.start(
            workspace_id="ws-1", profile_id="fake", prompt="text"
        )
    # It asked whether agents may start, and its agent opens now.
    assert slow.opening.wait(10)
    with world.call(world.root):
        assert world.service.stop_all_agents(REASON).ended == 1
    assert world.service.runner.live_count() == 0
    assert world.state(session.id) == "failed"  # it never had an agent session
    wait_for(
        lambda: all(c.exit_status is not None for c in slow.connections),
        what="its process to end",
    )


class Opening(SlowTransport):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.opening = threading.Event()

    async def open(self, spec: Any, *, terminal: Any = None) -> Any:
        self.opening.set()
        return await super().open(spec, terminal=terminal)


def test_a_start_that_read_the_switch_just_before_the_stop_starts_no_agent(
    world, monkeypatch
):
    """The order that a repeat does not show: the start is accepted, the stop ends
    what is live, and only then does the start take its place."""
    runner = world.service.runner
    taken, go = threading.Event(), threading.Event()
    reserve = runner.start_session

    def late(*args: Any, **kwargs: Any) -> Any:
        taken.set()
        assert go.wait(10)
        return reserve(*args, **kwargs)

    monkeypatch.setattr(runner, "start_session", late)
    started: list[str] = []

    def start() -> None:
        with world.call(world.owner):
            started.append(
                world.service.start(
                    workspace_id="ws-1", profile_id="fake", prompt="wait"
                ).id
            )

    thread = threading.Thread(target=start)
    thread.start()
    assert taken.wait(10)
    with world.call(world.root):
        assert world.service.stop_all_agents(REASON).ended == 0
    go.set()
    thread.join(10)
    world.until(started[0], "failed")
    assert world.errors(started[0]) == ["agents_stopped"]
    with as_service_account("engine"):
        [end] = of_kind(world.service, started[0], EventKind.TURN_END)
        assert end.data["stop_reason"] == "error"
        assert of_kind(world.service, started[0], EventKind.TEXT) == []
    assert runner.live_count() == 0


def test_a_session_that_waits_for_a_usage_limit_waits_no_more(world):
    session_id = world.begun()
    with world.call(world.owner):
        world.service.stop(session_id)
    stored = world.service.store.get_session(session_id)
    until = world.service.clock.now() + timedelta(hours=1)
    world.service.store.put_session(
        stored.but(usage_wait=UsageWait(until=until, continue_turn=True))
    )
    with world.call(world.root):
        world.service.stop_all_agents(REASON)
    assert world.service.store.get_session(session_id).usage_wait is None
    with world.call(world.root):
        world.service.allow_agents_again()
    world.service.clock.advance(7200)
    assert world.service.runner.continue_waits() == []
    assert world.state(session_id) == "stopped"


def test_a_wait_that_ends_while_all_agents_are_stopped_starts_nothing(world):
    """Also one that the stop did not end (its write failed)."""
    session_id = world.begun()
    with world.call(world.owner):
        world.service.stop(session_id)
    with world.call(world.root):
        world.service.stop_all_agents(REASON)
    stored = world.service.store.get_session(session_id)
    wait = UsageWait(until=world.service.clock.now(), continue_turn=True)
    world.service.store.put_session(stored.but(usage_wait=wait))

    assert world.service.runner.continue_waits() == []
    assert world.state(session_id) == "stopped"
    world.service.runner.check_standing()  # the next check ends the wait
    assert world.service.store.get_session(session_id).usage_wait is None


def test_the_next_check_ends_an_agent_of_an_engine_that_did_not_take_the_stop(world):
    """The stop was taken by another process: its store write is what counts."""
    session_id = world.begun("wait")
    world.store.put_agents_stop(AgentsStop(stopped=True, by="usr_x"))
    assert world.service.runner.check_standing() == [session_id]
    assert world.state(session_id) == "stopped"
    assert world.errors(session_id) == ["agents_stopped"]


def test_a_stop_where_no_runner_runs_is_stored(world):
    world.service.stop_runner()
    with world.call(world.root):
        assert world.service.stop_all_agents(REASON).stopped
    world.service.start_runner("engine-2")
    with world.call(world.owner), pytest.raises(AgentsStoppedError):
        world.service.start(workspace_id="ws-1", profile_id="fake")


def test_two_stops_at_the_same_time_both_hold(world):
    world.begun("wait")
    errors: list[BaseException] = []

    def stop(reason: str) -> None:
        try:
            with world.call(world.root):
                world.service.stop_all_agents(reason)
        except BaseException as exc:  # noqa: BLE001 - told below
            errors.append(exc)

    threads = [threading.Thread(target=stop, args=(f"r{n}",)) for n in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert errors == []
    stop_now = world.store.get_agents_stop()
    assert stop_now.stopped and stop_now.reason in {"r0", "r1", "r2", "r3"}
    assert world.service.runner.live_count() == 0


def test_who_may_stop_all_agents(world):
    session_id = world.begun("wait")
    owner_of_the_org = world.h.user("olga")
    world.h.attach(OWNER, owner_of_the_org.id, scope=world.org_scope)
    for who in (world.owner, world.admin, owner_of_the_org):
        with world.call(who):
            for call in (
                lambda: world.service.stop_all_agents(REASON),
                lambda: world.service.allow_agents_again(),
                lambda: world.service.agents_stop(),
            ):
                with pytest.raises((PermissionDeniedError, ResourceNotFoundError)):
                    call()
    # An account holds every action of the service, for no person: it is refused.
    module = world.h.service_account("module/acme")
    world.h.grant(module.id, statement("Allow", ["agent_session:*"], ["*"]))
    accounts = (world.h.as_(module), as_service_account("engine"))
    for context in accounts:
        with context:
            with pytest.raises(PermissionDeniedError, match="Only a person"):
                world.service.stop_all_agents(REASON)
            with pytest.raises(PermissionDeniedError, match="Only a person"):
                world.service.allow_agents_again()
    assert world.state(session_id) == "running"
    assert world.store.get_agents_stop() == AgentsStop()


def test_a_reason_that_is_too_long_is_cut(world):
    with world.call(world.root):
        assert len(world.service.stop_all_agents("x" * 10_000).reason) == 500


# -- a read that failed -------------------------------------------------------------


def test_a_switch_that_cannot_be_read_starts_nothing_and_stops_nothing(world):
    running, stopped = world.begun("wait"), world.begun()
    with world.call(world.owner):
        world.service.stop(stopped)
    world.store.unread = True
    with world.call(world.owner):
        for start in (
            lambda: world.service.start(workspace_id="ws-1", profile_id="fake"),
            lambda: world.service.prompt(stopped, "text"),
            lambda: world.service.resume(stopped),
        ):
            with pytest.raises(AgentsStopNotReadError) as refused:
                start()
            # Nobody said no: the same call may work later.
            assert isinstance(refused.value, ServiceNotRunningError)
    assert world.service.runner.check_standing() == []
    assert world.state(running) == "running"

    world.store.unread = False
    with world.call(world.owner):
        world.service.prompt(stopped, "text")
    world.until(stopped, "idle")


def test_an_agent_that_comes_up_reads_the_switch_again_when_a_read_fails(
    world, monkeypatch
):
    from naas_abi_core.services.agent_session import AgentSessionRunner

    monkeypatch.setattr(AgentSessionRunner, "STOP_READ_WAITS", (0.01, 0.01))
    session_id = world.begun()
    with world.call(world.owner):
        world.service.stop(session_id)
    gate = world.service.runner.require_agents
    accepted = threading.Event()

    def once_accepted() -> None:
        if not accepted.is_set():  # the call's own read works, the next two fail
            gate()
            accepted.set()
            world.store.unread = 2
            return
        gate()

    monkeypatch.setattr(world.service.runner, "require_agents", once_accepted)
    with world.call(world.owner):
        world.service.prompt(session_id, "text")
    wait_for(lambda: world.store.unread == 0)
    world.until(session_id, "idle")
    assert world.errors(session_id) == []


def test_a_wait_is_kept_while_the_switch_cannot_be_read(world):
    session_id = world.begun()
    with world.call(world.owner):
        world.service.stop(session_id)
    stored = world.service.store.get_session(session_id)
    wait = UsageWait(until=world.service.clock.now(), continue_turn=True)
    world.service.store.put_session(stored.but(usage_wait=wait))
    world.store.unread = True
    assert world.service.runner.continue_waits() == []
    assert world.service.store.get_session(session_id).usage_wait == wait


# -- the check of the live agents ---------------------------------------------------


def withdrawn(world: Platform) -> None:
    world.offers.feature = False


def suspended(world: Platform) -> None:
    world.h.admin("suspend_principal", world.owner.id)


def no_feature(world: Platform) -> None:
    world.offers.usable = False


def capped(world: Platform) -> None:
    world.h.grant(
        world.owner.id,
        statement(
            "Deny", ["agent_session:Prompt"], ["${scope}/agent_session:*"], sid="Cap"
        ),
        scope=world.ws_1,
    )


ENDS = [
    pytest.param(withdrawn, "feature_not_offered", id="offer-withdrawn"),
    pytest.param(suspended, "person_not_allowed", id="person-suspended"),
    pytest.param(no_feature, "person_not_allowed", id="feature-denied"),
    pytest.param(capped, "person_not_allowed", id="service-capped"),
]


@pytest.mark.parametrize("kind", ["turn", "idle", "terminal"])
@pytest.mark.parametrize(("change", "reason"), ENDS)
def test_the_next_check_ends_an_agent_that_may_not_go_on(world, change, reason, kind):
    session_id = world.begun(
        "wait" if kind == "turn" else None,
        profile_id="fake-tui" if kind == "terminal" else "fake",
    )
    if kind == "terminal":
        with world.call(world.owner):
            world.service.take_over(session_id)
    assert world.service.runner.check_standing() == []  # all is well: it goes on
    change(world)

    assert world.service.runner.check_standing() == [session_id]

    assert world.state(session_id) == "stopped"
    assert world.service.runner.live_count() == 0
    assert world.errors(session_id) == [reason]
    [refused] = world.recorded(AgentSessionOfferRefused)
    assert (refused.reason, refused.at) == (reason, "check")
    assert (refused.session_id, refused.user) == (session_id, world.owner.id)
    assert world.service.runner.check_standing() == []
    with as_service_account("engine"):
        assert_numbered(world.service, session_id)


def test_the_check_runs_on_its_own_timer(make):
    world = make(
        settings=RunnerSettings(idle_check_seconds=3600, standing_check_seconds=0.05)
    )
    session_id = world.begun("wait")
    suspended(world)
    world.until(session_id, "stopped")
    assert world.errors(session_id) == ["person_not_allowed"]


def test_the_timer_is_within_a_minute():
    assert 0 < RunnerSettings().standing_check_seconds <= 60


def test_the_check_asks_for_the_session_s_person_not_for_who_started_it(world):
    """A session that the engine started for its person (an end of a wait, a work
    run) ends with the person's right, not with the engine's."""
    with use_call_context(
        CallContext(
            principal=service_account("engine"),
            on_behalf_of=world.h.context(world.owner).principal,
            container=world.project,
        )
    ):
        session = world.service.start(
            workspace_id="ws-1", profile_id="fake", prompt="wait"
        )
    world.until(session.id, "running")
    assert world.service.runner.check_standing() == []
    suspended(world)
    assert world.service.runner.check_standing() == [session.id]


def unread_offer(world: Platform) -> Callable[[], None]:
    return _raises(world.offers, "feature_offered")


def unread_use(world: Platform) -> Callable[[], None]:
    return _raises(world.offers, "caller_may_use")


def unread_iam(world: Platform) -> Callable[[], None]:
    return _raises(world.iam, "authorize")


def no_offer_check(world: Platform) -> Callable[[], None]:
    world.service.offers = None
    return lambda: setattr(world.service, "offers", world.offers)


def _raises(target: Any, name: str) -> Callable[[], None]:
    def fails(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("the store is down")

    setattr(target, name, fails)
    return lambda: delattr(target, name)


@pytest.mark.parametrize(
    "fails", [unread_offer, unread_use, unread_iam, no_offer_check]
)
def test_a_check_that_could_not_be_made_ends_nothing(world, fails):
    session_id = world.begun("wait")
    # A right that IAM says is gone is an answer: for the switch's own read, only the
    # switch says no.
    (no_feature if fails is unread_use else suspended)(world)
    back = fails(world)
    for _ in range(3):
        assert world.service.runner.check_standing() == []
    assert world.state(session_id) == "running" and world.errors(session_id) == []
    back()
    assert world.service.runner.check_standing() == [session_id]  # asked again


def test_one_check_that_fails_keeps_no_other_one_from_its_end(world, monkeypatch):
    first, second = world.begun("wait"), world.begun("wait")
    withdrawn(world)
    standing = world.service.standing

    def check(session: Any, context: Any) -> Any:
        if session.id == first:
            raise RuntimeError("the store is down")
        return standing(session, context)

    monkeypatch.setattr(world.service.runner, "standing", check)
    assert world.service.runner.check_standing() == [second]
    assert world.state(first) == "running"


def test_a_wait_of_a_person_who_may_not_go_on_ends(world):
    session_id = world.begun()
    with world.call(world.owner):
        world.service.stop(session_id)
    stored = world.service.store.get_session(session_id)
    wait = UsageWait(until=world.service.clock.now(), continue_turn=True)
    world.service.store.put_session(stored.but(usage_wait=wait))
    back = unread_use(world)
    suspended(world)
    fail_iam = unread_iam(world)
    assert world.service.runner.continue_waits() == []
    assert world.service.store.get_session(session_id).usage_wait == wait  # not read
    fail_iam()
    back()

    assert world.service.runner.continue_waits() == []
    ended = world.service.store.get_session(session_id)
    assert ended.usage_wait is None and ended.state == SessionState.STOPPED
    assert world.errors(session_id) == ["person_not_allowed"]


def test_the_refusal_of_a_start_stays_the_offer_s(world):
    withdrawn(world)
    with world.call(world.owner), pytest.raises(FeatureNotOfferedError):
        world.service.start(workspace_id="ws-1", profile_id="fake")


# -- a service account that owns a session --------------------------------------------


@pytest.fixture
def module(world):
    """A module's account that may use agent sessions, and a call it makes for no
    person."""
    account = world.h.service_account("module/acme")
    world.h.grant(account.id, statement("Allow", ["agent_session:*"], ["*"]))
    principal = world.h.context(account).principal
    return account, lambda: use_call_context(
        CallContext(principal=principal, container=world.ws_1)
    )


def of_the_module(world: Platform, call: Any, **options: Any) -> str:
    with call():
        session = world.service.start(workspace_id="ws-1", profile_id="fake", **options)
    world.until(session.id, "running" if options else "idle")
    return session.id


def test_the_check_asks_for_an_account_as_an_account(world, module):
    account, call = module
    session_id = of_the_module(world, call, prompt="wait")
    assert world.service.store.get_session(session_id).owner == account.id

    assert world.service.runner.check_standing() == []
    assert world.state(session_id) == "running"

    with as_service_account("engine"):
        world.iam.suspend_principal(account.id)
    assert world.service.runner.check_standing() == [session_id]
    assert world.errors(session_id) == ["person_not_allowed"]


@pytest.mark.parametrize("stays", [True, False])
def test_a_wait_of_an_account_goes_on_while_the_account_may(world, module, stays):
    account, call = module
    session_id = of_the_module(world, call)
    with call():
        world.service.stop(session_id)
    stored = world.service.store.get_session(session_id)
    wait = UsageWait(until=world.service.clock.now(), continue_turn=True)
    world.service.store.put_session(stored.but(usage_wait=wait))
    if not stays:
        with as_service_account("engine"):
            world.iam.suspend_principal(account.id)

    assert world.service.runner.continue_waits() == ([session_id] if stays else [])

    if stays:
        world.until(session_id, "idle")
        assert world.service.runner.check_standing() == []
    assert world.errors(session_id) == ([] if stays else ["person_not_allowed"])
    assert world.service.store.get_session(session_id).usage_wait is None


# -- a person whose right comes from a group of their sign-in ------------------------


class SignedIn:
    """``gina``: a member of ``ws-1`` only by a group that her sign-in carries, on
    her own login, whose usage limit a prompt ``limit`` meets."""

    def __init__(self, make: Callable[..., Platform], **options: Any) -> None:
        clock = FakeClock()
        logins = login_services(clock.now)
        self.usage = logins["login_usage"]
        self.world = make(
            clock=clock, profiles=login_catalog(FAKE), **logins, **options
        )
        self.world.offers.logins = True
        self.person = self.world.h.user("gina")
        self.group = self.world.h.group("sales")
        self.world.h.attach(MEMBER, self.group.id, scope=self.world.ws_1)
        with self.call():
            self.login = add_login(self.world.service)

    def call(self) -> Any:
        who = self.world.h.context(self.person, groups=frozenset({self.group.id}))
        return use_call_context(
            CallContext(
                principal=service_account("api"),
                on_behalf_of=who.principal,
                container=self.world.ws_1,
            )
        )

    def full(self) -> None:
        resets = self.world.service.clock.now() + timedelta(hours=1)
        self.usage.windows = (UsageWindow("five_hour", 100.0, resets),)

    def waits(self, session_id: str) -> UsageWait:
        return wait_for(
            lambda: self.world.service.store.get_session(session_id).usage_wait,
            what="its wait for the usage limit",
        )

    def reset(self) -> None:
        self.world.service.clock.advance(3601)
        self.usage.windows = (UsageWindow("five_hour", 10.0),)

    def limited(self) -> str:
        """A session of hers that met the limit in a turn, and waits."""
        with self.call():
            session = self.world.service.start(workspace_id="ws-1", profile_id="fake")
        self.world.until(session.id, "idle")
        self.full()
        with self.call():
            self.world.service.prompt(session.id, "limit")
        assert self.waits(session.id).groups == (self.group.id,)
        return session.id


def no_right_of_the_group(signed_in: SignedIn) -> None:
    world = signed_in.world
    with as_service_account("engine"):
        world.iam.delete_group(signed_in.group.id)


def person_suspended(signed_in: SignedIn) -> None:
    with as_service_account("engine"):
        signed_in.world.iam.suspend_principal(signed_in.person.id)


def person_denied(signed_in: SignedIn) -> None:
    signed_in.world.h.grant(
        signed_in.person.id, statement("Deny", ["agent_session:Prompt"], ["*"])
    )


LOSSES = [person_suspended, person_denied, no_right_of_the_group]


def test_a_right_of_a_sign_in_s_group_counts_at_the_end_of_a_usage_limit(make):
    signed_in = SignedIn(make)
    world = signed_in.world
    session_id = signed_in.limited()
    signed_in.reset()

    assert world.service.runner.continue_waits() == [session_id]

    world.until(session_id, "idle")
    # The check of the live agents has the groups too, and a next wait.
    assert world.service.runner.check_standing() == []
    assert world.errors(session_id) == ["usage_limit"]
    signed_in.full()
    with signed_in.call():
        world.service.prompt(session_id, "limit")
    assert signed_in.waits(session_id).groups == (signed_in.group.id,)


@pytest.mark.parametrize("lost", LOSSES)
def test_a_right_lost_during_the_usage_limit_ends_the_wait(make, lost):
    signed_in = SignedIn(make)
    world = signed_in.world
    session_id = signed_in.limited()
    lost(signed_in)
    signed_in.reset()

    assert world.service.runner.continue_waits() == []

    assert world.errors(session_id) == ["usage_limit", "person_not_allowed"]
    assert world.service.store.get_session(session_id).usage_wait is None


@pytest.mark.parametrize("lost", LOSSES)
def test_a_right_lost_after_the_usage_limit_ends_the_agent(make, lost):
    signed_in = SignedIn(make)
    world = signed_in.world
    session_id = signed_in.limited()
    signed_in.reset()
    assert world.service.runner.continue_waits() == [session_id]
    world.until(session_id, "idle")
    lost(signed_in)

    assert world.service.runner.check_standing() == [session_id]
    assert world.errors(session_id) == ["usage_limit", "person_not_allowed"]


@pytest.mark.parametrize("barred", [False, True])
def test_a_no_with_unknown_groups_is_final_only_for_a_suspended_person(make, barred):
    """A wait stored before its groups were kept."""
    signed_in = SignedIn(make)
    world = signed_in.world
    session_id = signed_in.limited()
    stored = world.service.store.get_session(session_id)
    wait = replace(stored.usage_wait, groups=None)
    world.service.store.put_session(stored.but(usage_wait=wait))
    if barred:
        person_suspended(signed_in)
    signed_in.reset()

    for _check in range(2):
        assert world.service.runner.continue_waits() == []

    left = world.service.store.get_session(session_id).usage_wait
    assert left == (None if barred else wait)
    assert world.errors(session_id)[1:] == (["person_not_allowed"] if barred else [])
    if not barred:  # signed in, their prompt goes on
        with signed_in.call():
            world.service.prompt(session_id, "text")
        world.until(session_id, "idle")
        assert world.service.store.get_session(session_id).usage_wait is None


# -- the sandbox of an agent that never had its agent session --------------------------


@pytest.mark.parametrize("how", ["stop of all", "check"])
def test_the_sandbox_of_an_agent_that_still_starts_goes(make, tmp_path, how):
    slow, boxes = Opening(tmp_path / "slow", open_delay=0.5), Sandboxes()
    world = make(transport=slow, sandboxes=boxes)
    with world.call(world.owner):
        session = world.service.start(
            workspace_id="ws-1", profile_id="fake", prompt="text"
        )
    assert slow.opening.wait(10)
    if how == "check":
        withdrawn(world)
        assert world.service.runner.check_standing() == [session.id]
    else:
        with world.call(world.root):
            world.service.stop_all_agents(REASON)
    assert world.state(session.id) == "failed"  # nothing loads it again
    assert boxes.deleted == [session.id]


@pytest.mark.parametrize("how", ["stop of all", "check"])
def test_the_sandbox_of_an_agent_with_its_session_stays(make, how):
    boxes = Sandboxes()
    world = make(sandboxes=boxes)
    session_id = world.begun("wait")
    if how == "check":
        withdrawn(world)
        world.service.runner.check_standing()
    else:
        with world.call(world.root):
            world.service.stop_all_agents(REASON)
    assert world.state(session_id) == "stopped"
    assert boxes.deleted == []


def test_the_sandbox_of_a_first_start_that_may_not_go_on_after_its_wait_goes(make):
    boxes = Sandboxes()
    signed_in = SignedIn(make, sandboxes=boxes)
    world = signed_in.world
    signed_in.limited()  # her login is at its limit
    with signed_in.call():
        session = world.service.start(
            workspace_id="ws-1", profile_id="fake", prompt="text"
        )
    signed_in.waits(session.id)
    boxes.deleted.clear()
    person_suspended(signed_in)
    signed_in.reset()

    assert world.service.runner.continue_waits() == []
    assert world.state(session.id) == "failed"
    assert boxes.deleted == [session.id]


def test_the_sandbox_of_an_agent_that_starts_on_a_removed_login_goes(make, tmp_path):
    slow, boxes = Opening(tmp_path / "slow", open_delay=0.5), Sandboxes()
    signed_in = SignedIn(make, transport=slow, sandboxes=boxes)
    world = signed_in.world
    with signed_in.call():
        session = world.service.start(
            workspace_id="ws-1", profile_id="fake", prompt="text"
        )
        assert slow.opening.wait(10)
        world.service.logins.remove_login(signed_in.login.id)
    world.until(session.id, "failed")
    wait_for(lambda: boxes.deleted == [session.id], what="its sandbox deleted")


# -- what the audit record says -----------------------------------------------------


def counts(world: Platform) -> tuple[int, int]:
    """Of the event, and of the stored stop."""
    [event] = world.recorded(AllAgentsStopped)
    return event.count, world.store.get_agents_stop().ended


def test_the_count_stays_when_the_waits_cannot_be_read(world):
    first, second = world.begun("wait"), world.begun("wait")
    back = _raises(world.store, "sessions_waiting")
    with world.call(world.root):
        stop = world.service.stop_all_agents(REASON)
    back()
    assert stop.stopped and stop.ended == 2
    assert (world.state(first), world.state(second)) == ("stopped", "stopped")
    assert counts(world) == (2, 2)


def test_the_count_stays_when_an_agent_takes_too_long_to_end(world, monkeypatch):
    slow, quick = world.begun("wait"), world.begun("wait")
    runner = world.service.runner
    interrupt, call, go = runner._interrupt, runner._call, asyncio.Event()

    async def late(live: Any, detail: str) -> None:
        if live.session.id == slow:
            await go.wait()
        await interrupt(live, detail)

    monkeypatch.setattr(runner, "_interrupt", late)
    monkeypatch.setattr(runner, "_call", lambda coro: call(coro, 1.0))
    with world.call(world.root):
        stop = world.service.stop_all_agents(REASON)
    assert stop.stopped and stop.ended == 2
    assert world.state(quick) == "stopped"
    assert counts(world) == (2, 2)
    runner._require_loop().call_soon_threadsafe(go.set)
    world.until(slow, "stopped")


def test_a_count_that_cannot_be_stored_is_in_the_audit_record(world, monkeypatch):
    world.begun("wait")
    put, puts = world.store.put_agents_stop, []

    def once(stop: AgentsStop) -> AgentsStop:
        puts.append(stop)
        if len(puts) > 1:
            raise RuntimeError("the store is down")
        return put(stop)

    monkeypatch.setattr(world.store, "put_agents_stop", once)
    with world.call(world.root):
        stop = world.service.stop_all_agents(REASON)
    assert stop.stopped and stop.ended == 1
    assert counts(world) == (1, 0)


# -- one agent that ends slowly ------------------------------------------------------


@pytest.mark.parametrize("how", ["stop of all", "check"])
def test_the_agents_end_together(world, monkeypatch, how):
    both = {world.begun("wait"), world.begun("wait")}
    runner, begun = world.service.runner, set()
    interrupt, all_began = runner._interrupt, asyncio.Event()

    async def after_the_other(live: Any, detail: str) -> None:
        begun.add(live.session.id)
        if begun == both:
            all_began.set()
        await asyncio.wait_for(all_began.wait(), 10)
        await interrupt(live, detail)

    monkeypatch.setattr(runner, "_interrupt", after_the_other)
    if how == "check":
        withdrawn(world)
        assert set(runner.check_standing()) == both
    else:
        with world.call(world.root):
            assert world.service.stop_all_agents(REASON).ended == 2
    assert {world.state(each) for each in both} == {"stopped"}


def test_the_agents_that_stop_already_are_waited_for_together(world, monkeypatch):
    runner = world.service.runner
    going = [runner._lives[world.begun()] for _ in range(4)]
    monkeypatch.setattr(runner_module, "CLOSE_TIMEOUT", 1.0)
    for live in going:
        live.stopping = True
    began = time.monotonic()
    assert runner.stop_all("root") == []
    assert time.monotonic() - began < 3
    for live in going:
        live.stopping = False  # the fixture ends them


# -- a workspace administrator, and the session of another person -------------------


def test_the_admin_sees_the_task_of_a_live_run_by_its_number(world):
    session_id = world.begun(
        "wait", started_for=StartedFor(42, stage="In progress", agent="Builder")
    )
    other = world.begun("wait")
    with world.call(world.admin):
        rows = {row.id: row for row in world.service.list_live(workspace_id="ws-1")}
    assert rows[session_id].started_for == StartedFor(42)  # no stage, no agent
    assert rows[other].started_for is None


@pytest.mark.parametrize("where", ["workspace", "project"])
@pytest.mark.parametrize("how", ["cancel", "stop", "close"])
def test_a_workspace_admin_ends_a_session_of_another_person(world, how, where):
    container = world.project if where == "project" else world.ws_1
    session_id = world.begun("wait", title="Ana's pay", container=container)
    with world.call(world.admin):
        [row] = world.service.list_live(workspace_id="ws-1")
        assert (row.id, row.owner, row.state) == (session_id, world.owner.id, "running")
        ended = getattr(world.service, how)(session_id)
    if how == "cancel":
        assert ended is True
        world.until(session_id, "idle")
    else:
        state = "stopped" if how == "stop" else "closed"
        assert ended.state == world.state(session_id) == state
        assert world.service.runner.live_count() == 0
    kind = AgentSessionClosed if how == "close" else AgentSessionCancelled
    [event] = world.recorded(kind)
    assert (event.user, event.owner) == (world.admin.id, world.owner.id)
    assert event.session_id == session_id


def test_the_admin_reads_nothing_of_it_and_writes_nothing_in_it(world):
    session_id = world.begun("wait", title="Ana's pay", profile_id="fake-tui")
    with world.call(world.admin):
        [row] = world.service.list_live(workspace_id="ws-1")
        stopped = world.service.stop(session_id)
        for seen in (row, stopped, world.service.close(session_id)):
            assert seen.title == "" and seen.last_seq == 0
            assert seen == seen.seen_by_an_administrator()
        for call in (
            lambda: world.service.get(session_id),
            lambda: world.service.events(session_id),
            lambda: world.service.stream(session_id),
            lambda: world.service.prompt(session_id, "text"),
            lambda: world.service.answer(session_id, "r", Answer(option_id="allow")),
            lambda: world.service.resume(session_id),
            lambda: world.service.take_over(session_id),
            lambda: world.service.give_back(session_id),
            lambda: world.service.attach_terminal(session_id, cols=80, rows=24),
            lambda: world.service.add_file(
                session_id, name="a.txt", content_type="text/plain", data=b"a"
            ),
        ):
            with pytest.raises((SessionNotFoundError, PermissionDeniedError)):
                call()


def test_the_admin_s_stop_ends_a_terminal_too(world):
    session_id = world.begun(profile_id="fake-tui")
    with world.call(world.owner):
        world.service.take_over(session_id)
        # Its owner's stop leaves the terminal that they hold.
        assert world.service.stop(session_id).state == SessionState.TAKEN_OVER
    with world.call(world.admin):
        assert world.service.stop(session_id).state == SessionState.STOPPED
    assert world.service.runner.live_count() == 0


def test_who_may_not_end_the_session_of_another_person(world):
    session_id = world.begun("wait")
    member, elsewhere = world.h.user("mia"), world.h.user("eve")
    world.h.attach(MEMBER, member.id, scope=world.ws_1)
    world.h.attach(ADMIN, elsewhere.id, scope=world.ws_2)
    for who in (member, elsewhere):
        for container in (world.ws_1, world.ws_2):
            with world.call(who, container):
                for how in ("cancel", "stop", "close"):
                    with pytest.raises(SessionNotFoundError):
                        getattr(world.service, how)(session_id)
                assert world.service.list_live(workspace_id="ws-1") == []
    assert world.state(session_id) == "running"


def test_a_key_or_an_agent_of_the_admin_ends_no_session_of_another_person(world):
    """What the admin's own agent may do (its session key) is less than what they
    may do."""
    from naas_abi_core.services.agent_session.McpKeyPorts import mcp_scope

    session_id = world.begun("wait")
    with world.call(world.admin):
        mine = world.service.start(workspace_id="ws-1", profile_id="fake")
    scope = mcp_scope(world.service.store.get_session(mine.id), ())
    context = CallContext(
        principal=world.h.context(world.admin).principal,
        container=world.ws_1,
        scope=scope,
    )
    with use_call_context(context):
        for how in ("cancel", "stop", "close"):
            with pytest.raises(SessionNotFoundError):
                getattr(world.service, how)(session_id)
        assert world.service.list_live(workspace_id="ws-1") == []
    assert world.state(session_id) == "running"


def test_a_right_that_cannot_be_read_ends_no_session(world):
    session_id = world.begun("wait")
    back = unread_iam(world)
    with world.call(world.admin), pytest.raises(Exception, match="store is down"):
        try:
            world.service.close(session_id)
        finally:
            back()
    assert world.state(session_id) == "running"


def test_the_platform_admin_ends_one_session_too(world):
    first, second = world.begun("wait"), world.begun("wait")
    with world.call(world.root):
        assert world.service.stop(first).state == SessionState.STOPPED
    assert (world.state(first), world.state(second)) == ("stopped", "running")


# -- the store ----------------------------------------------------------------------


def test_the_stop_is_compared_and_set():
    store = SessionStoreInMemoryAdapter()
    first = store.put_agents_stop(AgentsStop(stopped=True, by="a"))
    with pytest.raises(StoreConflict):
        store.put_agents_stop(AgentsStop(stopped=False, by="b"))
    assert store.get_agents_stop() == first
    assert not store.put_agents_stop(replace(first, stopped=False)).stopped


def test_a_session_waits_for_its_state(world):
    """(The helper of these tests reads the store: a stopped session stays so.)"""
    session_id = world.begun()
    with world.call(world.owner):
        wait_state(world.service, session_id, "idle")


@pytest.mark.parametrize("act", ["start", "resume"])
def test_a_right_that_cannot_be_read_is_no_refusal_of_a_start(world, act):
    """A work run that waits keeps its place then (``OfferNotReadError``)."""
    session_id = world.begun()
    with world.call(world.owner):
        world.service.stop(session_id)
        back = unread_iam(world)
        with pytest.raises(OfferNotReadError):
            if act == "start":
                world.service.start(workspace_id="ws-1", profile_id="fake")
            else:
                world.service.resume(session_id)
        back()
        assert len(world.service.list().items) == 1
