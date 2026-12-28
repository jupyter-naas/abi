"""A person's own Master whose agent session stopped: with no error, on an error, or because its conversation is lost.
After a loss, one fresh conversation starts by itself and the panel says what was lost; after any other error, the
conversation is kept and Start picks it up again. A coordinator's Master, which never resumes, still starts fresh."""

from dataclasses import replace

import pytest

from naas_abi_core.services.work.master.domain.agent_test import (
    ACME,
    ADA,
    LIVE,
    OWNER,
    SETTINGS,
    Parts,
    started_for,
)
from naas_abi_core.services.work.master.domain.models import (
    AgentState,
    MasterEnd,
    MasterState,
)

pytestmark = pytest.mark.anyio

OLD = "session-1"  # its last agent session; the launcher starts from `session-5`
GATEWAY = "The sandbox gateway does not answer"


class Panel:
    """Ada's own Master, picked up again by her Start."""

    def __init__(self) -> None:
        self.parts = Parts(SETTINGS, replace(LIVE, live=False, session_id=OLD))
        self.agent = self.parts.agent()

    async def start(self) -> None:
        await self.agent.adopt()
        await self.agent.start(by=ADA)
        await self.agent.settled()

    async def stops(self, session: str = OLD, **why) -> None:
        self.parts.launcher.still_open.add(session)
        self.parts.launcher.report(session, AgentState.CLOSED, **why)
        self.agent.sessions_changed({session})
        await self.agent.settled()

    async def loses(self, session: str = OLD, replaced: bool = True) -> None:
        await self.stops(
            session, error="Resource not found", lost=True, replaced=replaced
        )

    async def fails(self, session: str, error: str, lasting: bool = False) -> None:
        self.parts.launcher.report(
            session, AgentState.FAILED, error=error, lasting=lasting
        )
        self.agent.sessions_changed({session})
        await self.agent.settled()

    async def restarts(self) -> None:
        """The engine restarts: what only its process knew is gone."""
        await self.agent.close()
        self.agent = self.parts.agent()
        await self.agent.adopt()
        await self.agent.settled()

    async def current(self) -> str:
        """The agent session it has now."""
        session = await self.parts.sessions.get(OWNER)
        assert session is not None and session.session_id is not None
        return session.session_id

    async def after(self, seconds: float) -> None:
        self.parts.now += seconds
        await self.agent.tick()
        await self.agent.settled()

    @property
    def launches(self) -> list[str | None]:
        return [launch.resume for launch in self.parts.launcher.launches]

    async def state(self) -> MasterState:
        return await self.agent.state("usr_ada")


@pytest.fixture
async def panel():
    panel = Panel()
    await panel.start()
    assert panel.launches == [OLD]
    yield panel
    await panel.agent.close()


@pytest.mark.parametrize("replaced", [True, False], ids=["replaced", "kept"])
async def test_a_lost_conversation_gives_one_fresh_one_by_itself(panel, replaced):
    await panel.loses(replaced=replaced)

    state = await panel.state()
    assert (state.live, state.resumes, state.error) == (False, False, None)
    await panel.after(29)
    assert panel.launches == [OLD]
    await panel.after(1)
    assert panel.launches == [OLD, None]
    # For the person it runs for, and theirs alone.
    assert panel.parts.launcher.launches[-1].by == ADA
    assert panel.parts.launcher.closes == ([OLD] if replaced else [])
    for _ in range(3):
        await panel.after(60)
    assert panel.launches == [OLD, None] and (await panel.state()).live


@pytest.mark.parametrize("replaced", [True, False], ids=["replaced", "kept"])
async def test_the_panel_says_what_was_lost_and_keeps_saying_it_while_the_fresh_one_runs(
    panel, replaced
):
    await panel.loses(replaced=replaced)
    before = await panel.state()
    await panel.after(30)
    state = await panel.state()

    assert state.live and state.notice is not None and before.notice is not None
    assert "A fresh conversation starts by itself" in before.notice
    assert "A fresh conversation took its place" in state.notice
    assert "send your last message again" in state.notice
    # Only a sandbox known to be another one is said to be gone; a kept session is named, for its person to close.
    assert ("is gone" in state.notice) is replaced
    assert ("was not deleted" in state.notice) is not replaced
    assert state.kept_session_ids == (() if replaced else (OLD,))

    # It outlives a restart, and ends with the next Start (or New) after the fresh one ran.
    again = panel.parts.agent()
    await again.adopt()
    assert (await again.state("usr_ada")).notice == state.notice
    await again.close()
    await panel.agent.stop("usr_ada")
    assert (await panel.state()).notice == state.notice
    await panel.agent.start(by=ADA)
    await panel.agent.settled()
    assert (await panel.state()).notice is None


async def test_while_the_fresh_one_starts_the_panel_says_so(panel):
    await panel.loses()
    panel.parts.launcher.starts_as = AgentState.STARTING
    await panel.after(30)

    notice = (await panel.state()).notice or ""
    assert "A fresh conversation starts now" in notice and "by itself" not in notice


