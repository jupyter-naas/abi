"""The usage limit of a person's own login: out, switch, wait.

A turn on a login ends at a rate limit (the fake agent's ``limit``, in the
form of ``claude-agent-acp``). The login's usage is read at once: a window at
100 % makes the login ``out`` until its reset, and the session moves to the
next login of its owner's order with room, where a short prompt continues the
turn. With no login with room, the session waits, and the runner's wait check
continues it at the reset. A short throttle marks nothing. The session never
moves to the organisation's key by itself. The 5-minute reading of a login in
use marks it out before an error comes.

The tokens are made at run time (``fake_token``): none sits in the source."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from naas_abi_core.services.agent_session.adapters.secondary.CredentialDeliveryAdapters import (
    CredentialDeliveryInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.session_codec import (
    session_to_data,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    EventKind,
    NoGitIdentityError,
    SessionEvent,
    SessionState,
    UsageWait,
)
from naas_abi_core.services.agent_session.AgentSessionRunner import (
    CONTINUE_PROMPT,
    RunnerSettings,
)
from naas_abi_core.services.agent_session.git_identity import (
    GitIdentity,
)
from naas_abi_core.services.agent_session.LoginPorts import (
    CLAUDE_CODE_TOKEN,
    ORGANISATION,
    LimitSignal,
    Login,
    LoginState,
    UsageReading,
    UsageResult,
    UsageStatus,
    UsageWindow,
    full_until,
    limit_signal,
)
from naas_abi_core.services.agent_session.LoginService import (
    LOGIN_MOVED,
    LOGIN_OUT,
    with_result,
)
from naas_abi_core.services.agent_session.tests.agent_session_login_credential_test import (
    LOGIN_ENV,
    ORG_KEY,
    ORG_VALUE,
    Rig,
    _catalog,
)
from naas_abi_core.services.agent_session.tests.login_support import (
    T0,
    captured_logs,
    fake_token,
    login_world,
)
from naas_abi_core.services.agent_session.tests.support import (
    events,
    of_kind,
    wait_for,
)


@pytest.fixture
def rig(tmp_path):
    """The world of the credential tests: Alice and Bob in ws-1, the
    organisation's key, and a delivery that records what each sandbox holds."""
    delivery = CredentialDeliveryInMemoryAdapter({ORG_KEY: ORG_VALUE})
    world = login_world(
        tmp_path,
        profiles=_catalog(),
        credentials=delivery,
        settings=RunnerSettings(idle_check_seconds=0, idle_stop_seconds=60),
    )
    made = Rig(world, delivery)
    try:
        yield made
    finally:
        made.service.stop_runner()


# -- helpers ----------------------------------------------------------------------


def _full(rig: Rig, hours: float = 2) -> datetime:
    """The vendor's reading from now on: the five-hour window at its limit,
    until ``hours`` from now (its reset)."""
    resets = rig.world.clock.now() + timedelta(hours=hours)
    rig.world.usage.windows = (
        UsageWindow("five_hour", 100.0, resets),
        UsageWindow("seven_day", 40.0, resets + timedelta(days=3)),
    )
    return resets


def _low(rig: Rig) -> None:
    rig.world.usage.windows = (
        UsageWindow("five_hour", 10.0, rig.world.clock.now() + timedelta(hours=4)),
        UsageWindow("seven_day", 20.0),
    )


def _two_logins(rig: Rig) -> tuple[Login, Login]:
    first = rig.world.add(rig.world.alice, "First", fake_token("f"))
    second = rig.world.add(rig.world.alice, "Second", fake_token("s"))
    with rig.as_(rig.world.alice):
        rig.service.logins.set_order(CLAUDE_CODE_TOKEN, [first.id, second.id])
    return first, second


def _prompt(rig: Rig, session_id: str, text: str) -> None:
    with rig.as_(rig.world.alice):
        rig.service.prompt(session_id, text)


def _ends(rig: Rig, session_id: str) -> list[str]:
    return [
        e.data["stop_reason"]
        for e in of_kind(rig.service, session_id, EventKind.TURN_END)
    ]


def _messages(rig: Rig, session_id: str) -> list[dict[str, Any]]:
    return [e.data for e in of_kind(rig.service, session_id, EventKind.USER_MESSAGE)]


def _waiting(rig: Rig, session_id: str):
    return wait_for(
        lambda: (
            stored
            if (stored := rig.service.store.get_session(session_id)).usage_wait
            and stored.state == SessionState.STOPPED
            else None
        ),
        what="a usage wait",
    )


def _idle_after(rig: Rig, session_id: str, turns: int):
    """The session idle, with ``turns`` turns ended."""
    try:
        _idle_wait(rig, session_id, turns)
    except AssertionError:
        seen = [(e.kind.value, e.data) for e in events(rig.service, session_id)]
        raise AssertionError(f"Not idle after {turns} turns: {seen}") from None
    return rig.service.store.get_session(session_id)


def _idle_wait(rig: Rig, session_id: str, turns: int) -> None:
    wait_for(
        lambda: (
            len(_ends(rig, session_id)) >= turns
            and rig.service.store.get_session(session_id).state == SessionState.IDLE
        ),
        what=f"{turns} turns and idle",
    )


