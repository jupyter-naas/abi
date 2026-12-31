import asyncio
from dataclasses import replace
from datetime import UTC, datetime

import pytest

from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_coordinator_launcher import (
    InMemoryCoordinatorLauncher,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_coordinator_models import (
    InMemoryCoordinatorModels,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_coordinator_places import (
    InMemoryCoordinatorPlaces,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_coordinator_reasons import (
    InMemoryCoordinatorReasons,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_coordinator_sessions import (
    InMemoryCoordinatorSessions,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_coordinator_settings import (
    InMemoryCoordinatorSettings,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_coordinator_threads import (
    InMemoryCoordinatorThreads,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_open_items import (
    InMemoryOpenItems,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_task_progress import (
    InMemoryTaskProgress,
)
from naas_abi_core.services.work.coordinators.domain.coordinators import (
    CUT,
    OFF,
    Coordinators,
)
from naas_abi_core.services.work.coordinators.domain.models import (
    ChatKey,
    CoordinatorConfig,
    CoordinatorLaunch,
    CoordinatorNotFound,
    CoordinatorSession,
    CoordinatorSettings,
    InvalidRequest,
    NewThread,
    Opener,
    OutOfScope,
    PersonsRightLost,
    Place,
    Recipe,
    ScopeProject,
    ScopeWorkspace,
    SettingsChanged,
    StartRefused,
    organisation_key,
    project_key,
    workspace_key,
)
from naas_abi_core.services.work.runs.domain.models import SessionState

pytestmark = pytest.mark.anyio

WEB = project_key(3, "ann")
API = project_key(4, "ann")
ACME = workspace_key("w1", "ann")
ORG = organisation_key("o1", "ann")
WEB_SCOPE = ScopeProject(3, "web", "acme", "w1")
API_SCOPE = ScopeProject(4, "api", "acme", "w1")
WEB_PLACE = Place(WEB, "w1", "acme", "web", (WEB_SCOPE,), organisation_id="o1")
API_PLACE = Place(API, "w1", "acme", "api", (API_SCOPE,), organisation_id="o1")
ACME_PLACE = Place(
    ACME, "w1", "acme", None, (WEB_SCOPE, API_SCOPE), organisation_id="o1"
)
ORG_PLACE = Place(
    ORG,
    None,
    "",
    None,
    (WEB_SCOPE, API_SCOPE),
    workspaces=(ScopeWorkspace("w1", "acme"),),
    organisation_id="o1",
)
ON = CoordinatorConfig(WEB, enabled=True)
IDLE_STOP = 15 * 60
FIRST = "session-5"  # the first agent session the launcher starts


class Clock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


class Parts:
    def __init__(self, *configs, sessions=(), settings=None):
        self.clock = Clock()
        self.store = InMemoryCoordinatorSettings(settings, *(configs or (ON,)))
        self.sessions = InMemoryCoordinatorSessions(*sessions)
        self.reasons = InMemoryCoordinatorReasons()
        self.places = InMemoryCoordinatorPlaces(
            WEB_PLACE, API_PLACE, ACME_PLACE, ORG_PLACE
        )
        self.models = InMemoryCoordinatorModels({("claude", "opus")})
        self.launcher = InMemoryCoordinatorLauncher(clock=self.clock)
        self.items = InMemoryOpenItems()
        self.progress = InMemoryTaskProgress()
        self.threads = InMemoryCoordinatorThreads()
        self.ids = iter(f"r{n}" for n in range(1, 100))
        self.changes = 0
        self.heard = 0

    def coordinators(self, threads: bool = True, **options) -> Coordinators:
        coordinators = Coordinators(
            self.store,
            self.sessions,
            self.reasons,
            self.places,
            self.models,
            self.launcher,
            self.items,
            lambda: next(self.ids),
            self.clock,
            settle=60.0,
            threads=self.threads if threads else None,
            progress=self.progress,
            **options,
        )
        coordinators.on_change(self._changed)
        coordinators.on_session(self._session)
        return coordinators

    def _changed(self):
        self.changes += 1

    def _session(self):
        self.heard += 1


@pytest.fixture
def parts():
    return Parts()


async def woken(coordinators, reason="a task is blocked", key=WEB, **given):
    state = await coordinators.wake(key, reason, **given)
    await coordinators.settled()
    return state


async def reported(parts, coordinators, state, session_id=FIRST, after=0.0):
    """The agent session service reports `state` for the session `after` seconds from now."""
    parts.clock.now += after
    parts.launcher.report(session_id, state)
    coordinators.sessions_changed({session_id})
    await coordinators.settled()


async def idle(parts, coordinators, session_id=FIRST, after=5.0):
    """Its agent's turn ends `after` seconds from now, and the service says so."""
    await reported(parts, coordinators, SessionState.IDLE, session_id, after)


def briefs(parts) -> list[str]:
    return [text for _, text in parts.launcher.briefs]


LIVE = CoordinatorSession(
    WEB,
    "claude",
    session_id=FIRST,
    live=True,
    run_id="r1",
    label="Coordinator · acme/web",
)


# Starting fresh


async def test_waking_a_coordinator_starts_it_fresh_in_an_agent_session_of_its_own(
    parts,
):
    coordinators = parts.coordinators()

    state = await coordinators.wake(WEB, "a task is blocked")

    assert state.starting and not state.live and state.queued == 1
    await coordinators.settled()
    [launch] = parts.launcher.launches
    assert (launch.run_id, launch.resume, launch.provider, launch.place) == (
        "r1",
        None,
        "claude",
        WEB_PLACE,
    )
    assert await parts.sessions.get(WEB) == LIVE
    state = await coordinators.state(WEB)
    assert (state.live, state.starting, state.session_id, state.label, state.error) == (
        True,
        False,
        FIRST,
        "Coordinator · acme/web",
        None,
    )
    # Its listeners hear whose agent session it is.
    assert coordinators.live_sessions() == {FIRST: LIVE}
    assert parts.heard == 1


async def test_a_fresh_coordinator_takes_what_woke_it_once_done_with_its_brief(parts):
    coordinators = parts.coordinators()

    await woken(coordinators)

    assert parts.launcher.briefs == []  # working on its brief
    await idle(parts, coordinators)
    assert parts.launcher.briefs == [(FIRST, "a task is blocked")]
    assert (await coordinators.state(WEB)).queued == 0


async def test_a_workspace_s_coordinator_starts_on_its_workspace_s_place():
    parts = Parts(CoordinatorConfig(ACME, enabled=True))
    coordinators = parts.coordinators()

    await woken(coordinators, key=ACME)

    [launch] = parts.launcher.launches
    assert (launch.place, launch.label) == (ACME_PLACE, "Coordinator · acme")


async def test_a_coordinator_runs_its_own_recipe_or_the_default_of_its_kind():
    parts = Parts(
        CoordinatorConfig(WEB, enabled=True, recipe=Recipe("codex", None, "high")),
        CoordinatorConfig(API, enabled=True),
        settings=CoordinatorSettings(project_recipe=Recipe("claude", "opus", None)),
    )
    coordinators = parts.coordinators()

    await woken(coordinators)
    await woken(coordinators, key=API)

    assert [
        (launch.provider, launch.model, launch.effort)
        for launch in parts.launcher.launches
    ] == [
        ("codex", None, "high"),
        ("claude", "opus", None),
    ]
    assert [
        (s.inherits, s.recipe.provider)
        for s in [await coordinators.state(WEB), await coordinators.state(API)]
    ] == [
        (False, "codex"),
        (True, "claude"),
    ]


# Resuming


async def test_a_coordinator_resumes_its_last_conversation(parts):
    parts.sessions = InMemoryCoordinatorSessions(
        replace(LIVE, live=False, session_id="session-1")
    )
    coordinators = parts.coordinators()
    assert (await coordinators.state(WEB)).resumes

    await woken(coordinators)

    [launch] = parts.launcher.launches
    assert launch.resume == "session-1"
    # A resumed one takes what woke it at once: its conversation has its brief.
    assert parts.launcher.briefs == [("session-1", "a task is blocked")]


async def test_a_resumed_conversation_is_the_coordinator_s_before_the_service_answers(
    parts,
):
    """Its agent may start and list its work tools before the service's answer to the resume comes back: its session
    is this coordinator's from the start, or its tool list is empty and stays so."""
    parts.sessions = InMemoryCoordinatorSessions(
        replace(LIVE, live=False, session_id="session-1")
    )
    coordinators = parts.coordinators()
    seen: list[set[str]] = []
    launch = parts.launcher.launch

    async def slow(asked):
        seen.append(set(coordinators.live_sessions()))
        return await launch(asked)

    parts.launcher.launch = slow
    await woken(coordinators)

    assert seen == [{"session-1"}]
    assert set(coordinators.live_sessions()) == {"session-1"}


@pytest.mark.parametrize("how", ["halt", "off"])
async def test_a_resume_halted_or_switched_off_before_the_service_answers_is_no_longer_the_coordinator_s(
    parts, how
):
    """A resumed session counts as its coordinator's from the start, but not once the coordinator is halted or switched
    off: its agent gets no work tools, before or after the service answers."""
    parts.sessions = InMemoryCoordinatorSessions(
        replace(LIVE, live=False, session_id="session-1")
    )
    coordinators = parts.coordinators()
    seen: list[set[str]] = []
    launch = parts.launcher.launch

    async def slow(asked):
        seen.append(set(coordinators.live_sessions()))
        if how == "halt":
            await coordinators.halt(WEB, "It stopped: its person left the workspace.")
        else:
            await coordinators.configure(replace(ON, enabled=False), by="ann")
        seen.append(set(coordinators.live_sessions()))
        return await launch(asked)

    parts.launcher.launch = slow
    await woken(coordinators)

    assert seen == [{"session-1"}, set()]
    assert coordinators.live_sessions() == {}


@pytest.mark.parametrize(
    "before",
    [
        replace(LIVE, live=False, session_id="session-1", provider="codex"),
        replace(LIVE, live=False, session_id=None),
    ],
)
async def test_a_conversation_of_another_provider_starts_fresh(parts, before):
    parts.sessions = InMemoryCoordinatorSessions(before)
    coordinators = parts.coordinators()

    await woken(coordinators)

    assert parts.launcher.launches[0].resume is None


@pytest.mark.parametrize("how", ["failed", "closed"])
async def test_a_conversation_whose_session_failed_or_was_closed_starts_fresh(
    parts, how
):
    """Its last agent session failed, or someone closed it on the agent sessions page: the service refuses to resume
    it. The coordinator forgets that conversation and starts a new one at once, which takes what woke it."""
    parts.sessions = InMemoryCoordinatorSessions(
        replace(LIVE, live=False, session_id="session-1")
    )
    if how == "failed":
        parts.launcher.report("session-1", SessionState.FAILED)
    else:
        parts.launcher.close("session-1")
    coordinators = parts.coordinators()

    await woken(coordinators)
    await coordinators.settled()

    resumed, fresh = parts.launcher.launches
    assert (resumed.resume, fresh.resume) == ("session-1", None)
    state = await coordinators.state(WEB)
    assert state.live and state.session_id == FIRST and state.error is None
    assert ("session-1", "a task is blocked") not in parts.launcher.briefs

    # Switched off and on again, it never goes back to the session that is gone.
    await coordinators.stop(WEB, "ann")
    assert not (await coordinators.state(WEB)).live
    await woken(coordinators, "again")
    assert all(launch.resume != "session-1" for launch in parts.launcher.launches[2:])


@pytest.mark.parametrize("by", ["again", "logins"])
async def test_a_coordinator_whose_agent_never_starts_says_why_and_waits_for_a_change(
    parts, by
):
    """Each of its agent sessions fails at once, in a way a retry cannot clear (no login of its person can run its
    program): the first failure ends it, its state says why, and nothing starts it again by itself, neither the
    service's reports, the sweep (before its 30-minute check), nor a wake of the work service: else each failure starts a
    fresh session at once, over and over. A change starts it again, fresh: its person adds a login, or writes to it,
    or wakes it (`again`; their message passes it too: `conversations_test`)."""
    why = "No login of yours can run this profile"
    parts.launcher.refusing = why
    coordinators = parts.coordinators()

    await woken(coordinators)
    coordinators.sessions_changed({FIRST})
    await coordinators.settled()
    for _ in range(3):
        parts.clock.now += 590  # checked again only after 30 minutes
        await coordinators.tick()
        await coordinators.settled()
    await woken(coordinators, "news of task 7")  # a wake of the work service

    assert len(parts.launcher.launches) == 1
    state = await coordinators.state(WEB)
    assert not state.live and not state.starting
    assert state.error is not None and f"{why}." in state.error
    assert state.queued == 2  # what woke it waits for its next start

    parts.launcher.refusing = None
    if by == "logins":
        coordinators.logins_changed("bob")  # another person's: nothing changes
        await coordinators.settled()
        assert len(parts.launcher.launches) == 1
        coordinators.logins_changed("ann")
        await coordinators.settled()
    else:
        await woken(coordinators, "Ann: try again", **{by: True})

    assert len(parts.launcher.launches) == 2
    assert (
        parts.launcher.launches[-1].resume is None
    )  # the failed conversation never runs again
    state = await coordinators.state(WEB)
    assert state.live and state.error is None


async def test_a_coordinator_whose_session_failed_otherwise_waits_longer_each_time(
    parts,
):
    """Its agent session failed for a reason a retry may clear: it starts again by itself, but only after a wait that
    doubles each time, and its state says when."""
    coordinators = parts.coordinators()
    await woken(coordinators)

    for wait, session in ((30, FIRST), (60, "session-6")):
        parts.launcher.report(session, SessionState.FAILED, error="The sandbox broke")
        coordinators.sessions_changed({session})
        await coordinators.settled()
        starts = len(parts.launcher.launches)
        state = await coordinators.state(WEB)
        assert not state.live
        assert state.error is not None and "The sandbox broke." in state.error
        assert f"{wait} seconds" in state.error or "1 minute" in state.error

        await woken(coordinators, "news")  # too early: it waits
        parts.clock.now += wait - 1
        await coordinators.tick()
        await coordinators.settled()
        assert len(parts.launcher.launches) == starts

        parts.clock.now += 1
        await coordinators.tick()
        await coordinators.settled()
        assert len(parts.launcher.launches) == starts + 1
        assert parts.launcher.launches[-1].resume is None


async def test_each_read_of_a_session_after_its_start_holds_the_lock(parts):
    """A read dates the state it sees: one between a prompt that goes in and its `sent_at` would date the end of that
    turn before the prompt, and nothing more goes in for a minute."""
    coordinators = parts.coordinators()
    seen, held = parts.launcher.seen, []

    async def looks(session_id):
        held.append(coordinators._runtime(ChatKey(WEB)).lock.locked())
        return await seen(session_id)

    parts.launcher.seen = looks
    await woken(coordinators)
    assert held and all(held)


async def test_a_lasting_refusal_is_checked_again_every_30_minutes(parts):
    """A change this process is not told of (logins offered in the workspace, its profile, logins in another process):
    with reasons waiting, the sweep starts it once after 30 minutes; refused again, it waits 30 minutes more."""
    parts.launcher.refusing = "Logins are not offered here"
    coordinators = parts.coordinators()
    await woken(coordinators)
    for _ in range(2):
        session = f"session-{4 + len(parts.launcher.launches)}"
        coordinators.sessions_changed({session})
        await coordinators.settled()
        starts = len(parts.launcher.launches)
        parts.clock.now += 30 * 60 - 1
        await coordinators.tick()
        await coordinators.settled()
        assert len(parts.launcher.launches) == starts
        parts.clock.now += 1
        await coordinators.tick()
        await coordinators.settled()
        assert len(parts.launcher.launches) == starts + 1
    coordinators.sessions_changed({f"session-{4 + len(parts.launcher.launches)}"})
    await coordinators.settled()
    assert "every 30 minutes" in ((await coordinators.state(WEB)).error or "")


async def test_a_session_that_starts_then_fails_waits_longer_each_time_on_the_runs_launcher(
    parts,
):
    """On the real launcher, a new session reports `starting` first: that is no start yet. Each one that then fails
    waits twice as long as the one before (30 s, 60 s, 120 s), never 30 s again and again."""
    from naas_abi_core.services.work.coordinators.adapters.secondary.runs_coordinator_launcher import (
        RunsCoordinatorLauncher,
    )
    from naas_abi_core.services.work.runs.adapters.secondary.in_memory_runs import (
        InMemoryRuns,
    )

    runs = InMemoryRuns()
    runs.start_state = SessionState.STARTING
    parts.launcher = RunsCoordinatorLauncher(runs, parts.clock)
    coordinators = parts.coordinators()
    await woken(coordinators)
    await coordinators.settled()

    for wait in (30, 60, 120):
        session = list(runs.sessions)[-1]
        assert runs.sessions[session].state is SessionState.STARTING
        coordinators.sessions_changed({session})  # the service reports it starting
        await coordinators.settled()
        runs.fail_session(session, "The sandbox broke")
        coordinators.sessions_changed({session})
        await coordinators.settled()
        starts = len(runs.started)

        await woken(coordinators, "news")  # too early: it waits
        parts.clock.now += wait - 1
        await coordinators.tick()
        await coordinators.settled()
        assert len(runs.started) == starts, wait

        parts.clock.now += 1
        await coordinators.tick()
        await coordinators.settled()
        assert len(runs.started) == starts + 1, wait


async def test_a_conversation_gone_with_no_reason_waiting_sleeps_and_is_not_refused(
    parts,
):
    """Its session is closed and nothing waits for it (the reason was taken already): no new conversation starts, and
    the panel shows it asleep, not refused with a promise of a start that never comes. Its next wake starts fresh."""
    parts.sessions = InMemoryCoordinatorSessions(
        replace(LIVE, live=False, session_id="session-1")
    )
    parts.launcher.close("session-1")
    coordinators = parts.coordinators()

    async def nothing(key, thread=None):
        return []

    pending = parts.reasons.pending
    parts.reasons.pending = nothing
    await woken(coordinators)
    parts.reasons.pending = pending

    assert [launch.resume for launch in parts.launcher.launches] == ["session-1"]
    state = await coordinators.state(WEB)
    assert not state.live and state.error is None

    await woken(coordinators, "again")
    assert parts.launcher.launches[-1].resume is None
    assert (await coordinators.state(WEB)).live


async def test_it_resumes_after_it_stopped(parts):
    coordinators = parts.coordinators()
    await woken(coordinators)
    await idle(parts, coordinators)
    await idle(parts, coordinators)
    parts.clock.now += IDLE_STOP
    await coordinators.tick()
    assert (
        await parts.sessions.get(WEB)
    ).session_id == FIRST  # kept, for the next start to resume

    await woken(coordinators, "a second wait")

    assert parts.launcher.launches[1].resume == FIRST
    assert parts.launcher.briefs[-1] == (FIRST, "a second wait")


# Waking a live one


async def test_waking_a_live_idle_coordinator_sends_the_reason(parts):
    coordinators = parts.coordinators()
    await woken(coordinators)
    await idle(parts, coordinators)

    await idle(parts, coordinators)  # done with the first
    await woken(coordinators, "and another")

    assert len(parts.launcher.launches) == 1
    assert briefs(parts) == ["a task is blocked", "and another"]


async def test_reasons_queue_while_it_works_and_go_in_one_at_a_time(parts):
    coordinators = parts.coordinators()
    await woken(coordinators, "first")
    await woken(coordinators, "second")
    await woken(coordinators, "third")
    assert len(parts.launcher.launches) == 1  # one start at a time
    assert parts.launcher.briefs == []  # working on its brief
    assert (await coordinators.state(WEB)).queued == 3

    await idle(parts, coordinators)
    assert briefs(parts) == ["first"]
    coordinators.sessions_changed({FIRST})  # still working on it
    await coordinators.settled()
    assert len(parts.launcher.briefs) == 1

    await idle(parts, coordinators)
    await idle(parts, coordinators)
    assert briefs(parts) == ["first", "second", "third"]


async def test_every_state_counts_what_waits_to_go_in_from_one_read(parts):
    coordinators = parts.coordinators()
    await woken(coordinators, "first")
    await woken(coordinators, "second")
    read = []
    pending, counts = parts.reasons.pending, parts.reasons.counts

    async def pending_read(key, thread=None):
        read.append("pending")
        return await pending(key, thread)

    async def counts_read():
        read.append("counts")
        return await counts()

    parts.reasons.pending, parts.reasons.counts = pending_read, counts_read

    states = {
        state.key: state.queued for state in await coordinators.states(person="ann")
    }

    assert states[WEB] == 2 and sum(states.values()) == 2
    assert read == ["counts"], "one read, not one per coordinator"


async def test_every_state_reads_the_places_once_for_every_person(parts):
    """Routing reads every state on each change: one read of the places for every person's coordinators, never one
    per coordinator. A coordinator whose project is gone is left out."""
    coordinators = parts.coordinators()
    for person in ("ann", "bob", "cy"):
        for key in (WEB, ACME, ORG):
            await coordinators.configure(
                CoordinatorConfig(key.of(person), enabled=True), by=person
            )
    gone = project_key(99, "ann")
    parts.store._configs[gone] = CoordinatorConfig(gone, enabled=True, version=1)
    read = []
    places, place = parts.places.places, parts.places.place

    async def places_read(person):
        read.append("places")
        return await places(person)

    async def place_read(key):
        read.append("place")
        return await place(key)

    parts.places.places, parts.places.place = places_read, place_read

    states = await coordinators.every_state()

    assert read == ["places"]
    assert {s.key for s in states} == {
        key.of(person) for person in ("ann", "bob", "cy") for key in (WEB, ACME, ORG)
    }
    assert all(s.enabled for s in states)


async def test_reasons_wait_while_it_waits_at_a_request(parts):
    coordinators = parts.coordinators()
    await woken(coordinators)

    await reported(parts, coordinators, SessionState.WAITING)

    assert parts.launcher.briefs == []
    assert (await coordinators.state(WEB)).queued == 1


async def test_a_report_that_missed_its_turn_lets_the_next_reason_in_after_a_while(
    parts,
):
    coordinators = parts.coordinators()
    await woken(coordinators)
    await idle(parts, coordinators)
    # Its turn ended before the service reported it working: idle since before the reason went in.
    parts.launcher.report(FIRST, SessionState.IDLE, since=0.0)
    await woken(coordinators, "second")
    assert len(parts.launcher.briefs) == 1

    parts.clock.now += 61
    await coordinators.tick()

    assert briefs(parts) == ["a task is blocked", "second"]


async def test_a_reason_the_service_didn_t_take_is_tried_again(parts):
    coordinators = parts.coordinators()
    await woken(coordinators)
    parts.launcher.answers = False
    await idle(parts, coordinators)
    assert (await coordinators.state(WEB)).queued == 1

    parts.launcher.answers = True
    await coordinators.tick()

    assert briefs(parts) == ["a task is blocked"]


async def test_a_reason_a_session_waiting_at_a_request_took_nothing_of_stays_queued(
    parts,
):
    coordinators = parts.coordinators()
    await woken(coordinators)
    parts.launcher.sends = False
    await idle(parts, coordinators)
    assert (await coordinators.state(WEB)).queued == 1

    parts.launcher.sends = True
    await coordinators.tick()

    assert briefs(parts) == ["a task is blocked"]


async def test_an_empty_or_huge_reason_is_refused(parts):
    coordinators = parts.coordinators()

    with pytest.raises(InvalidRequest):
        await coordinators.wake(WEB, "  ")
    with pytest.raises(InvalidRequest):
        await coordinators.wake(WEB, "x" * 9_000)
    assert parts.launcher.launches == []


# Sleeping


async def test_it_stops_once_idle_for_the_idle_stop(parts):
    coordinators = parts.coordinators()
    await woken(coordinators)
    await idle(parts, coordinators)
    await idle(parts, coordinators, after=60)

    parts.clock.now += IDLE_STOP - 1
    await coordinators.tick()
    assert parts.launcher.stops == []

    parts.clock.now += 1
    await coordinators.tick()
    assert parts.launcher.stops == [FIRST]
    assert await parts.sessions.get(WEB) == replace(LIVE, live=False)
    assert coordinators.live_sessions() == {}


async def test_it_follows_the_idle_stop_setting():
    parts = Parts(settings=CoordinatorSettings(idle_stop_minutes=1))
    coordinators = parts.coordinators()
    await woken(coordinators)
    await idle(parts, coordinators)
    await idle(parts, coordinators)

    parts.clock.now += 60
    await coordinators.tick()

    assert len(parts.launcher.stops) == 1


async def test_a_coordinator_with_an_open_item_never_stops_for_being_idle(parts):
    coordinators = parts.coordinators()
    await woken(coordinators)
    await idle(parts, coordinators)
    await idle(parts, coordinators)  # done with what woke it
    parts.items.counts[WEB] = 1

    parts.clock.now += IDLE_STOP * 3
    await coordinators.tick()
    assert parts.launcher.stops == []

    # Once its last item is settled, it has the whole idle stop again.
    parts.items.counts[WEB] = 0
    parts.clock.now += IDLE_STOP - 1
    await coordinators.tick()
    assert parts.launcher.stops == []
    parts.clock.now += 1
    await coordinators.tick()
    assert len(parts.launcher.stops) == 1


@pytest.mark.parametrize("state", [SessionState.RUNNING, SessionState.WAITING])
async def test_a_working_or_waiting_coordinator_never_stops(parts, state):
    coordinators = parts.coordinators()
    await woken(coordinators)
    await idle(parts, coordinators)
    parts.launcher.report(FIRST, state)

    parts.clock.now += IDLE_STOP * 3
    await coordinators.tick()

    assert parts.launcher.stops == []


async def test_switching_it_off_stops_it_and_drops_what_woke_it(parts):
    coordinators = parts.coordinators()
    await woken(coordinators, "first")
    await woken(coordinators, "second")

    state = await coordinators.configure(replace(ON, enabled=False), by="ann")

    assert parts.launcher.stops == [FIRST]
    assert (state.enabled, state.live, state.queued) == (False, False, 0)
    with pytest.raises(StartRefused, match="off"):
        await coordinators.wake(WEB, "third")
    assert (await coordinators.state(WEB)).error == OFF


async def test_a_halted_coordinator_stops_and_nothing_wakes_it_until_its_person_switches_it_again(
    parts,
):
    coordinators = parts.coordinators()
    await woken(coordinators, "first")
    await woken(coordinators, "second")  # working on its brief: queued

    assert await coordinators.halt(WEB, "It stopped: its person left the workspace.")
    await coordinators.tick()

    assert parts.launcher.stops == [FIRST]
    state = await coordinators.state(WEB)
    assert (state.enabled, state.live) == (True, False)
    assert state.error == "It stopped: its person left the workspace."
    assert coordinators.halted(WEB) == "It stopped: its person left the workspace."
    # What woke it waits.
    assert state.queued == 2
    with pytest.raises(StartRefused, match="left the workspace"):
        await coordinators.wake(WEB, "third")
    assert len(parts.launcher.launches) == 1
    assert not await coordinators.halt(
        WEB, "It stopped: its person left the workspace."
    )

    # Switched again by its person: the halt no longer stands.
    await coordinators.configure(ON, by="ann")
    assert coordinators.halted(WEB) is None
    await woken(coordinators, "fourth")
    assert len(parts.launcher.launches) == 2


async def test_a_halt_found_before_its_person_switched_it_again_halts_nothing(parts):
    coordinators = parts.coordinators()
    await coordinators.configure(ON, by="ann")
    (read,) = await coordinators.switched_on_configs()
    await coordinators.configure(ON, by="ann")  # switched again: a newer config

    assert not await coordinators.halt(WEB, "It stopped: stale.", read)
    assert coordinators.halted(WEB) is None
    (now,) = await coordinators.switched_on_configs()
    assert await coordinators.halt(WEB, "It stopped: current.", now)
    assert coordinators.halted(WEB) == "It stopped: current."


async def test_an_adoption_starts_no_halted_coordinator_again():
    launching = replace(LIVE, live=False, launching=True)
    parts = Parts(sessions=(launching,))
    coordinators = parts.coordinators()
    await coordinators.halt(WEB, "It stopped: its person was suspended.")

    await coordinators.adopt()
    await coordinators.settled()

    assert parts.launcher.launches == []
    state = await coordinators.state(WEB)
    assert (state.live, state.starting) == (False, False)
    assert state.error == "It stopped: its person was suspended."


async def test_the_owner_s_stop_stops_it_until_the_next_wake_which_resumes_it(parts):
    coordinators = parts.coordinators()
    await woken(coordinators)

    state = await coordinators.stop(WEB, "ann")
    await coordinators.tick()  # stopped on purpose: no look starts it again

    assert parts.launcher.stops == [FIRST]
    assert (state.enabled, state.live, state.starting) == (True, False, False)
    assert len(parts.launcher.launches) == 1
    await woken(coordinators, "a second wait")
    assert parts.launcher.launches[1].resume == FIRST


async def test_the_owner_s_stop_keeps_what_has_not_gone_in_for_the_next_start(parts):
    coordinators = parts.coordinators()
    await woken(coordinators, "first")
    await woken(coordinators, "second")  # its brief hasn't gone in yet: both wait

    await coordinators.stop(WEB, "ann")

    assert (await coordinators.state(WEB)).queued == 2


async def test_the_owner_s_stop_is_refused_while_it_starts_and_changes_nothing_when_it_sleeps(
    parts,
):
    coordinators = parts.coordinators()
    assert not (
        await coordinators.stop(WEB, "ann")
    ).live  # never started: nothing to stop
    await coordinators.wake(WEB, "first")

    with pytest.raises(StartRefused, match="is starting: stop it once it runs"):
        await coordinators.stop(WEB, "ann")
    await coordinators.settled()
    with pytest.raises(CoordinatorNotFound):
        await coordinators.stop(project_key(99, "ann"), "ann")
    assert parts.launcher.stops == []


async def test_another_person_s_stop_is_refused_and_changes_nothing(parts):
    coordinators = parts.coordinators()
    await coordinators.wake(WEB, "first")
    await coordinators.settled()

    with pytest.raises(OutOfScope, match="Only its person stops a coordinator"):
        await coordinators.stop(WEB, "bob")
    assert (await coordinators.state(WEB)).live and parts.launcher.stops == []
    await coordinators.close()


async def test_the_owner_s_stop_the_service_does_not_answer_says_so_in_its_state(parts):
    coordinators = parts.coordinators()
    await woken(coordinators)
    parts.launcher.answers = False

    with pytest.raises(StartRefused, match="did not answer"):
        await coordinators.stop(WEB, "ann")

    state = await coordinators.state(WEB)
    assert (state.live, state.error) == (
        False,
        "The agent session service did not answer.",
    )
    assert state.stop_unanswered and not state.failed_to_start, (
        "no failed start: what it holds stays with it"
    )

    parts.launcher.answers = True
    await woken(coordinators, "again")
    state = await coordinators.state(WEB)
    assert (state.live, state.error, state.stop_unanswered) == (True, None, False), (
        "a start that goes through clears it"
    )


async def test_a_start_that_fails_after_an_unanswered_stop_is_a_failed_start(parts):
    coordinators = parts.coordinators()
    await woken(coordinators)
    parts.launcher.answers = False
    with pytest.raises(StartRefused):
        await coordinators.stop(WEB, "ann")
    parts.launcher.answers = True
    parts.launcher.failure = "no sandbox is free"

    await coordinators.wake(WEB, "again")
    await coordinators.settled()

    state = await coordinators.state(WEB)
    assert (state.error, state.stop_unanswered, state.failed_to_start) == (
        "no sandbox is free",
        False,
        True,
    )


async def test_switched_off_while_it_starts_it_stops_once_started(parts):
    coordinators = parts.coordinators()
    await coordinators.wake(WEB, "first")

    await coordinators.configure(replace(ON, enabled=False), by="ann")
    await coordinators.settled()

    assert len(parts.launcher.launches) == 1
    assert parts.launcher.stops == [FIRST]
    assert not (await coordinators.state(WEB)).live


# Failures


async def test_a_failed_start_says_why_and_keeps_what_woke_it(parts):
    before = replace(LIVE, live=False, session_id="session-1")
    parts.sessions = InMemoryCoordinatorSessions(before)
    coordinators = parts.coordinators()
    parts.launcher.failure = "no sandbox is free"

    await woken(coordinators)

    state = await coordinators.state(WEB)
    assert (state.live, state.starting, state.error, state.queued) == (
        False,
        False,
        "no sandbox is free",
        1,
    )
    # Back to its last conversation, which the next start resumes.
    assert await parts.sessions.get(WEB) == before

    # A wake of the work service waits after a failed start, then starts it.
    await woken(coordinators, "second")
    assert len(parts.launcher.launches) == 1
    parts.clock.now += 30
    await woken(coordinators, "third")

    assert parts.launcher.launches[1].resume == "session-1"
    assert briefs(parts) == ["a task is blocked"]  # one at a time, oldest first
    assert (await coordinators.state(WEB)).error is None


async def test_a_service_that_doesn_t_answer_fails_the_start(parts):
    parts.launcher.answers = False
    coordinators = parts.coordinators()

    await woken(coordinators)

    assert (
        await coordinators.state(WEB)
    ).error == "The agent session service did not answer."
    assert not (await parts.sessions.get(WEB)).launching


@pytest.mark.parametrize("state", [SessionState.CLOSED, SessionState.FAILED, None])
async def test_a_session_that_ended_ends_it(parts, state):
    coordinators = parts.coordinators()
    await woken(coordinators)
    await idle(parts, coordinators)  # what woke it went in: nothing waits

    if state is None:
        del parts.launcher.states[FIRST]  # the service doesn't know it any more
        coordinators.sessions_changed({FIRST})
        await coordinators.settled()
    else:
        await reported(parts, coordinators, state)
    await coordinators.tick()

    assert not (await coordinators.state(WEB)).live
    assert coordinators.live_sessions() == {}
    assert len(parts.launcher.launches) == 1  # the next wake starts it


async def test_a_session_that_ended_with_reasons_waiting_starts_again_and_takes_them(
    parts,
):
    coordinators = parts.coordinators()
    await woken(coordinators, "first")

    await reported(
        parts, coordinators, SessionState.CLOSED
    )  # it ended while working on its brief

    [_, again] = parts.launcher.launches
    assert again.resume == FIRST  # resumed as usual
    assert parts.launcher.briefs == [(FIRST, "first")]
    assert (await coordinators.state(WEB)).queued == 0


async def test_a_start_again_that_fails_is_tried_again_after_its_wait(parts):
    coordinators = parts.coordinators()
    await woken(coordinators, "first")
    parts.launcher.failure = "no sandbox is free"

    await reported(parts, coordinators, SessionState.CLOSED)
    await coordinators.tick()
    await coordinators.settled()

    assert len(parts.launcher.launches) == 2
    state = await coordinators.state(WEB)
    assert (state.live, state.error, state.queued) == (
        False,
        "It couldn't start: no sandbox is free. It tries again in 30 seconds, or when you write to it or wake it.",
        1,
    )
    assert state.failed_to_start

    parts.clock.now += 30
    await coordinators.tick()
    await coordinators.settled()
    state = await coordinators.state(WEB)
    assert (state.live, state.error, state.queued) == (True, None, 0)


# Refusals


async def test_an_off_coordinator_is_refused():
    parts = Parts(CoordinatorConfig(WEB))
    coordinators = parts.coordinators()

    with pytest.raises(StartRefused, match="off"):
        await coordinators.wake(WEB, "x")
    assert (await coordinators.state(WEB)).queued == 0


async def test_an_unknown_project_is_not_found(parts):
    coordinators = parts.coordinators()

    with pytest.raises(CoordinatorNotFound):
        await coordinators.wake(project_key(99, "ann"), "x")
    with pytest.raises(CoordinatorNotFound):
        await coordinators.configure(
            CoordinatorConfig(workspace_key("w9", "ann"), enabled=True), by="ann"
        )


# Settings


async def test_a_bad_recipe_is_refused(parts):
    coordinators = parts.coordinators()

    with pytest.raises(InvalidRequest):
        await coordinators.configure(replace(ON, recipe=Recipe("gemini")), by="ann")
    with pytest.raises(InvalidRequest):
        await coordinators.configure(
            replace(ON, recipe=Recipe("claude", "opus", "extreme")), by="ann"
        )
    # Checked against the workspace's offer, which has no sonnet.
    with pytest.raises(InvalidRequest):
        await coordinators.configure(
            CoordinatorConfig(API, enabled=True, recipe=Recipe("claude", "sonnet")),
            by="ann",
        )
    with pytest.raises(InvalidRequest):
        await coordinators.configure_settings(
            CoordinatorSettings(workspace_recipe=Recipe("claude", None, "extreme"))
        )


async def test_a_recipe_comes_back_as_the_work_service_keeps_it(parts):
    coordinators = parts.coordinators()

    state = await coordinators.configure(
        replace(ON, recipe=Recipe(" claude ", "opus", "")), by="ann"
    )

    assert (state.recipe, state.inherits) == (Recipe("claude", "opus", None), False)


async def test_global_settings_are_kept(parts):
    coordinators = parts.coordinators()
    wanted = CoordinatorSettings(
        Recipe("codex"),
        Recipe("claude", "opus"),
        wait_timeout_minutes=5,
        idle_stop_minutes=30,
    )

    assert await coordinators.configure_settings(wanted) == wanted
    assert await coordinators.settings() == wanted


async def test_settings_read_before_another_save_are_refused():
    parts = Parts()
    coordinators = parts.coordinators()
    await coordinators.configure_settings(CoordinatorSettings(quiet_minutes=5))
    read = await coordinators.settings()
    await coordinators.configure_settings(replace(read, quiet_minutes=7))

    with pytest.raises(SettingsChanged):
        await coordinators.configure_settings(replace(read, quiet_minutes=9))

    assert (await coordinators.settings()).quiet_minutes == 7
    await coordinators.close()


async def test_a_switch_read_before_another_save_is_refused():
    parts = Parts()
    coordinators = parts.coordinators()
    await coordinators.configure(CoordinatorConfig(WEB, enabled=False), by="ann")
    read = await parts.store.config(WEB)
    await coordinators.configure(replace(read, recipe=Recipe("codex")), by="ann")

    with pytest.raises(SettingsChanged):
        await coordinators.configure(replace(read, recipe=Recipe("claude")), by="ann")

    assert (await parts.store.config(WEB)).recipe == Recipe("codex")
    await coordinators.close()


@pytest.mark.parametrize("minutes", [0, -1, 24 * 60 + 1, 1.5, True])
async def test_minutes_must_be_whole_and_sensible(parts, minutes):
    coordinators = parts.coordinators()

    with pytest.raises(InvalidRequest):
        await coordinators.configure_settings(
            CoordinatorSettings(idle_stop_minutes=minutes)
        )
    with pytest.raises(InvalidRequest):
        await coordinators.configure_settings(
            CoordinatorSettings(wait_timeout_minutes=minutes)
        )
    if minutes != 0:
        with pytest.raises(InvalidRequest):
            await coordinators.configure_settings(
                CoordinatorSettings(quiet_minutes=minutes)
            )


@pytest.mark.parametrize("cap", [0, 51, 2.5, False])
async def test_open_threads_per_coordinator_is_a_sensible_whole_number(parts, cap):
    coordinators = parts.coordinators()

    with pytest.raises(InvalidRequest):
        await coordinators.configure_settings(CoordinatorSettings(max_open_threads=cap))


async def test_a_quiet_time_of_0_turns_the_quiet_wakes_off(parts):
    coordinators = parts.coordinators()

    assert (
        await coordinators.configure_settings(CoordinatorSettings(quiet_minutes=0))
    ).quiet_minutes == 0
    assert (
        await coordinators.configure_settings(
            CoordinatorSettings(quiet_minutes=24 * 60)
        )
    ).quiet_minutes == 24 * 60


async def test_every_coordinator_is_listed_the_organisation_first_then_workspaces(
    parts,
):
    coordinators = parts.coordinators()

    states = await coordinators.states(person="ann")

    assert [s.key for s in states] == [ORG, ACME, WEB, API]
    assert [s.enabled for s in states] == [False, False, True, False]
    assert states[0].label == "Organisation coordinator"


# The organisation coordinator

ORG_ON = CoordinatorConfig(ORG, enabled=True)


async def test_the_organisation_coordinator_is_off_until_switched_on(parts):
    coordinators = parts.coordinators()

    assert (await coordinators.state(ORG)).enabled is False
    with pytest.raises(StartRefused, match="off"):
        await coordinators.wake(ORG, "From the owner: hello")
    state = await coordinators.configure(ORG_ON, by="ann")
    assert (state.enabled, state.label) == (True, "Organisation coordinator")
    assert coordinators.organisation("ann") == ORG
    with pytest.raises(CoordinatorNotFound):
        await coordinators.configure(
            CoordinatorConfig(organisation_key("o2", "ann"), enabled=True), by="ann"
        )


async def test_the_organisation_coordinator_starts_fresh_naming_the_coordinators_on():
    parts = Parts(ON, ORG_ON)
    coordinators = parts.coordinators()

    await woken(coordinators, "From the owner: hello", key=ORG)

    [launch] = parts.launcher.launches
    assert (launch.resume, launch.place, launch.place.workspace_id, launch.label) == (
        None,
        ORG_PLACE,
        None,
        "Organisation coordinator",
    )
    assert launch.on == (("acme", "web"),)
    session = await parts.sessions.get(ORG)
    assert (session.label, session.live, session.session_id) == (
        "Organisation coordinator",
        True,
        FIRST,
    )
    assert coordinators.live_sessions() == {FIRST: session}


async def test_the_organisation_coordinator_runs_its_own_recipe_or_the_organisation_default():
    parts = Parts(
        ORG_ON,
        settings=CoordinatorSettings(
            organisation_recipe=Recipe("claude", "opus", None)
        ),
    )
    coordinators = parts.coordinators()

    await woken(coordinators, key=ORG)
    assert (
        parts.launcher.launches[0].model,
        (await coordinators.state(ORG)).inherits,
    ) == ("opus", True)

    await coordinators.configure(replace(ORG_ON, enabled=False), by="ann")
    await coordinators.configure(replace(ORG_ON, recipe=Recipe("codex")), by="ann")
    await woken(coordinators, key=ORG)
    assert parts.launcher.launches[1].provider == "codex"


async def test_the_organisation_default_recipe_is_checked_as_the_others_are(parts):
    coordinators = parts.coordinators()

    saved = await coordinators.configure_settings(
        CoordinatorSettings(organisation_recipe=Recipe("claude", "opus"))
    )
    assert saved.organisation_recipe == Recipe("claude", "opus")
    with pytest.raises(InvalidRequest):
        await coordinators.configure_settings(
            CoordinatorSettings(organisation_recipe=Recipe("claude", "no-such-model"))
        )


async def test_the_organisation_coordinator_stops_after_the_idle_stop_and_resumes_its_conversation():
    parts = Parts(ORG_ON)
    coordinators = parts.coordinators()
    await woken(coordinators, key=ORG)
    await idle(parts, coordinators)
    await idle(parts, coordinators)

    parts.clock.now += IDLE_STOP
    await coordinators.tick()
    assert parts.launcher.stops == [FIRST]
    assert (await parts.sessions.get(ORG)).session_id == FIRST

    await woken(coordinators, "From the Master: look at api", key=ORG)
    assert (parts.launcher.launches[1].resume, parts.launcher.launches[1].on) == (
        FIRST,
        (),
    )
    assert parts.launcher.briefs[-1] == (FIRST, "From the Master: look at api")


# One at a time, and restarts


async def test_one_start_at_a_time(parts):
    coordinators = parts.coordinators()

    await coordinators.wake(WEB, "first")
    await coordinators.wake(WEB, "second")
    await coordinators.settled()
    await coordinators.wake(WEB, "third")
    await coordinators.settled()

    assert len(parts.launcher.launches) == 1


async def test_a_live_coordinator_is_adopted_after_a_restart(parts):
    coordinators = parts.coordinators()
    await woken(coordinators)
    await coordinators.close()

    again = parts.coordinators()
    await again.adopt()

    assert again.live_sessions() == {FIRST: LIVE}
    await idle(parts, again)
    assert briefs(parts) == ["a task is blocked"]  # its queue outlived the restart
    await woken(again, "second")
    assert len(parts.launcher.launches) == 1


LAUNCHING = CoordinatorSession(
    WEB, "claude", run_id="r7", launching=True, label="Coordinator · acme/web"
)


async def test_a_start_a_restart_cut_is_asked_again_with_its_run_id_and_gets_its_session(
    parts,
):
    # The first ask went through before the restart: the service started its session.
    first = await parts.launcher.launch(CoordinatorLaunch("r7", WEB_PLACE, "claude"))
    parts.launcher.launches.clear()
    parts.sessions = InMemoryCoordinatorSessions(LAUNCHING)
    coordinators = parts.coordinators()

    await coordinators.adopt()
    assert (await coordinators.state(WEB)).starting
    await coordinators.settled()

    [launch] = parts.launcher.launches
    assert launch.run_id == "r7"
    state = await coordinators.state(WEB)
    assert (state.live, state.starting, state.session_id) == (
        True,
        False,
        first.session_id,
    )
    assert len(parts.launcher.states) == 1, "no second session"
    await coordinators.close()


async def test_a_start_a_restart_cut_before_it_was_asked_starts_it_on_its_run_id(parts):
    parts.sessions = InMemoryCoordinatorSessions(LAUNCHING)
    coordinators = parts.coordinators()

    await coordinators.adopt()
    await coordinators.settled()

    [launch] = parts.launcher.launches
    assert (launch.run_id, launch.resume) == ("r7", None)
    assert (await coordinators.state(WEB)).live
    await coordinators.close()


async def test_a_resume_a_restart_cut_resumes_the_same_session(parts):
    parts.sessions = InMemoryCoordinatorSessions(
        replace(LAUNCHING, session_id="session-1", resume=True)
    )
    coordinators = parts.coordinators()

    await coordinators.adopt()
    await coordinators.settled()

    [launch] = parts.launcher.launches
    assert (launch.run_id, launch.resume) == ("r7", "session-1")
    state = await coordinators.state(WEB)
    assert (state.live, state.session_id) == (True, "session-1")
    await coordinators.close()


async def test_a_start_a_restart_cut_whose_place_is_gone_is_no_longer_starting(parts):
    parts.sessions = InMemoryCoordinatorSessions(LAUNCHING)
    coordinators = parts.coordinators()
    del parts.places.places_by_key[WEB.scope]

    await coordinators.adopt()
    await coordinators.settled()
    parts.places.places_by_key[WEB.scope] = WEB_PLACE

    state = await coordinators.state(WEB)
    assert (state.live, state.starting, state.error) == (False, False, CUT)
    assert parts.launcher.launches == []
    await woken(coordinators)
    assert len(parts.launcher.launches) == 1


async def test_the_loop_looks_every_so_often(parts):
    coordinators = parts.coordinators(every=0.01)
    await woken(coordinators)
    await idle(parts, coordinators)
    await idle(parts, coordinators)
    parts.clock.now += IDLE_STOP

    await coordinators.start()
    for _ in range(100):
        if parts.launcher.stops:
            break
        await asyncio.sleep(0.01)
    await coordinators.close()

    assert len(parts.launcher.stops) == 1


async def test_a_start_a_restart_cut_that_was_switched_off_is_stopped_once_started(
    parts,
):
    parts.sessions = InMemoryCoordinatorSessions(LAUNCHING)
    coordinators = parts.coordinators()
    await coordinators.adopt()
    await coordinators.configure(replace(ON, enabled=False), by="ann")

    await coordinators.settled()

    assert parts.launcher.stops == [FIRST]
    state = await coordinators.state(WEB)
    assert (state.live, state.starting) == (False, False)
    await coordinators.close()


async def test_a_fresh_start_stopped_at_a_request_takes_its_brief_before_any_reason(
    parts,
):
    parts.launcher.waiting = True
    coordinators = parts.coordinators()
    await woken(coordinators, "first")  # it waits at a request first

    # Answered: idle a moment, before its brief goes in.
    await idle(parts, coordinators, after=30)
    assert parts.launcher.briefs == []
    await reported(parts, coordinators, SessionState.RUNNING)  # its brief
    assert parts.launcher.briefs == []

    await idle(parts, coordinators)
    assert parts.launcher.briefs == [(FIRST, "first")]


async def test_a_request_answered_whose_brief_never_shows_lets_reasons_in_after_a_while(
    parts,
):
    parts.launcher.waiting = True
    coordinators = parts.coordinators()
    await woken(coordinators, "first")
    await idle(parts, coordinators)
    assert parts.launcher.briefs == []

    parts.clock.now += 61
    await coordinators.tick()

    assert parts.launcher.briefs == [(FIRST, "first")]


async def test_a_request_never_answered_holds_every_reason(parts):
    parts.launcher.waiting = True
    coordinators = parts.coordinators()
    await woken(coordinators, "first")

    parts.clock.now += IDLE_STOP * 2
    await coordinators.tick()

    assert parts.launcher.briefs == [] and parts.launcher.stops == []
    assert (await coordinators.state(WEB)).queued == 1


async def test_a_refusal_goes_once_its_cause_is_fixed():
    parts = Parts(CoordinatorConfig(WEB))
    coordinators = parts.coordinators()
    with pytest.raises(StartRefused):
        await coordinators.wake(WEB, "x")

    assert (await coordinators.configure(ON, by="ann")).error is None


async def test_settings_changed_clear_a_failed_start(parts):
    coordinators = parts.coordinators()
    parts.launcher.failure = "no sandbox is free"
    await woken(coordinators)
    assert (await coordinators.state(WEB)).error == "no sandbox is free"

    await coordinators.configure_settings(
        CoordinatorSettings(project_recipe=Recipe("codex"))
    )

    assert (await coordinators.state(WEB)).error is None


async def test_a_coordinator_whose_project_is_gone_can_still_be_switched_off(parts):
    coordinators = parts.coordinators()
    await woken(coordinators)
    del parts.places.places_by_key[WEB.scope]

    with pytest.raises(CoordinatorNotFound):
        await coordinators.configure(replace(ON, enabled=False), by="ann")

    assert parts.launcher.stops == [FIRST]
    assert await parts.reasons.pending(WEB) == []


async def test_a_coordinator_whose_project_is_gone_stops_on_the_next_look(parts):
    coordinators = parts.coordinators()
    await woken(coordinators)
    del parts.places.places_by_key[WEB.scope]

    await coordinators.tick()

    assert parts.launcher.stops == [FIRST]
    assert coordinators.live_sessions() == {}


# Escalations through the organisation coordinator

ACME_ON = CoordinatorConfig(ACME, enabled=True)


@pytest.mark.parametrize(
    ("configs", "organisation_on"), [((ON, ORG_ON), True), ((ON,), False)]
)
async def test_a_fresh_project_s_or_workspace_s_coordinator_is_told_whether_the_organisation_s_is_on(
    configs, organisation_on
):
    parts = Parts(*configs, ACME_ON)
    coordinators = parts.coordinators()

    await woken(coordinators)
    await woken(coordinators, key=ACME)

    assert [
        (launch.place.key, launch.organisation_on) for launch in parts.launcher.launches
    ] == [
        (WEB, organisation_on),
        (ACME, organisation_on),
    ]


@pytest.mark.parametrize("threads", [True, False])
async def test_a_coordinator_is_told_whether_coordinator_threads_run(threads):
    """Only a coordinator whose service runs threads is briefed to open threads and link tasks."""
    parts = Parts(ON)
    coordinators = parts.coordinators(threads=threads)

    await woken(coordinators)

    assert [launch.threads for launch in parts.launcher.launches] == [threads]


async def test_a_resumed_coordinator_and_the_organisation_s_itself_are_not_told_of_the_organisation_s():
    parts = Parts(
        ON, ORG_ON, sessions=[replace(LIVE, live=False, session_id="session-1")]
    )
    coordinators = parts.coordinators()

    await woken(coordinators)
    await woken(coordinators, key=ORG)

    assert [
        (launch.place.key, launch.resume, launch.organisation_on)
        for launch in parts.launcher.launches
    ] == [
        (WEB, "session-1", False),
        (ORG, None, False),
    ]


# What goes in first: messages, then tasks closest to Done, then the rest


async def queue_one_of_each(coordinators, parts, thread=None):
    """A proposal, a reason about task 45 in Ready, a message and one about task 44 in Review, queued while it works."""
    parts.progress.put(44, "review")
    parts.progress.put(45, "ready")
    if thread is None:
        await coordinators.wake(WEB, "A proposal to settle")
        await coordinators.wake(WEB, "Task 45 waits", task_id=45)
        await coordinators.wake(WEB, "From the owner: hello", message=True)
        await coordinators.wake(WEB, "Task 44 waits", task_id=44)
    else:
        await coordinators.wake_thread(WEB, thread, "A proposal to settle")
        await coordinators.wake_thread(WEB, thread, "Task 45 waits", task_id=45)
        await coordinators.wake_thread(
            WEB, thread, "From the owner: hello", message=True
        )
        await coordinators.wake_thread(WEB, thread, "Task 44 waits", task_id=44)
    await coordinators.settled()


async def test_a_message_goes_in_first_then_tasks_closest_to_done_then_the_rest(parts):
    coordinators = parts.coordinators()
    await queue_one_of_each(coordinators, parts)

    for _ in range(4):
        await idle(parts, coordinators)

    assert briefs(parts) == [
        "From the owner: hello",
        "Task 44 waits",
        "Task 45 waits",
        "A proposal to settle",
    ]


async def test_a_thread_s_agent_gets_them_in_the_same_order(parts):
    coordinators = parts.coordinators()
    at = datetime(2026, 11, 18, 9, 0, tzinfo=UTC)
    thread = await parts.threads.add(
        NewThread(WEB, "Fix the CI", "Find why.", Opener("Ada"), (3,), (44, 45), at)
    )
    await queue_one_of_each(coordinators, parts, thread.id)
    [session] = [s for s in await parts.sessions.all() if s.thread_id == thread.id]

    for _ in range(4):
        await idle(parts, coordinators, session.session_id)

    assert briefs(parts) == [
        "From the owner: hello",
        "Task 44 waits",
        "Task 45 waits",
        "A proposal to settle",
    ]
    assert session.label == "Thread · Fix the CI"


async def test_a_task_ranks_by_the_column_it_is_in_when_its_reason_goes_in(parts):
    coordinators = parts.coordinators()
    parts.progress.put(44, "review")
    parts.progress.put(45, "ready")
    await woken(coordinators, "Task 44 waits", task_id=44)
    await woken(coordinators, "Task 45 waits", task_id=45)
    await woken(
        coordinators, "Task 46 waits", task_id=46
    )  # gone from the board: with the rest

    parts.progress.put(45, "qa")  # it moved on meanwhile
    parts.progress.remove(44)  # archived meanwhile
    for _ in range(3):
        await idle(parts, coordinators)

    assert briefs(parts) == ["Task 45 waits", "Task 44 waits", "Task 46 waits"]


async def test_a_failing_read_lets_them_in_oldest_first(parts, caplog):
    coordinators = parts.coordinators()
    parts.progress.put(45, "qa")
    await woken(coordinators, "Task 44 waits", task_id=44)
    await woken(coordinators, "Task 45 waits", task_id=45)
    parts.progress.fails = OSError("disk")

    await idle(parts, coordinators)

    assert briefs(parts) == ["Task 44 waits"]
    assert "oldest first" in caplog.text


async def test_switches_are_heard_as_they_change_and_the_ones_on_are_read_from_the_settings_alone():
    """A quiet project's stretch starts again at its coordinator's switch."""
    parts = Parts(ON)
    coordinators = parts.coordinators()
    heard = []
    coordinators.on_switch(lambda key, enabled: heard.append((key, enabled)))
    coordinators.on_switch(
        lambda key, enabled: 1 / 0
    )  # a listener failing keeps none of the others from hearing

    assert await coordinators.switched_on() == {WEB}
    await coordinators.configure(
        CoordinatorConfig(WEB, enabled=True, recipe=Recipe("codex")), by="ann"
    )  # still on
    await coordinators.configure(CoordinatorConfig(WEB, enabled=False), by="ann")
    await coordinators.configure(CoordinatorConfig(API, enabled=True), by="ann")

    assert heard == [(WEB, False), (API, True)]
    assert await coordinators.switched_on() == {API}
    await coordinators.close()


async def test_a_switch_saved_is_heard_even_when_what_follows_it_fails():
    """The config is saved before the stop, so its listeners hear it whatever the stop does."""
    parts = Parts(ON)
    coordinators = parts.coordinators()
    heard, changes = [], []
    coordinators.on_switch(lambda key, enabled: heard.append((key, enabled)))
    coordinators.on_change(lambda: changes.append(1))

    async def fails(*_):
        raise OSError("disk")

    parts.reasons.clear = fails
    with pytest.raises(OSError):
        await coordinators.configure(CoordinatorConfig(WEB, enabled=False), by="ann")

    assert heard == [(WEB, False)] and changes
    assert await coordinators.switched_on() == set()
    await coordinators.close()


# A session started again from outside (a prompt on the agent sessions page)


async def _stopped_by_the_service(parts, coordinators):
    await woken(coordinators, "first")
    await idle(parts, coordinators)
    parts.launcher.idle_stop(FIRST)
    coordinators.sessions_changed({FIRST})
    await coordinators.settled()
    assert FIRST not in coordinators.live_sessions()


async def test_a_coordinator_the_service_stopped_is_live_again_once_its_session_runs_again(
    parts,
):
    coordinators = parts.coordinators()
    await _stopped_by_the_service(parts, coordinators)

    parts.launcher.resume_outside(FIRST)
    await reported(parts, coordinators, SessionState.RUNNING)

    assert FIRST in coordinators.live_sessions()
    assert (await coordinators.state(WEB)).live
    assert len(parts.launcher.launches) == 1  # no start of its own


@pytest.mark.parametrize("why", ["halted", "off"])
async def test_a_coordinator_halted_or_switched_off_never_comes_back_by_a_resume_from_outside(
    parts, why
):
    coordinators = parts.coordinators()
    await _stopped_by_the_service(parts, coordinators)
    if why == "halted":
        await coordinators.halt(WEB, "It stopped: its person left the workspace.")
    else:
        await coordinators.configure(replace(ON, enabled=False), by="ann")

    parts.launcher.resume_outside(FIRST)
    await reported(parts, coordinators, SessionState.RUNNING)

    assert FIRST not in coordinators.live_sessions()


async def test_end_closes_every_session_of_a_coordinator_and_forgets_them(parts):
    """Its person has no role left: its session closes (a session the service stopped is still open: it closes too),
    and none is kept to resume."""
    coordinators = parts.coordinators()
    await _stopped_by_the_service(parts, coordinators)

    assert await coordinators.end(WEB)
    assert parts.launcher.closes == [FIRST]
    assert not [s for s in coordinators.saved() if s.session_id]
    assert not await coordinators.end(WEB)  # nothing left to close
    assert parts.launcher.closes == [FIRST]


async def test_end_that_the_service_does_not_answer_keeps_the_session_for_the_next_check(
    parts,
):
    coordinators = parts.coordinators()
    await woken(coordinators, "first")
    parts.launcher.answers = False

    with pytest.raises(StartRefused):
        await coordinators.end(WEB)

    assert [s.session_id for s in coordinators.saved()] == [FIRST]


# Its person's right lost, and back


SUSPENDED = "It stopped: its person is suspended."


async def _halted_at_work(parts, coordinators):
    """It works on its brief, with a reason waiting, when its person's right goes."""
    await woken(coordinators, "first")
    assert await coordinators.halt(WEB, SUSPENDED, lifts=True)
    await coordinators.settled()
    assert parts.launcher.stops == [FIRST]


async def test_a_coordinator_its_person_s_lost_right_stopped_starts_again_when_it_is_back(
    parts,
):
    coordinators = parts.coordinators()
    await _halted_at_work(parts, coordinators)
    for _ in range(3):  # no look starts it again while the right is lost
        parts.clock.now += 3600
        await coordinators.tick()
        await coordinators.settled()
    assert len(parts.launcher.launches) == 1
    assert (await coordinators.state(WEB)).error == SUSPENDED

    assert coordinators.lift(WEB)
    await coordinators.settled()

    state = await coordinators.state(WEB)
    assert (state.live, state.error, coordinators.halted(WEB)) == (True, None, None)
    # On the same conversation, with what waited.
    assert parts.launcher.launches[-1].resume == FIRST
    assert briefs(parts) == ["first"]
    assert not coordinators.lift(WEB)  # nothing left to lift


async def test_one_that_still_holds_something_is_told_to_go_on_when_the_right_is_back(
    parts,
):
    coordinators = parts.coordinators()
    await woken(coordinators, "first")
    await idle(parts, coordinators)  # "first" went in
    parts.items.counts[WEB] = 2
    await coordinators.halt(WEB, SUSPENDED, lifts=True)

    coordinators.lift(WEB)
    await coordinators.settled()

    assert (await coordinators.state(WEB)).live
    assert "still hold 2 items" in briefs(parts)[-1]


async def test_what_it_holds_not_read_when_the_right_is_back_is_read_at_the_next_look(
    parts,
):
    coordinators = parts.coordinators()
    await woken(coordinators, "first")
    await idle(parts, coordinators)
    parts.items.counts[WEB] = 1
    await coordinators.halt(WEB, SUSPENDED, lifts=True)
    count = parts.items.count

    async def failing(key):
        parts.items.count = count
        raise ConnectionError("the store does not answer")

    parts.items.count = failing
    coordinators.lift(WEB)
    await coordinators.settled()
    assert not (await coordinators.state(WEB)).live

    await coordinators.tick()
    await coordinators.settled()
    assert (await coordinators.state(WEB)).live
    assert "still hold 1 item " in briefs(parts)[-1]


async def test_one_with_nothing_to_do_sleeps_when_the_right_is_back_and_a_wake_starts_it(
    parts,
):
    coordinators = parts.coordinators()
    await woken(coordinators, "first")
    await idle(parts, coordinators)
    await coordinators.halt(WEB, SUSPENDED, lifts=True)

    coordinators.lift(WEB)
    await coordinators.settled()
    state = await coordinators.state(WEB)
    assert (state.live, state.error) == (False, None)

    await woken(coordinators, "second")
    assert (await coordinators.state(WEB)).live


async def test_a_wake_reads_the_right_again_and_ends_the_halt_when_it_is_back(parts):
    lost: list[str | None] = [SUSPENDED]

    async def rights(key):
        return lost[0]

    coordinators = parts.coordinators(rights=rights)
    await _halted_at_work(parts, coordinators)
    with pytest.raises(StartRefused, match="suspended"):
        await coordinators.wake(WEB, "second")

    # It says why as it is now, not as it was at the halt.
    lost[0] = "It stopped: its person has no role."
    with pytest.raises(StartRefused, match="no role"):
        await coordinators.wake(WEB, "second")
    assert len(parts.launcher.launches) == 1

    lost[0] = None
    await woken(coordinators, "second")
    state = await coordinators.state(WEB)
    assert (state.live, state.error, coordinators.halted(WEB)) == (True, None, None)
    assert len(parts.launcher.launches) == 2


async def test_a_right_not_read_at_a_wake_changes_nothing(parts):
    async def rights(key):
        raise ConnectionError("IAM does not answer")

    coordinators = parts.coordinators(rights=rights)
    await _halted_at_work(parts, coordinators)

    with pytest.raises(StartRefused, match="could not be read now: try again later"):
        await coordinators.wake(WEB, "second")

    assert coordinators.halted(WEB) == SUSPENDED
    assert (await parts.sessions.get(WEB)).owed
    assert len(parts.launcher.launches) == 1


async def test_a_halt_for_another_reason_is_not_lifted(parts):
    asked = []

    async def rights(key):
        asked.append(key)

    coordinators = parts.coordinators(rights=rights)
    await woken(coordinators, "first")
    await coordinators.halt(WEB, "It stopped: its account is deleted.")

    assert not coordinators.lift(WEB)
    with pytest.raises(StartRefused, match="account is deleted"):
        await coordinators.wake(WEB, "second")
    await coordinators.tick()
    await coordinators.settled()

    assert asked == [] and len(parts.launcher.launches) == 1
    assert not (await parts.sessions.get(WEB)).owed


async def test_another_reason_found_later_replaces_the_lost_right(parts):
    coordinators = parts.coordinators()
    await _halted_at_work(parts, coordinators)

    assert await coordinators.halt(WEB, "It stopped: its account is deleted.")

    assert not coordinators.lift(WEB)
    assert not (await parts.sessions.get(WEB)).owed


@pytest.mark.parametrize("when", ["before", "during"])
async def test_one_its_person_stopped_stays_stopped_when_the_right_is_back(parts, when):
    """Its person's own Stop stands: only a wake starts it again."""
    coordinators = parts.coordinators()
    await woken(coordinators, "first")
    if when == "before":
        await coordinators.stop(WEB, "ann")
    await coordinators.halt(WEB, SUSPENDED, lifts=True)
    if when == "during":
        assert (await coordinators.stop(WEB, "ann")).error == SUSPENDED

    coordinators.lift(WEB)
    await coordinators.settled()
    await coordinators.tick()
    await coordinators.settled()

    assert len(parts.launcher.launches) == 1
    assert (await coordinators.state(WEB)).queued == 1


async def test_one_switched_off_during_the_halt_stays_off_when_the_right_is_back(parts):
    coordinators = parts.coordinators()
    await _halted_at_work(parts, coordinators)
    await coordinators.configure(replace(ON, enabled=False), by="ann")

    assert not coordinators.lift(WEB)
    await coordinators.tick()
    await coordinators.settled()

    assert len(parts.launcher.launches) == 1
    state = await coordinators.state(WEB)
    assert (state.enabled, state.live) == (False, False)


async def test_the_lost_right_is_kept_over_a_restart(parts):
    """The process stops during the halt. The next one finds the right still lost, then back."""
    before = parts.coordinators()
    await _halted_at_work(parts, before)
    await before.close()

    coordinators = parts.coordinators()
    await coordinators.halt(WEB, SUSPENDED, lifts=True)
    await coordinators.adopt()
    await coordinators.tick()
    await coordinators.settled()
    assert len(parts.launcher.launches) == 1

    coordinators.lift(WEB)
    await coordinators.settled()
    assert (await coordinators.state(WEB)).live


async def test_a_start_a_restart_cut_during_the_halt_is_made_when_the_right_is_back():
    parts = Parts(sessions=(replace(LIVE, live=False, launching=True),))
    await parts.reasons.add(WEB, "first")
    coordinators = parts.coordinators()
    await coordinators.halt(WEB, SUSPENDED, lifts=True)
    await coordinators.adopt()
    await coordinators.settled()
    assert parts.launcher.launches == []

    coordinators.lift(WEB)
    await coordinators.settled()

    assert len(parts.launcher.launches) == 1
    assert (await coordinators.state(WEB)).live


async def test_a_start_under_way_when_the_right_goes_is_made_again_when_it_is_back(
    parts,
):
    coordinators = parts.coordinators()
    launch = parts.launcher.launch
    refused = StartRefused("It doesn't act: its person is suspended.")

    async def halted_meanwhile(asked):
        parts.launcher.launch = launch
        await coordinators.halt(WEB, SUSPENDED, lifts=True)
        raise refused

    parts.launcher.launch = halted_meanwhile
    await woken(coordinators, "first")
    assert not (await coordinators.state(WEB)).live

    coordinators.lift(WEB)
    await coordinators.settled()

    state = await coordinators.state(WEB)
    assert (state.live, state.error) == (True, None)


async def test_a_person_who_left_and_is_back_gets_a_fresh_session(parts):
    """With no role left, its sessions close and none is kept (`end`); back, it starts on a new conversation."""
    coordinators = parts.coordinators()
    await _halted_at_work(parts, coordinators)
    assert await coordinators.end(WEB)
    await coordinators.tick()
    await coordinators.settled()
    assert len(parts.launcher.launches) == 1

    coordinators.lift(WEB)
    await coordinators.settled()

    assert parts.launcher.launches[-1].resume is None
    assert (await coordinators.state(WEB)).live


async def _asleep(parts, coordinators):
    """It worked on "first", and the service stopped it when idle: it holds nothing and waits for nothing."""
    await woken(coordinators, "first")
    await idle(parts, coordinators)
    parts.launcher.report(FIRST, SessionState.CLOSED)
    coordinators.sessions_changed({FIRST})
    await coordinators.settled()
    session = await parts.sessions.get(WEB)
    assert (session.live, session.owed) == (False, False)


async def _looks(parts, coordinators, times=3):
    for _ in range(times):
        parts.clock.now += 3600
        await coordinators.tick()
        await coordinators.settled()


@pytest.mark.parametrize("restart", [False, True], ids=["", "restart"])
@pytest.mark.parametrize("read", ["lost", "not read"])
async def test_what_woke_it_between_the_loss_and_the_check_goes_in_when_the_right_is_back(
    parts, read, restart
):
    """The start is refused before a check halts it. No other wake is needed, also when the process restarts between."""

    async def rights(key):
        if read == "not read":
            raise ConnectionError("IAM does not answer")
        return PersonsRightLost(SUSPENDED)

    coordinators = parts.coordinators(rights=rights)
    await _asleep(parts, coordinators)
    parts.launcher.failure = "It doesn't act: its person is suspended."
    await woken(coordinators, "second")
    assert not (await coordinators.state(WEB)).live
    if restart:
        await coordinators.close()
        coordinators = parts.coordinators(rights=rights)
    assert await coordinators.halt(WEB, SUSPENDED, lifts=True)
    if restart:
        await coordinators.adopt()
    await _looks(parts, coordinators)
    state = await coordinators.state(WEB)
    assert (state.live, state.queued, state.error) == (False, 1, SUSPENDED)

    parts.launcher.failure = None
    assert coordinators.lift(WEB)
    await coordinators.settled()

    assert (await coordinators.state(WEB)).live
    await idle(parts, coordinators)
    assert briefs(parts)[-1] == "second"


async def test_a_wake_whose_start_failed_before_the_halt_goes_in_when_the_right_is_back(
    parts,
):
    """Whatever it failed for."""
    coordinators = parts.coordinators()
    await _asleep(parts, coordinators)
    parts.launcher.failure = "The service is full."
    await woken(coordinators, "second")
    await coordinators.halt(WEB, SUSPENDED, lifts=True)
    parts.launcher.failure = None

    coordinators.lift(WEB)
    await coordinators.settled()

    assert (await coordinators.state(WEB)).live


async def test_a_stop_after_a_failed_start_stands_when_the_right_is_back(parts):
    coordinators = parts.coordinators()
    await _asleep(parts, coordinators)
    parts.launcher.failure = "The service is full."
    await woken(coordinators, "second")
    await coordinators.stop(WEB, "ann")
    await coordinators.halt(WEB, SUSPENDED, lifts=True)
    parts.launcher.failure = None

    coordinators.lift(WEB)
    await coordinators.settled()
    await _looks(parts, coordinators)

    state = await coordinators.state(WEB)
    assert (state.live, state.queued) == (False, 1)


async def test_a_start_refused_for_another_reason_waits_for_the_next_wake(parts):
    async def rights(key):
        return "It stopped: its account is deleted."

    coordinators = parts.coordinators(rights=rights)
    await _asleep(parts, coordinators)
    parts.launcher.failure = "It doesn't act: its account is deleted."
    await woken(coordinators, "second")

    assert not (await parts.sessions.get(WEB)).owed


@pytest.mark.parametrize("cut", [True, False], ids=["at work", "asleep"])
async def test_a_wake_that_ends_the_halt_leaves_no_word_of_it_for_a_later_stop(
    parts, cut
):
    """Started by the wake, it has gone on: when the service later stops it, idle, it sleeps, and is told nothing."""

    async def rights(key):
        return None

    coordinators = parts.coordinators(rights=rights)
    if cut:
        await _halted_at_work(parts, coordinators)
    else:
        await _asleep(parts, coordinators)
        await coordinators.halt(WEB, SUSPENDED, lifts=True)
    await woken(coordinators, "second")
    for turn in range(4):
        await idle(parts, coordinators, after=100.0 * (turn + 1))
        await _looks(parts, coordinators, 1)
    assert (await coordinators.state(WEB)).queued == 0
    if not (await coordinators.state(WEB)).live:  # idle for long: asleep already
        await woken(coordinators, "third")
        await idle(parts, coordinators, after=9000.0)
    launches, told = len(parts.launcher.launches), len(briefs(parts))

    parts.items.counts[WEB] = 1
    parts.launcher.report(FIRST, SessionState.CLOSED)
    coordinators.sessions_changed({FIRST})
    await coordinators.settled()

    assert not (await coordinators.state(WEB)).live
    assert (len(parts.launcher.launches), len(briefs(parts))) == (launches, told)


async def test_one_the_halt_cut_goes_on_with_what_it_holds_when_the_right_came_back_while_the_process_was_down(
    parts,
):
    before = parts.coordinators()
    await woken(before, "first")
    await idle(parts, before)
    parts.items.counts[WEB] = 2
    await before.halt(WEB, SUSPENDED, lifts=True)
    await before.settled()
    await before.close()

    coordinators = parts.coordinators()  # its first check finds nothing to halt
    await coordinators.adopt()
    await coordinators.tick()
    await coordinators.settled()

    assert (await coordinators.state(WEB)).live
    assert "still hold 2 items" in briefs(parts)[-1]


async def test_a_check_that_reads_the_right_again_says_why_as_it_is(parts):
    """After a wake that could not read it, the state doesn't go on saying so."""

    async def rights(key):
        raise ConnectionError("IAM does not answer")

    coordinators = parts.coordinators(rights=rights)
    await _halted_at_work(parts, coordinators)
    with pytest.raises(StartRefused):
        await coordinators.wake(WEB, "second")
    assert "could not be read" in (await coordinators.state(WEB)).error

    assert not await coordinators.halt(WEB, SUSPENDED, lifts=True)

    assert (await coordinators.state(WEB)).error == SUSPENDED