async def test_new_drops_what_the_panel_says_and_starts_one_conversation(panel):
    await panel.loses()
    await panel.agent.new(ADA)
    await panel.agent.settled()
    for _ in range(3):
        await panel.after(60)

    assert (await panel.state()).notice is None
    assert panel.launches == [OLD, None]


async def test_its_person_s_start_starts_the_fresh_one_at_once(panel):
    await panel.loses()
    await panel.agent.start(by=ADA)
    await panel.agent.settled()
    await panel.after(60)

    assert panel.launches == [OLD, None]
    assert (await panel.state()).notice


async def test_a_fresh_start_that_fails_waits_longer_each_time_and_not_without_end(
    panel,
):
    panel.parts.launcher.starts_as = AgentState.STARTING
    await panel.loses()
    await panel.after(30)
    for wait in (60, 120, 240, 480, 960):
        await panel.fails((await panel.parts.sessions.get(OWNER)).session_id, GATEWAY)
        state = await panel.state()
        assert GATEWAY in (state.error or "") and state.notice
        starts = len(panel.launches)
        await panel.after(wait - 1)
        assert len(panel.launches) == starts, wait
        await panel.after(1)
        assert len(panel.launches) == starts + 1, wait

    # The wait is at its limit: nothing by itself any more, only its person's Start.
    await panel.fails((await panel.parts.sessions.get(OWNER)).session_id, GATEWAY)
    starts = len(panel.launches)
    for _ in range(3):
        await panel.after(3600)
    assert len(panel.launches) == starts
    assert "Start starts a fresh conversation" in ((await panel.state()).error or "")
    # Nor after an engine restart.
    await panel.restarts()
    for _ in range(3):
        await panel.after(3600)
    assert len(panel.launches) == starts
    assert "Press Start" in ((await panel.state()).notice or "")


async def test_a_fresh_start_the_service_refuses_is_tried_again(panel):
    await panel.loses()
    panel.parts.launcher.failure = "It couldn't start: no answer"
    await panel.after(30)
    state = await panel.state()
    assert not state.live and "tries again in 1 minute" in (state.error or "")
    assert state.notice

    await panel.after(60)
    state = await panel.state()
    assert state.live and state.error is None and state.notice


async def test_stopped_after_a_refused_fresh_start_it_no_longer_says_that_it_tries_again(
    panel,
):
    await panel.loses()
    panel.parts.launcher.failure = "It couldn't start: no answer"
    await panel.after(30)
    await panel.agent.stop("usr_ada")

    state = await panel.state()
    assert state.error is None and state.notice
    await panel.after(3600)
    assert panel.launches == [OLD, None]


async def test_a_fresh_start_with_no_usable_login_waits_for_its_person(panel):
    await panel.loses()
    await panel.after(30)
    await panel.fails("session-5", "No login of yours can run it", lasting=True)
    for _ in range(3):
        await panel.after(3600)

    assert panel.launches == [OLD, None]
    assert "No login of yours can run it." in ((await panel.state()).error or "")
    await panel.restarts()
    await panel.after(3600)
    assert panel.launches == [OLD, None]


@pytest.mark.parametrize(
    "why",
    [
        {"error": GATEWAY},
        {"error": "No login of yours can run it", "lasting": True},
        {"error": "The usage limit is reached"},
    ],
    ids=["gateway", "login", "usage limit"],
)
async def test_after_an_error_that_is_no_loss_start_picks_the_same_conversation_up(
    panel, why
):
    await panel.stops(**why)

    state = await panel.state()
    assert (state.live, state.resumes, state.notice) == (False, True, None)
    assert why["error"] in (state.error or "")
    for _ in range(5):
        await panel.after(600)
    assert panel.launches == [OLD] and panel.parts.launcher.closes == []

    await panel.agent.start(by=ADA)
    await panel.agent.settled()
    assert panel.launches == [OLD, OLD]
    state = await panel.state()
    assert state.live and state.error is None


async def test_a_session_the_service_continues_itself_is_live_again_with_no_error(
    panel,
):
    await panel.stops(error="The usage limit is reached")
    panel.parts.launcher.report(OLD, AgentState.STARTING)
    panel.agent.sessions_changed({OLD})
    await panel.agent.settled()

    state = await panel.state()
    assert state.live and state.error is None


async def test_a_stop_with_no_error_says_nothing(panel):
    await panel.stops()

    state = await panel.state()
    assert (state.live, state.resumes, state.error, state.notice) == (
        False,
        True,
        None,
        None,
    )


async def test_a_read_that_fails_decides_nothing_until_the_next_look(panel):
    panel.parts.launcher.unreadable = True
    await panel.loses()
    for _ in range(3):
        await panel.after(30)
    state = await panel.state()
    assert state.live and state.error is None and state.notice is None
    assert panel.parts.launcher.closes == []

    panel.parts.launcher.unreadable = False
    await panel.after(30)
    assert (await panel.state()).notice
    await panel.after(30)
    assert panel.launches == [OLD, None]