def _stored_login(rig: Rig, login_id: str) -> Login:
    return rig.service.logins.store.get_login(login_id)


def _activity(rig: Rig, event_type: str) -> list[Any]:
    return [e for e in rig.world.activity.events if e.event_type == event_type]


# -- the signal and the rule (no runner) --------------------------------------------


def test_the_signal_is_the_form_of_claude_agent_acp():
    at = int(datetime(2026, 12, 9, 15, 0, tzinfo=UTC).timestamp())
    data = {
        "errorKind": "rate_limit",
        "rateLimit": {
            "status": "rejected",
            "resetsAt": at,
            "rateLimitType": "five_hour",
        },
    }
    assert limit_signal(data) == LimitSignal(
        rejected=True, resets_at=datetime(2026, 12, 9, 15, 0, tzinfo=UTC)
    )
    assert limit_signal({"errorKind": "rate_limit"}) == LimitSignal()
    assert limit_signal(
        {"errorKind": "rate_limit", "rateLimit": {"status": "allowed_warning"}}
    ) == LimitSignal(rejected=False)
    # Other errors, and values of another type, are no limit.
    for other in (None, "text", {"details": "x"}, {"errorKind": "overloaded"}):
        assert limit_signal(other) is None
    odd = {"errorKind": "rate_limit", "rateLimit": {"status": 1, "resetsAt": "soon"}}
    assert limit_signal(odd) == LimitSignal()


def _login(**changes: Any) -> Login:
    login = Login(
        id="l1",
        owner="alice",
        kind=CLAUDE_CODE_TOKEN,
        name="Mine",
        created_at=T0,
        updated_at=T0,
        token_set_at=T0,
        acknowledged_at=T0,
        acknowledgement_version=1,
        key_id="k",
    )
    return login.but(**changes)


def _reading(*windows: UsageWindow) -> UsageResult:
    return UsageResult(UsageStatus.OK, UsageReading(read_at=T0, windows=windows))


def test_a_full_window_makes_the_login_out_until_its_reset():
    soon, later = T0 + timedelta(hours=1), T0 + timedelta(days=2)
    both = _reading(
        UsageWindow("five_hour", 100.0, soon), UsageWindow("seven_day", 103.5, later)
    )
    # Every full window must reset: the latest.
    assert full_until(both.reading) == later
    out = with_result(_login(), both, T0)
    assert (out.state, out.out_until) == (LoginState.OUT, later)
    # A reading below the limit is a short throttle: nothing. An out login
    # stays out until its time (the limit can be one the reading does not
    # show); then it is ``ok`` again.
    low = _reading(UsageWindow("five_hour", 99.9, soon))
    assert with_result(_login(), low, T0).state == LoginState.OK
    kept = with_result(out, low, T0)
    assert (kept.state, kept.out_until) == (LoginState.OUT, later)
    after = later + timedelta(seconds=1)
    back = with_result(out, low, after)
    assert (back.state, back.out_until) == (LoginState.OK, None)
    # A full window with no reset: out for an hour.
    none = _reading(UsageWindow("five_hour", 100.0))
    assert with_result(_login(), none, T0).out_until == T0 + timedelta(hours=1)


def test_with_no_reading_the_agents_word_decides():
    no_scope = UsageResult(UsageStatus.NO_SCOPE)
    later = T0 + timedelta(hours=3)
    rejected = LimitSignal(rejected=True, resets_at=later)
    out = with_result(_login(), no_scope, T0, rejected)
    assert (out.state, out.out_until) == (LoginState.OUT, later)
    unavailable = UsageResult(UsageStatus.UNAVAILABLE)
    assert with_result(_login(), unavailable, T0, rejected).state == LoginState.OUT
    # No word, or not ``rejected``: a throttle.
    for signal in (None, LimitSignal(), LimitSignal(resets_at=later)):
        assert with_result(_login(), no_scope, T0, signal).state == LoginState.OK
    # The vendor's ``rejected`` with a reset to come wins over a reading with
    # no full window (a limit of a window the reading does not show); with no
    # reset, or one that has passed, the reading decides: a throttle.
    low = _reading(UsageWindow("five_hour", 20.0, T0 + timedelta(hours=4)))
    out = with_result(_login(), low, T0, rejected)
    assert (out.state, out.out_until) == (LoginState.OUT, later)
    for signal in (
        LimitSignal(rejected=True),
        LimitSignal(rejected=True, resets_at=T0),
    ):
        assert with_result(_login(), low, T0, signal).state == LoginState.OK
    # A refused token is ``rejected``, whatever the agent said.
    refused = with_result(_login(), UsageResult(UsageStatus.REJECTED), T0, rejected)
    assert refused.state == LoginState.REJECTED


# -- out, then the next login ----------------------------------------------------------