async def test_after_a_restart_during_the_wait_the_fresh_one_still_starts(panel):
    await panel.loses()
    await panel.restarts()
    await panel.after(1)

    assert panel.launches == [OLD, None]


@pytest.mark.parametrize("how", ["stop", "end"])
async def test_a_master_ended_during_the_wait_starts_no_more(panel, how):
    """Its person's Stop, or the host's end of the Master of a person who left."""
    await panel.loses()
    await (panel.agent.stop("usr_ada") if how == "stop" else panel.agent.end(OWNER))
    for _ in range(3):
        await panel.after(60)
    assert panel.launches == [OLD]
    await panel.restarts()
    for _ in range(3):
        await panel.after(3600)
    assert panel.launches == [OLD]
    # Its person still reads what was lost, with no promise of a start by itself: their Start is the fresh one.
    state = await panel.state()
    assert state.notice is not None and "by itself" not in state.notice
    assert "Press Start, then send your last message again" in state.notice
    assert state.error is None
    await panel.agent.start(by=ADA)
    await panel.agent.settled()
    assert panel.launches == [OLD, None] and (await panel.state()).notice


@pytest.mark.parametrize("was_up", [False, True], ids=["never up", "up"])
async def test_a_fresh_one_that_stops_on_an_error_waits_for_its_person_and_keeps_the_notice(
    panel, was_up
):
    """At a usage limit, the service leaves the fresh session `stopped`, not failed: no start each 30 s without end."""
    await panel.loses(replaced=False)
    panel.parts.launcher.starts_as = AgentState.STARTING
    panel.parts.launcher.resumes_to = AgentState.STARTING
    await panel.after(30)
    fresh = await panel.current()
    if was_up:
        panel.parts.launcher.report(fresh, AgentState.IDLE)
        panel.agent.sessions_changed({fresh})
        await panel.agent.settled()
    await panel.stops(fresh, error="The usage limit is reached")
    for _ in range(20):
        await panel.after(30)

    assert panel.launches == [OLD, None]
    state = await panel.state()
    assert "usage limit" in (state.error or "") and state.resumes
    assert state.notice and state.kept_session_ids == (OLD,)

    # The next Start picks that conversation up, and still says what was lost, until it ran.
    await panel.agent.start(by=ADA)
    await panel.agent.settled()
    assert panel.launches == [OLD, None, fresh]
    state = await panel.state()
    assert state.notice and state.kept_session_ids == (OLD,)


async def test_a_start_refused_with_no_report_does_not_stay_live(panel):
    """The offer refuses the resume of a stopped session: the service writes an error and no status, so no report comes,
    and the first look still read it as starting."""
    await panel.agent.stop("usr_ada")
    panel.parts.launcher.resumes_to = AgentState.STARTING
    await panel.agent.start(by=ADA)
    await panel.agent.settled()
    assert (await panel.state()).live
    panel.parts.launcher.report(
        OLD, AgentState.CLOSED, error="The model is not offered"
    )
    await panel.after(30)

    state = await panel.state()
    assert not state.live and "The model is not offered." in (state.error or "")


@pytest.mark.parametrize("replaced", [True, False], ids=["replaced", "kept"])
async def test_a_second_loss_keeps_the_session_of_the_first(panel, replaced):
    await panel.loses(replaced=False)
    await panel.after(30)
    fresh = await panel.current()
    await panel.loses(fresh, replaced=replaced)

    state = await panel.state()
    assert state.kept_session_ids == ((OLD,) if replaced else (OLD, fresh))
    assert "The old session of an earlier loss was not deleted" in (state.notice or "")
    assert panel.parts.launcher.closes == ([fresh] if replaced else [])


async def test_the_end_of_a_person_s_master_still_names_the_sessions_it_left(panel):
    await panel.loses(replaced=False)
    await panel.agent.end(OWNER)

    session = await panel.parts.sessions.get(OWNER)
    assert session is not None and session.kept_sessions == (OLD,)


async def test_a_close_that_fails_does_not_stop_the_fresh_start(panel):
    async def refuses(session_id):
        raise RuntimeError("no answer")

    panel.parts.launcher.close = refuses
    await panel.loses()
    await panel.after(30)

    assert panel.launches == [OLD, None]


async def test_a_coordinator_s_master_still_starts_fresh_after_a_loss():
    """It never resumes: a session of it that stopped, whatever the reason, is gone, and its next one is a fresh one."""
    parts = Parts()
    agent = parts.agent()
    await started_for(agent)
    parts.launcher.report(
        "session-5", AgentState.CLOSED, error="Resource not found", lost=True
    )
    agent.sessions_changed({"session-5"})
    await agent.settled()
    state = await agent.coordinator(ACME.key)
    assert (state.live, state.ended) == (False, MasterEnd.GONE)

    await started_for(agent)
    assert [launch.resume for launch in parts.launcher.launches] == [None, None]
    assert (await agent.coordinator(ACME.key)).live
    await agent.close()