def test_at_the_limit_the_login_is_out_and_the_session_moves_and_continues(rig):
    first, second = _two_logins(rig)
    session = rig.started()
    assert session.credential == first.id
    resets = _full(rig)
    reads = len(rig.world.usage.calls)
    _prompt(rig, session.id, "limit")
    moved = wait_for(
        lambda: (
            s
            if (s := rig.service.store.get_session(session.id)).credential == second.id
            else None
        ),
        what="the move",
    )
    moved = _idle_after(rig, session.id, 2)
    assert moved.credential == second.id and moved.usage_wait is None
    # The usage was read at once; the login is out until its reset.
    assert len(rig.world.usage.calls) == reads + 1
    stored = _stored_login(rig, first.id)
    assert (stored.state, stored.out_until) == (LoginState.OUT, resets)
    with rig.as_(rig.world.alice):
        shown = rig.service.logins.get_login(first.id)
    assert (shown.state, shown.out_until) == (LoginState.OUT, resets)
    # The turn the limit stopped, then the service's prompt that continues it.
    assert _ends(rig, session.id) == ["error", "end_turn"]
    [person, service] = _messages(rig, session.id)
    assert person["content"][0]["text"] == "limit" and "source" not in person
    assert service == {
        "content": [{"type": "text", "text": CONTINUE_PROMPT}],
        "source": "service",
    }
    # A status event names the new login and the reset of the old one.
    [move] = [
        e.data
        for e in of_kind(rig.service, session.id, EventKind.STATUS)
        if "previous_credential" in e.data
    ]
    assert move == {
        "state": "starting",
        "detail": "usage limit",
        "credential": second.id,
        "login_name": "Second",
        "previous_credential": first.id,
        "previous_resets_at": resets.isoformat(),
    }
    assert rig.errors(session.id) == []
    # Never the organisation's key: the sandbox holds the new login only.
    assert [x[1] for x in rig.delivery.launched_logins] == [first.id, second.id]
    assert rig.delivery.launched == []
    assert rig.held(session.id) == {LOGIN_ENV: f"login:{second.id}"}
    # The activity log: out (until when), and the move; the owner's entries.
    [out] = _activity(rig, LOGIN_OUT)
    assert out.attributes == {
        "login_id": first.id,
        "kind": CLAUDE_CODE_TOKEN,
        "out_until": resets.isoformat(),
    }
    [move_entry] = _activity(rig, LOGIN_MOVED)
    assert move_entry.attributes == {
        "session_id": session.id,
        "workspace_id": "ws-1",
        "kind": CLAUDE_CODE_TOKEN,
        "from_login_id": first.id,
        "to_login_id": second.id,
    }
    assert {out.actor_id, move_entry.actor_id} == {rig.world.alice.id}


@pytest.mark.parametrize("word", ["throttle", "limit"])
def test_a_throttle_with_no_window_at_its_limit_marks_nothing(rig, monkeypatch, word):
    """Below 100 %, and with no ``rejected`` whose reset is still to come, a
    rate limit is a short throttle: the turn fails as any error, the login
    stays ``ok``, the agent stays on it."""
    past = rig.world.clock.now() - timedelta(minutes=1)
    monkeypatch.setenv("FAKE_ACP_LIMIT_RESETS_AT", str(int(past.timestamp())))
    first, _second = _two_logins(rig)
    session = rig.started()
    _low(rig)
    _prompt(rig, session.id, word)
    after = _idle_after(rig, session.id, 1)
    assert _ends(rig, session.id) == ["error"]
    assert [e["code"] for e in rig.errors(session.id)] == ["acp_error"]
    assert after.credential == first.id and after.usage_wait is None
    assert _stored_login(rig, first.id).state == LoginState.OK
    assert [x[1] for x in rig.delivery.launched_logins] == [first.id]
    assert _activity(rig, LOGIN_OUT) == [] and _activity(rig, LOGIN_MOVED) == []


def test_the_vendors_rejected_wins_over_a_reading_with_no_full_window(rig, monkeypatch):
    """The vendor refused the turn for a limit that the reading does not show
    (a model's own window, say): the login is ``out`` until the reset it gave,
    the session moves, and a later reading below 100 % does not end it early."""
    resets = rig.world.clock.now() + timedelta(hours=2)
    monkeypatch.setenv("FAKE_ACP_LIMIT_RESETS_AT", str(int(resets.timestamp())))
    first, second = _two_logins(rig)
    session = rig.started()
    _low(rig)
    _prompt(rig, session.id, "limit")
    moved = _idle_after(rig, session.id, 2)
    assert moved.credential == second.id
    stored = _stored_login(rig, first.id)
    assert (stored.state, stored.out_until) == (LoginState.OUT, resets)
    rig.world.clock.advance(61)
    with rig.as_(rig.world.alice):  # the owner's own refresh: below 100 %
        rig.service.logins.refresh_usage(first.id)
    stored = _stored_login(rig, first.id)
    assert (stored.state, stored.out_until) == (LoginState.OUT, resets)


def test_a_token_with_no_usage_scope_goes_out_on_the_agents_word(rig, monkeypatch):
    """A ``claude setup-token`` token reads no usage: the agent's
    ``rateLimit`` (``rejected`` and its reset) decides."""
    resets = rig.world.clock.now() + timedelta(hours=2)
    monkeypatch.setenv("FAKE_ACP_LIMIT_RESETS_AT", str(int(resets.timestamp())))
    first, second = _two_logins(rig)
    session = rig.started()
    rig.world.usage.status = UsageStatus.NO_SCOPE
    _prompt(rig, session.id, "limit")
    moved = _idle_after(rig, session.id, 2)
    assert moved.credential == second.id
    stored = _stored_login(rig, first.id)
    assert (stored.state, stored.out_until) == (LoginState.OUT, resets)


# -- no login with room: the wait --------------------------------------------------------


def test_with_no_login_with_room_the_session_waits_and_continues_at_the_reset(rig):
    login = rig.world.add(rig.world.alice, "Only", fake_token("o"))
    session = rig.started(credential=login.id)
    resets = _full(rig, hours=1)
    _prompt(rig, session.id, "limit")
    stored = _waiting(rig, session.id)
    assert stored.usage_wait == UsageWait(until=resets, continue_turn=True, groups=())
    [error] = rig.errors(session.id)
    assert error["code"] == "usage_limit"
    assert error["resets_at"] == resets.isoformat()
    assert error["continues_at"] == resets.isoformat()
    assert rig.held(session.id) == {}  # the login's provider went with the agent
    runner = rig.service.runner
    # Before the reset: nothing.
    assert runner.continue_waits() == []
    rig.world.clock.advance(3601)
    _low(rig)
    # The check is safe to run twice, also at the same time: once.
    with ThreadPoolExecutor(2) as pool:
        started = list(pool.map(lambda _: runner.continue_waits(), range(2)))
    assert sorted(len(x) for x in started) == [0, 1]
    assert runner.continue_waits() == []
    after = _idle_after(rig, session.id, 2)
    assert after.credential == login.id and after.usage_wait is None
    assert _ends(rig, session.id) == ["error", "end_turn"]
    assert _messages(rig, session.id)[-1]["source"] == "service"
    assert [x[1] for x in rig.delivery.launched_logins] == [login.id, login.id]
    assert rig.delivery.launched == []
    with rig.as_(rig.world.alice):
        assert rig.service.logins.get_login(login.id).state == LoginState.OK
    assert runner.continue_waits() == []


def test_a_stop_ends_the_wait_for_the_reset(rig):
    """A stopped agent does not start again by itself."""
    login = rig.world.add(rig.world.alice, "Only", fake_token("o"))
    session = rig.started(credential=login.id)
    _full(rig, hours=1)
    _prompt(rig, session.id, "limit")
    _waiting(rig, session.id)
    with rig.as_(rig.world.alice):
        stopped = rig.service.stop(session.id)
    assert stopped.state == SessionState.STOPPED and stopped.usage_wait is None
    rig.world.clock.advance(3601)
    _low(rig)
    assert rig.service.runner.continue_waits() == []


@pytest.mark.parametrize("logins", [1, 2])
@pytest.mark.parametrize("during", ["limit_reached", "choose"])
def test_a_stop_while_the_limit_is_read_starts_nothing_again(
    rig, monkeypatch, logins, during
):
    """With another login that has room, or none: no move and no wait."""
    if logins == 2:
        first, _ = _two_logins(rig)
    else:
        first = rig.world.add(rig.world.alice, "Only", fake_token("o"))
    session = rig.started(credential=first.id)
    _full(rig, hours=1)
    chooser = rig.service.session_credentials
    real, reading, go = getattr(chooser, during), threading.Event(), threading.Event()

    def slow(*args, **kwargs):
        reading.set()
        assert go.wait(10)
        return real(*args, **kwargs)

    monkeypatch.setattr(chooser, during, slow)
    _prompt(rig, session.id, "limit")
    assert reading.wait(10)
    live = rig.service.runner._lives[session.id]
    with ThreadPoolExecutor(1) as pool:

        def stop():
            with rig.as_(rig.world.alice):
                return rig.service.stop(session.id)

        stopping = pool.submit(stop)
        wait_for(lambda: live.ending, what="the stop")
        go.set()
        stopped = stopping.result(20)
    assert stopped.state == SessionState.STOPPED and stopped.usage_wait is None
    assert rig.service.runner.live_count() == 0
    assert _ends(rig, session.id) == ["cancelled"]
    _low(rig)
    rig.world.clock.advance(3601)
    assert rig.service.runner.continue_waits() == []
    assert rig.service.store.get_session(session.id) == stopped


def test_a_stop_that_comes_as_the_wait_is_written_ends_it(rig, monkeypatch):
    login = rig.world.add(rig.world.alice, "Only", fake_token("o"))
    session = rig.started(credential=login.id)
    _full(rig, hours=1)
    runner = rig.service.runner
    real, down, go = runner._stop_connection, threading.Event(), threading.Event()

    async def slow(live):
        down.set()
        await asyncio.to_thread(go.wait, 10)
        await real(live)

    monkeypatch.setattr(runner, "_stop_connection", slow)
    _prompt(rig, session.id, "limit")
    assert down.wait(10)  # the session stops for its limit already
    with ThreadPoolExecutor(1) as pool:

        def stop():
            with rig.as_(rig.world.alice):
                return rig.service.stop(session.id)

        stopping = pool.submit(stop)
        time.sleep(0.2)
        go.set()
        stopped = stopping.result(20)
    assert stopped.state == SessionState.STOPPED and stopped.usage_wait is None
    rig.world.clock.advance(3601)
    _low(rig)
    assert runner.continue_waits() == []


def test_never_the_organisations_key_even_first_in_the_order(rig):
    login = rig.world.add(rig.world.alice, "Only", fake_token("o"))
    with rig.as_(rig.world.alice):
        rig.service.logins.set_order(CLAUDE_CODE_TOKEN, [ORGANISATION, login.id])
    session = rig.started(credential=login.id)
    _full(rig, hours=1)
    _prompt(rig, session.id, "limit")
    _waiting(rig, session.id)
    # At the reset the login is out again (a later reset): it waits again,
    # never on the key.
    rig.world.clock.advance(3601)
    later = rig.world.clock.now() + timedelta(hours=1)
    store = rig.service.logins.store
    store.put_login(
        store.get_login(login.id).but(state=LoginState.OUT, out_until=later)
    )
    assert rig.service.runner.continue_waits() == [session.id]
    wait_for(
        lambda: (
            (w := rig.service.store.get_session(session.id).usage_wait)
            and w.until == later
        ),
        what="the next wait",
    )
    again = rig.service.store.get_session(session.id)
    assert again.usage_wait == UsageWait(until=later, continue_turn=True, groups=())
    assert again.state == SessionState.STOPPED and again.credential == login.id
    assert [e["code"] for e in rig.errors(session.id)] == ["usage_limit"] * 2
    assert rig.delivery.launched == []
    assert ORG_KEY not in json.dumps(rig.delivery.held)


def test_the_feature_turned_off_during_the_wait_continues_on_no_login(rig):
    login = rig.world.add(rig.world.alice, "Only", fake_token("o"))
    session = rig.started(credential=login.id)
    _full(rig, hours=1)
    _prompt(rig, session.id, "limit")
    _waiting(rig, session.id)
    rig.world.offers.logins = False
    rig.world.clock.advance(3601)
    _low(rig)
    assert rig.service.runner.continue_waits() == [session.id]
    wait_for(
        lambda: (
            [e["code"] for e in rig.errors(session.id)]
            == ["usage_limit", "login_not_offered"]
        ),
        what="the refusal",
    )
    stored = rig.wait(session.id, SessionState.STOPPED)
    assert stored.usage_wait is None
    assert [x[1] for x in rig.delivery.launched_logins] == [login.id]
    assert rig.delivery.launched == []
    assert rig.service.runner.continue_waits() == []


def test_the_owner_resumes_before_the_reset_on_another_credential(rig):
    login = rig.world.add(rig.world.alice, "Only", fake_token("o"))
    session = rig.started(credential=login.id)
    _full(rig, hours=1)
    _prompt(rig, session.id, "limit")
    _waiting(rig, session.id)
    with rig.as_(rig.world.alice):
        rig.service.resume(session.id, credential=ORGANISATION)
    resumed = rig.wait(session.id, SessionState.IDLE)
    assert resumed.credential == ORGANISATION and resumed.usage_wait is None
    rig.world.clock.advance(3601)
    assert rig.service.runner.continue_waits() == []


def test_a_first_start_that_waits_starts_at_the_reset_with_its_prompt(rig):
    """A start with no credential with room waits (no ``failed``), and its
    own prompt goes to the agent at the reset."""
    login = rig.world.add(rig.world.alice, "Only", fake_token("o"))
    resets = rig.world.clock.now() + timedelta(hours=1)
    store = rig.service.logins.store
    store.put_login(
        store.get_login(login.id).but(state=LoginState.OUT, out_until=resets)
    )
    session = rig.start(prompt="hello there")
    stored = _waiting(rig, session.id)
    assert stored.acp_session_id is None
    assert stored.usage_wait is not None and stored.usage_wait.resend_turn
    rig.world.clock.advance(3601)
    assert rig.service.runner.continue_waits() == [session.id]
    after = _idle_after(rig, session.id, 2)
    assert after.acp_session_id and after.credential == login.id
    texts = [m["content"][0]["text"] for m in _messages(rig, session.id)]
    assert texts == ["hello there", "hello there"]
    assert "source" not in _messages(rig, session.id)[-1]


def _names(rig: Rig, answer: GitIdentity | Exception) -> list[str]:
    """What each read of a person's git name gives from now on, with one try; the
    reads."""
    asked: list[str] = []

    def read(person: str) -> GitIdentity:
        asked.append(person)
        if isinstance(answer, Exception):
            raise answer
        return answer

    runner = rig.service.runner
    runner.settings = replace(runner.settings, git_identity_waits=())
    runner.git_identity = read
    return asked


ALICE = GitIdentity("Alice", "alice@example.com")


@pytest.mark.parametrize("first_start", [False, True], ids=["a turn", "a first start"])
def test_a_wait_whose_start_cannot_read_the_name_waits_again_with_its_prompt(
    rig, first_start
):
    """After the reset, IAM does not answer: the session keeps its wait and its
    prompt, as often as it takes, then goes on by itself, once."""
    login = rig.world.add(rig.world.alice, "Only", fake_token("o"))
    clock, runner, store = rig.world.clock, rig.service.runner, rig.service.store
    if first_start:
        logins = rig.service.logins.store
        until = clock.now() + timedelta(hours=1)
        logins.put_login(
            logins.get_login(login.id).but(state=LoginState.OUT, out_until=until)
        )
        session = rig.start(prompt="hello there")
    else:
        session = rig.started(credential=login.id)
        _full(rig, hours=1)
        _prompt(rig, session.id, "limit")
    waited = _waiting(rig, session.id).usage_wait
    messages = _messages(rig, session.id)
    clock.advance(3601)
    _low(rig)

    _names(rig, ConnectionError("IAM did not answer"))
    for tries in (1, 2):
        assert runner.continue_waits() == [session.id]
        wait_for(lambda n=tries: len(rig.errors(session.id)) == 1 + n, what="an error")
        stored = _waiting(rig, session.id)
        assert stored.usage_wait == replace(
            waited, until=clock.now() + timedelta(seconds=60)
        )
        error = rig.errors(session.id)[-1]
        assert error["code"] == "git_identity_not_read"
        assert error["continues_at"] == stored.usage_wait.until.isoformat()
        assert _messages(rig, session.id) == messages  # its prompt is not sent
        wait_for(lambda: runner.live_count() == 0, what="its place")
        assert runner.continue_waits() == []  # not before the delay
        clock.advance(61)

    _names(rig, ALICE)
    assert runner.continue_waits() == [session.id]
    after = _idle_after(rig, session.id, 2)
    assert after.usage_wait is None and after.credential == login.id
    sent = _messages(rig, session.id)[len(messages) :]
    assert [m["content"][0]["text"] for m in sent] == [
        "hello there" if first_start else CONTINUE_PROMPT
    ]
    assert runner.continue_waits() == []
    assert store.get_session(session.id).state == SessionState.IDLE


def test_a_wait_of_a_person_with_no_email_ends(rig):
    """An answer, not a failed read: the start fails and nothing tries again."""
    login = rig.world.add(rig.world.alice, "Only", fake_token("o"))
    session = rig.started(credential=login.id)
    _full(rig, hours=1)
    _prompt(rig, session.id, "limit")
    _waiting(rig, session.id)
    rig.world.clock.advance(3601)
    _low(rig)
    _names(rig, NoGitIdentityError("no email"))
    assert rig.service.runner.continue_waits() == [session.id]
    wait_for(lambda: rig.errors(session.id)[-1]["code"] == "resume_failed")
    wait_for(lambda: rig.service.runner.live_count() == 0)
    stored = rig.service.store.get_session(session.id)
    assert stored.state == SessionState.STOPPED and stored.usage_wait is None


def test_an_early_prompt_that_cannot_read_the_name_waits_for_the_reset(rig):
    """The person prompts before the reset and IAM does not answer: the session
    keeps the reset it waits for, now with the person's own prompt."""
    login = rig.world.add(rig.world.alice, "Only", fake_token("o"))
    session = rig.started(credential=login.id)
    resets = _full(rig, hours=1)
    _prompt(rig, session.id, "limit")
    _waiting(rig, session.id)
    _names(rig, ConnectionError("IAM did not answer"))
    _prompt(rig, session.id, "mine")
    wait_for(lambda: rig.errors(session.id)[-1]["code"] == "git_identity_not_read")
    wait = _waiting(rig, session.id).usage_wait
    assert wait.until == resets and wait.resend_turn and not wait.continue_turn
    _names(rig, ALICE)
    rig.world.clock.advance(3601)
    _low(rig)
    wait_for(lambda: rig.service.runner.live_count() == 0)
    assert rig.service.runner.continue_waits() == [session.id]
    _idle_after(rig, session.id, 3)
    assert _messages(rig, session.id)[-1]["content"][0]["text"] == "mine"


def test_a_move_to_another_login_whose_read_fails_continues_the_turn(rig):
    """The runner stopped the agent to move it: it keeps the name it had."""
    first, second = _two_logins(rig)
    _names(rig, ALICE)
    session = rig.started()
    _full(rig)
    asked = _names(rig, ConnectionError("IAM did not answer"))
    _prompt(rig, session.id, "limit")
    after = _idle_after(rig, session.id, 2)
    assert asked == [session.owner]
    assert after.credential == second.id != first.id
    assert _ends(rig, session.id) == ["error", "end_turn"]


def test_after_a_switch_the_persons_next_prompt_is_the_persons(rig):
    """The service's continue prompt is its own turn's only: the person's
    next prompt on the same agent has no ``source``."""
    _first, second = _two_logins(rig)
    session = rig.started()
    _full(rig)
    _prompt(rig, session.id, "limit")
    moved = _idle_after(rig, session.id, 2)
    assert moved.credential == second.id
    assert rig.service.runner._lives[session.id].turn_source is None
    _prompt(rig, session.id, "hello again")
    _idle_after(rig, session.id, 3)
    last = _messages(rig, session.id)[-1]
    assert last["content"][0]["text"] == "hello again" and "source" not in last


def test_a_session_continued_after_a_wait_stays_on_its_login_at_a_restart(rig):
    """The continuation runs as the engine for the owner: a later restart of
    its agent (a key renewal) keeps it on the login, never on the
    organisation's key."""
    login = rig.world.add(rig.world.alice, "Only", fake_token("o"))
    session = rig.started(credential=login.id)
    _full(rig, hours=1)
    _prompt(rig, session.id, "limit")
    _waiting(rig, session.id)
    rig.world.clock.advance(3601)
    _low(rig)
    runner = rig.service.runner
    assert runner.continue_waits() == [session.id]
    _idle_after(rig, session.id, 2)
    live = runner._lives[session.id]
    assert runner._call(runner._restart_for_key(live)) is True
    wait_for(
        lambda: (
            runner._lives.get(session.id) is not None
            and runner._lives[session.id] is not live
            and rig.service.store.get_session(session.id).state == SessionState.IDLE
            and len(rig.delivery.launched_logins) == 3
        ),
        what="the restart",
    )
    after = rig.service.store.get_session(session.id)
    assert after.credential == login.id
    assert [x[1] for x in rig.delivery.launched_logins] == [login.id] * 3
    assert rig.delivery.launched == []  # never the organisation's key
    assert rig.held(session.id) == {LOGIN_ENV: f"login:{login.id}"}
    assert rig.errors(session.id)[-1]["code"] == "usage_limit"


def test_a_reading_of_the_old_token_never_marks_the_new_one(rig, monkeypatch):
    """The owner replaced the token while the old one was read: the old
    token's answer (refused, or at its limit) does not mark the new one."""
    login = rig.world.add(rig.world.alice, "Only", fake_token("o"))
    usage = rig.world.usage
    real = usage.read
    replaced: list[bool] = []

    def read(kind: str, token: Any) -> UsageResult:
        if not replaced:
            replaced.append(True)
            with rig.as_(rig.world.alice):
                rig.service.logins.replace_token(login.id, fake_token("n"))
            return UsageResult(UsageStatus.REJECTED)  # the old token's answer
        return real(kind, token)

    monkeypatch.setattr(usage, "read", read)
    rig.world.clock.advance(301)
    rig.service.logins.watch_usage(login.id, session_owner=rig.world.alice.id)
    stored = _stored_login(rig, login.id)
    assert replaced == [True]
    assert stored.state == LoginState.OK and stored.out_until is None
    assert stored.token_set_at == rig.world.clock.now()


def test_a_continued_first_start_that_the_offer_refuses_is_failed(rig):
    """A first start that waited, then the model is no longer offered at the
    reset: the session is ``failed`` (it has no ACP session and no wait), not
    ``stopped`` for ever."""
    login = rig.world.add(rig.world.alice, "Only", fake_token("o"))
    resets = rig.world.clock.now() + timedelta(hours=1)
    store = rig.service.logins.store
    store.put_login(
        store.get_login(login.id).but(state=LoginState.OUT, out_until=resets)
    )
    session = rig.start(prompt="hello there")
    _waiting(rig, session.id)
    rig.world.offers.models = frozenset()
    rig.world.clock.advance(3601)
    assert rig.service.runner.continue_waits() == [session.id]
    failed = rig.wait(session.id, SessionState.FAILED)
    assert failed.usage_wait is None and failed.acp_session_id is None
    assert [e["code"] for e in rig.errors(session.id)][-1] == "offer_refused"
    assert rig.delivery.launched_logins == []


def test_an_early_resume_still_out_keeps_the_continue_prompt(rig):
    """The owner resumes before the reset, and every login is still out: the
    session waits again, and the continue prompt still goes at the reset."""
    login = rig.world.add(rig.world.alice, "Only", fake_token("o"))
    session = rig.started(credential=login.id)
    resets = _full(rig, hours=1)
    _prompt(rig, session.id, "limit")
    _waiting(rig, session.id)
    with rig.as_(rig.world.alice):
        rig.service.resume(session.id)
    wait_for(
        lambda: (
            [e["code"] for e in rig.errors(session.id)] == ["usage_limit"] * 2
            and rig.service.store.get_session(session.id).usage_wait is not None
        ),
        what="the second wait",
    )
    again = rig.service.store.get_session(session.id)
    assert again.usage_wait == UsageWait(until=resets, continue_turn=True, groups=())
    rig.world.clock.advance(3601)
    _low(rig)
    assert rig.service.runner.continue_waits() == [session.id]
    _idle_after(rig, session.id, 2)
    assert _messages(rig, session.id)[-1]["source"] == "service"


def test_a_prompt_to_send_again_is_found_among_old_events(rig):
    """The person's prompt that waited is read back however many events came
    after it; a prompt that is not found gives an error, not silence."""
    login = rig.world.add(rig.world.alice, "Only", fake_token("o"))
    resets = rig.world.clock.now() + timedelta(hours=1)
    store = rig.service.logins.store
    store.put_login(
        store.get_login(login.id).but(state=LoginState.OUT, out_until=resets)
    )
    session = rig.start(prompt="hello there")
    stored = _waiting(rig, session.id)
    runner = rig.service.runner
    # 150 events after the prompt.
    turn = stored.usage_wait.resend_turn
    assert runner._prompt_of(stored, turn) == [{"type": "text", "text": "hello there"}]
    sessions = rig.service.store
    stored = sessions.get_session(session.id)
    last = sessions.newest_seq(stored)
    for seq in range(last + 1, last + 151):
        sessions.append_event(
            SessionEvent(
                session_id=session.id,
                seq=seq,
                at=rig.world.clock.now(),
                kind=EventKind.STATUS,
                data={"state": "stopped", "detail": "filler"},
            )
        )
    later = stored.but(last_seq=last + 150)
    assert runner._prompt_of(later, turn) == [{"type": "text", "text": "hello there"}]
    assert runner._prompt_of(later, "no-such-turn") is None


def test_a_prompt_to_send_again_that_is_not_found_gives_an_error(rig):
    login = rig.world.add(rig.world.alice, "Only", fake_token("o"))
    resets = rig.world.clock.now() + timedelta(hours=1)
    store = rig.service.logins.store
    store.put_login(
        store.get_login(login.id).but(state=LoginState.OUT, out_until=resets)
    )
    session = rig.start(prompt="hello there")
    stored = _waiting(rig, session.id)
    assert stored.usage_wait is not None
    lost = UsageWait(until=stored.usage_wait.until, resend_turn="no-such-turn")
    rig.service.store.put_session(stored.but(usage_wait=lost))
    rig.world.clock.advance(3601)
    assert rig.service.runner.continue_waits() == [session.id]
    rig.wait(session.id, SessionState.IDLE)
    [*_, error] = rig.errors(session.id)
    assert error["code"] == "internal_error"
    assert "send it again" in error["message"]


# -- the 5-minute reading ---------------------------------------------------------------


def test_the_reading_while_in_use_every_5_minutes_and_none_without_a_session(rig):
    first, second = _two_logins(rig)
    session = rig.started()
    runner, usage = rig.service.runner, rig.world.usage
    reads = len(usage.calls)
    assert runner.check_usage() == []
    rig.world.clock.advance(301)
    assert runner.check_usage() == [first.id]
    assert len(usage.calls) == reads + 1
    checked = _stored_login(rig, first.id).usage_checked_at
    assert checked == rig.world.clock.now()
    assert runner.check_usage() == []  # not due again yet
    # A reading at the limit: out at once, and the idle agent moves.
    rig.world.clock.advance(301)
    resets = _full(rig)
    assert runner.check_usage() == [first.id]
    stored = _stored_login(rig, first.id)
    assert (stored.state, stored.out_until) == (LoginState.OUT, resets)
    moved = wait_for(
        lambda: (
            s
            if (s := rig.service.store.get_session(session.id)).credential == second.id
            and s.state == SessionState.IDLE
            else None
        ),
        what="the move",
    )
    assert moved.usage_wait is None and _ends(rig, session.id) == []
    assert [x[1] for x in rig.delivery.launched_logins] == [first.id, second.id]
    # No session on a login: no reading.
    rig.world.clock.advance(61)
    runner.check_idle()
    rig.wait(session.id, SessionState.STOPPED)
    reads = len(usage.calls)
    rig.world.clock.advance(301)
    assert runner.check_usage() == []
    assert len(usage.calls) == reads


# -- never the token ------------------------------------------------------------------


def test_the_token_is_in_no_event_document_activity_entry_or_log(rig):
    tokens = (fake_token("p"), fake_token("r"))
    with captured_logs() as lines:
        first = rig.world.add(rig.world.alice, "First", tokens[0])
        second = rig.world.add(rig.world.alice, "Second", tokens[1])
        session = rig.started(credential=first.id)
        rig.world.clock.advance(301)
        rig.service.runner.check_usage()
        _full(rig, hours=1)
        _prompt(rig, session.id, "limit")
        _idle_after(rig, session.id, 2)
        assert rig.service.store.get_session(session.id).credential == second.id
        _prompt(rig, session.id, "limit")
        _waiting(rig, session.id)
        rig.world.clock.advance(3601)
        _low(rig)
        rig.service.runner.continue_waits()
        _idle_after(rig, session.id, 4)
    texts = {
        "events": json.dumps(
            [asdict(e) for e in events(rig.service, session.id)], default=str
        ),
        "session": json.dumps(
            session_to_data(rig.service.store.get_session(session.id)), default=str
        ),
        "activity": repr(rig.world.activity.events),
        "audit": json.dumps([repr(e) for e in rig.world.events.emitted]),
        "logs": "\n".join(lines),
        "delivery": repr(rig.delivery.launched_logins)
        + repr(rig.delivery.held)
        + repr(rig.delivery.login_tokens),
        "logins": repr(
            [
                rig.service.logins.store.get_login(x.id).metadata()
                for x in (first, second)
            ]
        ),
    }
    found = sorted(
        name for name, text in texts.items() for token in tokens if token in text
    )
    assert found == []
    assert _activity(rig, LOGIN_OUT) and _activity(rig, LOGIN_MOVED)
