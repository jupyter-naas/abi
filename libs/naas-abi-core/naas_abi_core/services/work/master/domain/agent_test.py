import asyncio
from dataclasses import replace
from datetime import UTC, datetime

import pytest

from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.master.adapters.secondary.in_memory_agent_launcher import (
    InMemoryAgentLauncher,
)
from naas_abi_core.services.work.master.adapters.secondary.in_memory_master_events import (
    InMemoryMasterEvents,
)
from naas_abi_core.services.work.master.adapters.secondary.in_memory_master_models import (
    InMemoryMasterModels,
)
from naas_abi_core.services.work.master.adapters.secondary.in_memory_master_projects import (
    InMemoryMasterProjects,
)
from naas_abi_core.services.work.master.adapters.secondary.in_memory_master_sessions import (
    InMemoryMasterSessions,
)
from naas_abi_core.services.work.master.adapters.secondary.in_memory_master_settings import (
    InMemoryMasterSettings,
)
from naas_abi_core.services.work.master.adapters.secondary.in_memory_request_log import (
    InMemoryRequestLog,
)
from naas_abi_core.services.work.master.domain.agent import OWNERS_FINISH, MasterAgent
from naas_abi_core.services.work.master.domain.models import (
    AgentState,
    ApiAction,
    InvalidRequest,
    MasterEnd,
    MasterEvent,
    MasterFor,
    MasterKey,
    MasterKind,
    MasterLaunch,
    MasterLife,
    MasterProject,
    MasterRequest,
    MasterSession,
    MasterSettings,
    NotMaster,
    RequestState,
    StartRefused,
    person_key,
)

pytestmark = pytest.mark.anyio

OWNER = person_key("o1", "usr_ada")
WEB = MasterProject(4, "web", "acme", "w1")
SETTINGS = MasterSettings(4, "claude", "opus", "high")
NOW = 1_800_000_000.0  # the clock, in epoch seconds
STARTED = datetime.fromtimestamp(NOW, UTC)
ADA = Actor("usr_ada", "Ada")
ACTION = ApiAction("DELETE", "/api/work/tasks/12")


class Parts:
    def __init__(self, settings=SETTINGS, *sessions):
        self.settings = InMemoryMasterSettings(settings)
        self.sessions = InMemoryMasterSessions(*sessions)
        self.projects = InMemoryMasterProjects(
            WEB, MasterProject(7, "api", "globex", "w2")
        )
        self.models = InMemoryMasterModels(
            by_workspace={"w1": {("claude", "opus")}, "w2": set()}
        )
        self.now = NOW
        self.launcher = InMemoryAgentLauncher(clock=lambda: self.now)
        self.ids = iter(f"r{n}" for n in range(1, 100))
        self.changes = 0
        self.session_changes = 0
        self.requests = InMemoryRequestLog()
        self.events = InMemoryMasterEvents()

    def agent(self, sight_grace=60.0, **options) -> MasterAgent:
        agent = MasterAgent(
            "o1",
            self.settings,
            self.sessions,
            self.projects,
            self.models,
            self.launcher,
            lambda: next(self.ids),
            sight_grace,
            requests=self.requests,
            events=self.events,
            clock=lambda: self.now,
            finish_grace=0.0,
            **options,
        )
        agent.on_change(self._changed)
        agent.on_session(self._session)
        return agent

    def _changed(self):
        self.changes += 1

    def _session(self):
        self.session_changes += 1


@pytest.fixture
def parts():
    return Parts()


async def started(agent: MasterAgent):
    state = await agent.start(by=ADA)
    await agent.settled()
    return state


LIVE = MasterSession(
    OWNER,
    4,
    "claude",
    "opus",
    "high",
    session_id="session-5",
    live=True,
    run_id="r1",
    started_at=STARTED,
    by=ADA,
)
FRESH = MasterLaunch("r1", 4, "claude", "opus", "high", by=ADA)


# Starting


async def test_starting_launches_a_fresh_master_and_records_its_session(parts):
    agent = parts.agent()

    state = await agent.start(by=ADA)

    assert state.starting and not state.live
    await agent.settled()
    assert parts.launcher.launches == [FRESH]
    assert await parts.sessions.get(OWNER) == LIVE
    state = await agent.state("usr_ada")
    assert (state.live, state.starting, state.session_id, state.project_id) == (
        True,
        False,
        "session-5",
        4,
    )
    assert (state.provider, state.model, state.effort, state.error) == (
        "claude",
        "opus",
        "high",
        None,
    )
    # The gate and the waits hear whose session it is.
    assert (
        agent.person_session("usr_ada") == "session-5"
        and agent.person("usr_ada") == OWNER
    )
    assert agent.sessions() == {"session-5": LIVE}
    assert parts.changes >= 2 and parts.session_changes == 1


async def test_a_master_runs_for_the_person_who_starts_it(parts):
    agent = parts.agent()

    await agent.start(by=ADA)
    await agent.settled()

    assert parts.launcher.launches == [replace(FRESH, by=ADA)]


async def test_each_person_starts_their_own_master_and_only_they_pick_it_up_again():
    """Another person's Start starts their own Master, fresh: their writes never run as the first person's."""
    bea = Actor("usr_bea", "Bea")
    before = replace(LIVE, live=False, session_id="session-3", by=ADA)

    parts = Parts(SETTINGS, before)
    await parts.agent().start(by=bea)
    parts_ada = Parts(SETTINGS, before)
    await parts_ada.agent().start(by=ADA)

    for p in (parts, parts_ada):
        while not p.launcher.launches:
            await asyncio.sleep(0)
    assert (parts.launcher.launches[0].resume, parts.launcher.launches[0].by) == (
        None,
        bea,
    )
    assert (
        parts_ada.launcher.launches[0].resume,
        parts_ada.launcher.launches[0].by,
    ) == ("session-3", ADA)


async def test_after_a_restart_a_start_cut_is_asked_again_for_the_admin_it_runs_for():
    parts = Parts()
    held(parts)
    before = parts.agent()
    await before.start(by=ADA)
    while not parts.launcher.launches:
        await asyncio.sleep(0)
    await before.close()

    agent = parts.agent()
    await agent.adopt()
    parts.launcher.answer.set()
    await agent.settled()

    assert [(launch.run_id, launch.by) for launch in parts.launcher.launches] == [
        ("r1", ADA),
        ("r1", ADA),
    ]
    assert (await parts.sessions.get(OWNER)).by == ADA
    await agent.close()


async def test_starting_resumes_the_last_conversation():
    parts = Parts(SETTINGS, replace(LIVE, live=False, session_id="session-3"))
    agent = parts.agent()
    assert (await agent.state("usr_ada")).resumes

    await started(agent)

    assert parts.launcher.launches[0].resume == "session-3"
    assert await parts.sessions.get(OWNER) == replace(LIVE, session_id="session-3")


async def test_a_resumed_conversation_is_the_master_s_before_the_service_answers():
    """Its agent may start and list its work tools before the service's answer to the resume comes back: its session
    is this Master's from the start, or its tool list is empty and stays so. A resume that fails gives it up."""
    parts = Parts(SETTINGS, replace(LIVE, live=False, session_id="session-3"))
    agent = parts.agent()
    seen: list[set[str]] = []
    launch = parts.launcher.launch

    async def slow(asked):
        seen.append(set(agent.sessions()))
        return await launch(asked)

    parts.launcher.launch = slow
    await started(agent)
    assert seen == [{"session-3"}]
    assert set(agent.sessions()) == {"session-3"}

    await agent.stop("usr_ada")
    await agent.settled()
    parts.launcher.failure = "The agent session service did not answer."
    await agent.start(by=ADA)
    await agent.settled()
    assert seen[-1] == {"session-3"} and agent.sessions() == {}
    await agent.close()


@pytest.mark.parametrize(
    "before",
    [
        replace(LIVE, live=False, provider="codex"),  # another provider can't resume it
        replace(LIVE, live=False, project_id=7),  # another project's
        replace(LIVE, live=False, session_id=None),  # no conversation was ever known
    ],
    ids=["another provider", "another project", "none known"],
)
async def test_starting_with_no_conversation_to_resume_starts_fresh(before):
    parts = Parts(SETTINGS, before)
    agent = parts.agent()
    assert not (await agent.state("usr_ada")).resumes

    await started(agent)

    assert parts.launcher.launches[0].resume is None


async def test_one_master_at_a_time_starting_while_it_is_live_returns_the_live_one():
    parts = Parts(SETTINGS, LIVE)
    agent = parts.agent()

    state = await started(agent)

    assert (state.live, state.session_id) == (True, "session-5")
    assert parts.launcher.launches == []


async def test_one_master_at_a_time_starting_while_it_starts_returns_that_one(parts):
    agent = parts.agent()

    first, second = await asyncio.gather(agent.start(by=ADA), agent.start(by=ADA))
    await agent.settled()

    assert first.starting and second.starting
    assert len(parts.launcher.launches) == 1


async def test_without_a_project_it_doesn_t_start():
    parts = Parts(MasterSettings())

    with pytest.raises(StartRefused, match="Choose the Master's project in Settings"):
        await parts.agent().start(by=ADA)
    assert parts.launcher.launches == []


async def test_a_project_gone_is_refused():
    parts = Parts(replace(SETTINGS, project_id=99))

    with pytest.raises(StartRefused, match="project is gone"):
        await parts.agent().start(by=ADA)


async def test_a_start_the_service_refuses_says_why(parts):
    parts.launcher.failure = "It couldn't start: no room for another agent"
    agent = parts.agent()

    await started(agent)

    state = await agent.state("usr_ada")
    assert (state.live, state.starting, state.error) == (
        False,
        False,
        "It couldn't start: no room for another agent",
    )
    saved = await parts.sessions.get(OWNER)
    assert (saved.live, saved.launching) == (False, False)
    # The next start clears it.
    await started(agent)
    assert (await agent.state("usr_ada")).error is None


async def test_a_failed_start_keeps_the_conversation_start_resumes():
    before = replace(LIVE, live=False, session_id="session-3")
    parts = Parts(SETTINGS, before)
    parts.launcher.failure = "It couldn't start"
    agent = parts.agent()

    await agent.new(by=ADA)
    await agent.settled()

    assert await parts.sessions.get(OWNER) == before
    assert (await agent.state("usr_ada")).resumes


class HeldLauncher(InMemoryAgentLauncher):
    """The service starts the Master, but the answer only comes once `answer` is set: a restart can come first."""

    def __init__(self, **options) -> None:
        super().__init__(**options)
        self.answer = asyncio.Event()

    async def launch(self, launch):
        launched = await super().launch(launch)
        await self.answer.wait()
        return launched


def held(parts: Parts) -> HeldLauncher:
    parts.launcher = HeldLauncher(clock=lambda: parts.now)
    return parts.launcher


async def launched(
    agent: MasterAgent, parts: Parts, coordinator: MasterFor | None = None
) -> None:
    if coordinator is None:
        await agent.start(by=ADA)
    else:
        await agent.start_for(coordinator, 12, WHY)
    while not parts.launcher.launches:
        await asyncio.sleep(0)


async def test_a_start_is_saved_with_its_run_before_the_service_is_asked_with_no_session_to_answer(
    parts,
):
    held(parts)
    agent = parts.agent()

    await launched(agent, parts)

    assert await parts.sessions.get(OWNER) == MasterSession(
        OWNER,
        4,
        "claude",
        "opus",
        "high",
        run_id="r1",
        launching=True,
        started_at=STARTED,
        by=ADA,
    )
    assert agent.sessions() == {} and agent.person_session("usr_ada") is None
    # A report naming it while the answer is on its way changes nothing: the answer decides.
    agent.sessions_changed({"session-5"})
    await asyncio.sleep(0)
    assert (await parts.sessions.get(OWNER)).launching
    parts.launcher.answer.set()
    await agent.settled()
    assert await parts.sessions.get(OWNER) == LIVE


async def test_after_a_restart_between_a_start_and_its_answer_the_start_is_asked_again_with_its_run():
    parts = Parts()
    held(parts)
    before = parts.agent()
    await launched(before, parts)
    await (
        before.close()
    )  # the work service restarts; the agent session service starts it all the same

    agent = parts.agent()
    await agent.adopt()

    state = await agent.state("usr_ada")
    assert (state.starting, state.live) == (True, False)
    with pytest.raises(StartRefused):
        await agent.stop("usr_ada")
    await agent.start(by=ADA)  # returns the one starting: no second Master
    parts.launcher.answer.set()
    await agent.settled()

    assert [launch.run_id for launch in parts.launcher.launches] == ["r1", "r1"]
    assert await parts.sessions.get(OWNER) == LIVE
    state = await agent.state("usr_ada")
    assert (state.starting, state.live, state.session_id, state.error) == (
        False,
        True,
        "session-5",
        None,
    )
    await agent.close()


async def test_after_a_restart_a_start_asked_again_that_fails_says_why_and_start_resumes():
    before = MasterSession(
        OWNER,
        4,
        "claude",
        "opus",
        "high",
        session_id="session-3",
        run_id="r1",
        launching=True,
        resume=True,
        by=ADA,
    )
    parts = Parts(SETTINGS, before)
    parts.launcher.failure = "It couldn't start: the sandbox is gone"
    agent = parts.agent()

    await agent.adopt()
    await agent.settled()

    assert parts.launcher.launches == [replace(FRESH, resume="session-3")]
    state = await agent.state("usr_ada")
    assert (state.starting, state.live, state.error) == (
        False,
        False,
        "It couldn't start: the sandbox is gone",
    )
    assert (await parts.sessions.get(OWNER)).launching is False
    assert state.resumes


# New and Stop


async def test_new_closes_the_live_master_and_starts_a_fresh_conversation():
    parts = Parts(SETTINGS, replace(LIVE, session_id="session-2"))
    parts.launcher.report("session-2", AgentState.IDLE)
    agent = parts.agent()

    await agent.new(by=ADA)
    await agent.settled()

    assert parts.launcher.closes == ["session-2"] and parts.launcher.stops == []
    assert parts.launcher.launches == [FRESH]
    assert await parts.sessions.get(OWNER) == LIVE


async def test_new_without_a_live_master_closes_the_conversation_it_could_resume():
    parts = Parts(SETTINGS, replace(LIVE, live=False, session_id="session-3"))
    agent = parts.agent()

    await agent.new(by=ADA)
    await agent.settled()

    assert parts.launcher.stops == [] and parts.launcher.closes == ["session-3"]
    assert parts.launcher.launches[0].resume is None


async def test_new_starts_fresh_when_the_earlier_session_does_not_close():
    """The service does not answer the close of the earlier session: it is logged, and the fresh one starts."""
    parts = Parts(SETTINGS, replace(LIVE, live=False, session_id="session-3"))
    agent = parts.agent()
    closes = parts.launcher.close

    async def no_answer(session_id: str) -> bool:
        parts.launcher.answers = False
        try:
            return await closes(session_id)
        finally:
            parts.launcher.answers = True

    parts.launcher.close = no_answer

    await agent.new(by=ADA)
    await agent.settled()

    assert parts.launcher.launches[0].resume is None
    assert (await agent.state("usr_ada")).live


async def test_new_is_refused_before_the_live_master_stops_when_nothing_can_start():
    parts = Parts(replace(SETTINGS, project_id=99), LIVE)

    with pytest.raises(StartRefused, match="project is gone"):
        await parts.agent().new(by=ADA)

    assert parts.launcher.stops == [] and (await parts.sessions.get(OWNER)).live


async def test_stopping_ends_the_master_and_keeps_its_conversation():
    parts = Parts(SETTINGS, LIVE)
    agent = parts.agent()
    await agent.adopt()

    state = await agent.stop("usr_ada")

    assert parts.launcher.stops == ["session-5"]
    assert not state.live and state.resumes
    assert await parts.sessions.get(OWNER) == replace(LIVE, live=False)
    assert agent.sessions() == {} and parts.session_changes == 1


async def test_stopping_ends_its_answers_before_the_service_does(parts):
    """The gate reads the session: it is saved not live before the service is asked."""
    parts.sessions = InMemoryMasterSessions(LIVE)
    seen = []

    async def stop(session_id):
        seen.append((await parts.sessions.get(OWNER)).live)

    parts.launcher.stop = stop

    await parts.agent().stop("usr_ada")

    assert seen == [False]


async def test_a_service_that_doesn_t_answer_a_stop_says_so_and_the_master_is_ended_all_the_same():
    parts = Parts(SETTINGS, LIVE)
    parts.launcher.answers = False
    agent = parts.agent()

    with pytest.raises(StartRefused, match="did not answer"):
        await agent.stop("usr_ada")

    assert (await parts.sessions.get(OWNER)).live is False


async def test_stopping_without_a_live_master_does_nothing(parts):
    state = await parts.agent().stop("usr_ada")

    assert not state.live and parts.launcher.stops == []


async def test_new_and_stop_wait_for_a_start_under_way(parts):
    held(parts)
    agent = parts.agent()
    await launched(agent, parts)

    with pytest.raises(StartRefused, match="starting"):
        await agent.stop("usr_ada")
    with pytest.raises(StartRefused, match="starting"):
        await agent.new(by=ADA)
    parts.launcher.answer.set()
    await agent.settled()


# The agent session service's reports


async def test_a_session_the_service_no_longer_knows_ends_the_master_and_stops_nothing(
    parts,
):
    agent = parts.agent(sight_grace=0)
    await started(agent)

    parts.launcher.forget("session-5")
    agent.sessions_changed({"session-5"})
    await agent.settled()

    assert (await parts.sessions.get(OWNER)).live is False
    assert agent.sessions() == {} and parts.session_changes == 2
    assert parts.launcher.stops == []


async def test_a_session_that_ended_ends_the_master(parts):
    agent = parts.agent()
    await started(agent)

    parts.launcher.report("session-5", AgentState.CLOSED)
    agent.sessions_changed({"session-5"})
    await agent.settled()

    assert (await agent.state("usr_ada")).live is False and (
        await agent.state("usr_ada")
    ).resumes


async def test_a_master_the_service_stopped_is_live_again_once_its_session_runs_again(
    parts,
):
    """The service stopped Mia's idle Master: it is no longer live, and no agent of hers. Then someone prompts the
    session from outside (the agent sessions page): the service reports it running, and it is her Master again."""
    agent = parts.agent()
    await started(agent)

    parts.launcher.report("session-5", AgentState.CLOSED)
    agent.sessions_changed({"session-5"})
    await agent.settled()
    assert agent.sessions() == {}

    parts.launcher.report("session-5", AgentState.RUNNING)
    agent.sessions_changed({"session-5"})
    await agent.settled()
    assert list(agent.sessions()) == ["session-5"]
    assert (await agent.state("usr_ada")).live


async def test_a_master_its_person_stopped_is_live_again_only_once_its_session_starts(
    parts,
):
    """Ada stops her Master: a late report of its old turn does not make it live again; a prompt from outside, which
    the service reports as starting its agent, does."""
    agent = parts.agent()
    await started(agent)
    await agent.stop("usr_ada")

    parts.launcher.report("session-5", AgentState.IDLE)
    agent.sessions_changed({"session-5"})
    await agent.settled()
    assert agent.sessions() == {}

    parts.launcher.report("session-5", AgentState.STARTING)
    agent.sessions_changed({"session-5"})
    await agent.settled()
    assert list(agent.sessions()) == ["session-5"]


async def test_a_master_the_host_refuses_never_comes_back_by_a_resume_from_outside(
    parts,
):
    """The host refuses one ended because its person left (`revivable`): their session started from outside is no
    Master of theirs."""
    agent = parts.agent()
    agent.revivable = lambda key, session_id: False
    await started(agent)
    parts.launcher.report("session-5", AgentState.CLOSED)
    agent.sessions_changed({"session-5"})
    await agent.settled()

    parts.launcher.report("session-5", AgentState.STARTING)
    agent.sessions_changed({"session-5"})
    await agent.settled()
    assert agent.sessions() == {}


async def test_new_closes_the_earlier_session_also_when_it_was_stopped(parts):
    """Ada stops her Master, then asks for a new conversation: the earlier session closes (its sandbox goes), not only
    stops."""
    agent = parts.agent()
    await started(agent)
    await agent.stop("usr_ada")

    await agent.new(ADA)
    await agent.settled()

    assert "session-5" in parts.launcher.closes
    assert (await agent.state("usr_ada")).session_id != "session-5"


async def test_a_session_that_failed_says_why_and_start_starts_a_fresh_one(parts):
    """Its agent never started (no login of its person can run it): the panel says why, and Start does not try to
    pick that conversation up again, which never runs: it starts a fresh one."""
    agent = parts.agent()
    await started(agent)

    parts.launcher.report(
        "session-5", AgentState.FAILED, error="No login of yours can run this profile"
    )
    agent.sessions_changed({"session-5"})
    await agent.settled()

    state = await agent.state("usr_ada")
    assert (state.live, state.resumes) == (False, False)
    assert state.error is not None
    assert "No login of yours can run this profile." in state.error

    state = await started(agent)

    assert parts.launcher.launches[-1].resume is None
    state = await agent.state("usr_ada")
    assert state.live and state.error is None


async def test_a_master_just_started_has_time_to_show_up(parts):
    agent = parts.agent(sight_grace=60)
    await started(agent)

    parts.launcher.forget("session-5")
    agent.sessions_changed({"session-5"})
    for _ in range(5):
        await asyncio.sleep(0)

    assert (await parts.sessions.get(OWNER)).live is True
    await agent.close()


async def test_a_session_gone_before_its_time_to_show_up_was_up_ends_the_master_once_it_is(
    parts,
):
    """The service's report won't change again: the Master looks once more by itself."""
    agent = parts.agent(sight_grace=0.05)
    await started(agent)

    parts.launcher.forget("session-5")
    agent.sessions_changed({"session-5"})
    await asyncio.sleep(0)
    assert (await parts.sessions.get(OWNER)).live is True
    await agent.settled()

    assert (await parts.sessions.get(OWNER)).live is False


async def test_a_session_gone_while_it_started_ends_the_master_with_no_report_after(
    parts,
):
    """Every report during the start went unheard: the start itself looks, and once more when its time to show up is
    over."""
    held(parts)
    agent = parts.agent(sight_grace=0.05)
    await launched(agent, parts)
    parts.launcher.forget("session-5")
    parts.launcher.states.clear()

    parts.launcher.answer.set()
    await asyncio.sleep(0.01)
    assert (await parts.sessions.get(OWNER)).live is True
    await agent.settled()

    assert (await parts.sessions.get(OWNER)).live is False


async def test_another_session_s_change_reads_nothing(parts):
    agent = parts.agent(sight_grace=0)
    await started(agent)
    parts.launcher.forget("session-5")

    agent.sessions_changed({"session-1"})
    await agent.settled()

    assert (await parts.sessions.get(OWNER)).live is True


async def test_after_a_restart_the_master_is_adopted_again_and_ends_once_its_session_has():
    parts = Parts(SETTINGS, LIVE)
    parts.launcher.report("session-5", AgentState.IDLE)
    agent = parts.agent(sight_grace=0)
    await agent.adopt()
    await agent.settled()
    assert (await agent.state("usr_ada")).live and agent.person_session(
        "usr_ada"
    ) == "session-5"

    parts.launcher.forget("session-5")
    agent.sessions_changed({"session-5"})
    await agent.settled()

    assert not (await agent.state("usr_ada")).live


async def test_after_a_restart_a_master_whose_session_went_meanwhile_ends():
    parts = Parts(SETTINGS, LIVE)
    agent = parts.agent(sight_grace=0)

    await agent.adopt()
    await agent.settled()

    assert not (await agent.state("usr_ada")).live


# Settings


async def test_settings_name_the_project_and_its_agent_recipe(parts):
    agent = parts.agent()

    saved = await agent.configure(MasterSettings(4, " claude ", " opus ", "high"))

    assert saved == SETTINGS == await agent.settings()
    assert parts.models.checked == ["w1"]
    assert parts.session_changes == 0


async def test_a_recipe_the_project_s_workspace_doesn_t_offer_is_refused(parts):
    agent = parts.agent()

    with pytest.raises(InvalidRequest):
        await agent.configure(
            MasterSettings(7, "claude", "opus")
        )  # globex's workspace offers no opus
    with pytest.raises(InvalidRequest):
        await agent.configure(MasterSettings(4, "claude", effort="extreme"))
    with pytest.raises(InvalidRequest, match="no project 99"):
        await agent.configure(MasterSettings(99, "claude"))
    assert await agent.settings() == SETTINGS


async def test_settings_can_be_cleared(parts):
    agent = parts.agent()

    assert await agent.configure(MasterSettings(None, "codex")) == MasterSettings(
        None, "codex"
    )
    assert parts.models.checked == [None]


async def test_new_settings_reach_the_next_start_and_the_state_until_then(parts):
    agent = parts.agent()

    await agent.configure(MasterSettings(4, "codex", None, "low"))
    state = await agent.state("usr_ada")

    assert (state.project_id, state.provider, state.model, state.effort) == (
        4,
        "codex",
        None,
        "low",
    )
    await started(agent)
    assert parts.launcher.launches[0] == MasterLaunch(
        "r1", 4, "codex", None, "low", by=ADA
    )


async def test_the_overview_reads_the_settings_once(parts):
    reads = []
    get = parts.settings.get

    async def counted():
        reads.append(1)
        return await get()

    parts.settings.get = counted

    state, settings = await parts.agent().overview("usr_ada")

    assert settings == SETTINGS and state.project_id == 4 and reads == [1]


# Coordinators' Masters

ACME = MasterFor(
    MasterKind.WORKSPACE, "w1", "Coordinator · acme", "the acme coordinator", "ann"
)
ORG = MasterFor(
    MasterKind.ORGANISATION,
    "o1",
    "Organisation coordinator",
    "the organisation coordinator",
    "ann",
)
WHY = "The landing of task 44 keeps failing on a branch git refuses: I need git in its sandbox."


def heard(
    parts: Parts, key: MasterKey = ACME.key
) -> list[tuple[MasterLife, str | None]]:
    return [(e.life, e.detail) for e in parts.events.events if e.key == key]


async def started_for(
    agent: MasterAgent,
    coordinator: MasterFor = ACME,
    request_id: int | None = 12,
    reason: str = WHY,
):
    state = await agent.start_for(coordinator, request_id, reason)
    await agent.settled()
    return state


FOR_ACME = MasterSession(
    ACME.key,
    4,
    "claude",
    "opus",
    "high",
    session_id="session-5",
    live=True,
    run_id="r1",
    label="Coordinator · acme",
    sender="the acme coordinator",
    request_id=12,
    reason=WHY,
    started_at=STARTED,
)


async def test_a_coordinator_s_master_starts_fresh_for_its_request_with_its_reason(
    parts,
):
    agent = parts.agent()

    state = await agent.start_for(ACME, 12, f"  {WHY}\n", by=ADA)

    assert (state.starting, state.live, state.request_id, state.label) == (
        True,
        False,
        12,
        "Coordinator · acme",
    )
    await agent.settled()
    assert parts.launcher.launches == [
        MasterLaunch(
            "r1",
            4,
            "claude",
            "opus",
            "high",
            coordinator=ACME,
            request_id=12,
            reason=WHY,
            by=ADA,
        )
    ]
    assert await parts.sessions.get(ACME.key) == replace(FOR_ACME, by=ADA)
    state = await agent.coordinator(ACME.key)
    assert (state.live, state.starting, state.session_id, state.started_at) == (
        True,
        False,
        "session-5",
        STARTED,
    )
    assert agent.sessions() == {"session-5": replace(FOR_ACME, by=ADA)}
    assert agent.person_session("usr_ada") is None  # the owner's Master's session alone
    assert heard(parts) == [(MasterLife.STARTING, None), (MasterLife.STARTED, None)]
    assert parts.session_changes == 1


async def test_the_owner_s_master_and_two_coordinators_masters_run_at_once(parts):
    agent = parts.agent()

    await started(agent)
    await started_for(agent, ACME)
    await started_for(agent, ORG, 13, "Check the base of every family branch.")

    assert {session_id: s.key for session_id, s in agent.sessions().items()} == {
        "session-5": OWNER,
        "session-6": ACME.key,
        "session-7": ORG.key,
    }
    assert len({launch.run_id for launch in parts.launcher.launches}) == 3
    assert (await agent.state("usr_ada")).live
    assert [(s.key, s.live, s.request_id) for s in await agent.coordinators()] == [
        (ORG.key, True, 13),
        (ACME.key, True, 12),
    ]
    # Stopping one leaves the others running.
    await agent.stop_for(ACME.key, by=ACME.key.person)
    assert set(agent.sessions()) == {"session-5", "session-7"}
    assert (await agent.state("usr_ada")).live


async def test_a_coordinator_s_master_is_fresh_even_with_an_earlier_conversation():
    earlier = replace(
        FOR_ACME, live=False, session_id="session-3", ended=MasterEnd.IDLE
    )
    parts = Parts(SETTINGS, earlier, replace(LIVE, live=False, session_id="session-2"))
    agent = parts.agent()

    await started_for(agent)

    assert parts.launcher.launches[0].resume is None
    saved = await parts.sessions.get(ACME.key)
    assert (saved.session_id, saved.ended, saved.outcome) == ("session-5", None, None)


async def test_a_second_master_for_the_same_coordinator_is_refused_live_or_starting(
    parts,
):
    held(parts)
    agent = parts.agent()
    await launched(agent, parts, ACME)

    with pytest.raises(StartRefused, match="Coordinator · acme has a Master already"):
        await agent.start_for(ACME, 14, WHY)
    parts.launcher.answer.set()
    await agent.settled()
    with pytest.raises(StartRefused, match="has a Master already"):
        await agent.start_for(ACME, 14, WHY)
    # Another coordinator's starts all the same: there is no total cap.
    await started_for(agent, ORG)
    assert len(parts.launcher.launches) == 2


@pytest.mark.parametrize(
    ("settings", "refusal"),
    [
        (MasterSettings(None), "Choose the Master's project"),
        (MasterSettings(9), "project is gone"),
    ],
)
async def test_a_coordinator_s_master_gets_the_owner_s_refusals(settings, refusal):
    parts = Parts(settings)
    agent = parts.agent()

    with pytest.raises(StartRefused, match=refusal):
        await agent.start_for(ACME, 12, WHY)

    assert parts.launcher.launches == [] and await parts.sessions.get(ACME.key) is None
    assert heard(parts) == []  # a refusal is the caller's to tell: nothing started


@pytest.mark.parametrize("reason", ["", "  \n", "x" * 8_001])
async def test_a_coordinator_s_master_needs_a_reason(parts, reason):
    with pytest.raises(InvalidRequest):
        await parts.agent().start_for(ACME, 12, reason)


async def test_the_owner_s_master_is_no_coordinator_s(parts):
    with pytest.raises(InvalidRequest):
        await parts.agent().start_for(
            MasterFor(MasterKind.PERSON, "o1", "Owner", "the owner", "ann"), 12, WHY
        )


async def test_a_coordinator_s_master_the_service_refuses_says_why_and_is_told(parts):
    parts.launcher.failure = "It couldn't start: the provider is not logged in"
    agent = parts.agent()

    await started_for(agent)

    state = await agent.coordinator(ACME.key)
    assert (state.live, state.starting, state.ended, state.error) == (
        False,
        False,
        MasterEnd.FAILED,
        "It couldn't start: the provider is not logged in",
    )
    assert heard(parts) == [
        (MasterLife.STARTING, None),
        (MasterLife.FAILED, "It couldn't start: the provider is not logged in"),
    ]
    # It can be asked for again, after a wait: never at once, or a start that keeps failing would loop.
    with pytest.raises(StartRefused, match="not logged in"):
        await started_for(agent)
    parts.now += 30
    await started_for(agent)
    assert (await agent.coordinator(ACME.key)).live


async def test_a_coordinator_s_master_refused_for_want_of_a_login_waits_for_a_change(
    parts,
):
    """Its session failed in a way a retry cannot clear (no login of its person can run it): its coordinator's next
    requests for a Master are refused at once, saying why, however long after, until a change: its person's logins
    change, or the Master's settings."""
    agent = parts.agent()
    await started_for(agent)
    parts.launcher.report(
        "session-5",
        AgentState.FAILED,
        error="No login of yours can run this profile",
        lasting=True,
    )
    agent.sessions_changed({"session-5"})
    await agent.settled()

    state = await agent.coordinator(ACME.key)
    assert not state.live and state.ended is MasterEnd.FAILED
    assert (
        state.error is not None
        and "No login of yours can run this profile." in state.error
    )
    starts = len(parts.launcher.launches)
    parts.now += 30 * 60 - 1  # checked again only after 30 minutes
    with pytest.raises(StartRefused, match="No login of yours"):
        await started_for(agent)
    agent.logins_changed("usr_bob")  # another person's logins: nothing changes
    with pytest.raises(StartRefused, match="No login of yours"):
        await started_for(agent)
    assert len(parts.launcher.launches) == starts

    agent.logins_changed(ACME.key.person)
    await started_for(agent)
    assert (await agent.coordinator(ACME.key)).live


async def test_a_lasting_refusal_of_a_coordinator_s_master_is_checked_again_every_30_minutes(
    parts,
):
    """A change this process is not told of (logins offered in the workspace, the profile, logins in another process):
    after 30 minutes its coordinator's next request starts one again; refused again, it waits 30 minutes more."""
    agent = parts.agent()
    await started_for(agent)
    for session in ("session-5", "session-6"):
        parts.launcher.report(
            session, AgentState.FAILED, error="Logins are not offered", lasting=True
        )
        agent.sessions_changed({session})
        await agent.settled()
        starts = len(parts.launcher.launches)
        parts.now += 30 * 60 - 1
        with pytest.raises(StartRefused, match="not offered"):
            await started_for(agent)
        parts.now += 1
        await started_for(agent)
        assert len(parts.launcher.launches) == starts + 1
    await agent.close()


async def test_finish_saves_the_outcome_ends_its_answers_then_stops_its_session(parts):
    agent = parts.agent()
    await started_for(agent)

    finished = await agent.finish(
        ACME.key, "  Reset task 44's base to main; it lands now.\n"
    )

    assert (finished.live, finished.ended, finished.outcome) == (
        False,
        MasterEnd.FINISHED,
        "Reset task 44's base to main; it lands now.",
    )
    assert await parts.sessions.get(ACME.key) == finished
    assert agent.sessions() == {}
    await agent.settled()
    assert parts.launcher.stops == ["session-5"]
    assert heard(parts)[-1] == (
        MasterLife.FINISHED,
        "Reset task 44's base to main; it lands now.",
    )
    state = await agent.coordinator(ACME.key)
    assert (state.live, state.ended, state.outcome) == (
        False,
        MasterEnd.FINISHED,
        finished.outcome,
    )


async def test_a_person_s_master_never_finishes(parts):
    agent = parts.agent()
    await started(agent)

    with pytest.raises(InvalidRequest, match="stops their own Master"):
        await agent.finish(OWNER, "Done.")

    assert OWNERS_FINISH
    assert (await agent.state("usr_ada")).live


@pytest.mark.parametrize("outcome", ["", " ", "x" * 4_001, None])
async def test_finish_takes_an_outcome_within_its_limit(parts, outcome):
    agent = parts.agent()
    await started_for(agent)

    with pytest.raises(InvalidRequest):
        await agent.finish(ACME.key, outcome)

    assert (await parts.sessions.get(ACME.key)).live


async def test_finish_once_it_no_longer_runs_is_refused(parts):
    agent = parts.agent()
    await started_for(agent)
    await agent.stop_for(ACME.key, by=ACME.key.person)

    with pytest.raises(NotMaster):
        await agent.finish(ACME.key, "Done.")


async def test_the_owner_stops_a_coordinator_s_master(parts):
    agent = parts.agent()
    await started_for(agent)

    state = await agent.stop_for(ACME.key, by=ACME.key.person)

    assert (state.live, state.ended) == (False, MasterEnd.STOPPED)
    assert parts.launcher.stops == ["session-5"]
    await agent.settled()
    assert heard(parts)[-1] == (MasterLife.STOPPED, None)
    # Nothing to stop once it ended.
    assert (
        await agent.stop_for(ACME.key, by=ACME.key.person)
    ).ended is MasterEnd.STOPPED
    assert len(parts.launcher.stops) == 1


async def test_stop_for_is_refused_for_a_person_s_master_another_person_and_while_it_starts(
    parts,
):
    held(parts)
    agent = parts.agent()
    await launched(agent, parts, ACME)

    with pytest.raises(InvalidRequest, match="a person's own Master"):
        await agent.stop_for(OWNER, by=OWNER.person)
    with pytest.raises(InvalidRequest, match="Only its person"):
        await agent.stop_for(ACME.key, by="usr_bea")
    with pytest.raises(StartRefused, match="starting"):
        await agent.stop_for(ACME.key, by=ACME.key.person)
    parts.launcher.answer.set()
    await agent.settled()


async def test_a_coordinator_s_master_stopped_where_the_service_doesn_t_answer_is_ended_all_the_same(
    parts,
):
    agent = parts.agent()
    await started_for(agent)
    parts.launcher.answers = False

    with pytest.raises(StartRefused, match="did not answer"):
        await agent.stop_for(ACME.key, by=ACME.key.person)

    assert not (await parts.sessions.get(ACME.key)).live and agent.sessions() == {}


async def test_the_coordinators_tell_their_live_master_through_its_session(parts):
    agent = parts.agent()
    await started(agent)
    await started_for(agent)

    assert await agent.tell(ACME.key, "The acme coordinator: task 44 landed.") is True
    assert parts.launcher.briefs == [
        ("session-6", "The acme coordinator: task 44 landed.")
    ]
    parts.launcher.sends = False
    assert await agent.tell(ACME.key, "Again.") is False
    with pytest.raises(NotMaster):
        await agent.tell(OWNER, "Hello")
    with pytest.raises(NotMaster):
        await agent.tell(ORG.key, "Hello")


def idle(
    parts: Parts,
    since: float,
    state: AgentState = AgentState.IDLE,
    session_id: str = "session-5",
) -> None:
    parts.launcher.report(session_id, state, since)


async def test_a_coordinator_s_master_idle_for_15_minutes_stops(parts):
    agent = parts.agent()
    await started_for(agent)
    idle(parts, NOW + 60)

    parts.now = NOW + 60 + 15 * 60 - 1
    await agent.tick()
    assert (await parts.sessions.get(ACME.key)).live

    parts.now = NOW + 60 + 15 * 60
    await agent.tick()
    await agent.settled()

    assert (await agent.coordinator(ACME.key)).ended is MasterEnd.IDLE
    assert parts.launcher.stops == ["session-5"]
    assert heard(parts)[-1] == (MasterLife.IDLE, None)


async def test_a_coordinator_s_master_at_work_never_stops_idle(parts):
    agent = parts.agent()
    await started_for(agent)
    idle(parts, NOW, AgentState.RUNNING)
    parts.now = NOW + 60 * 60

    await agent.tick()

    assert (await parts.sessions.get(ACME.key)).live


async def test_a_coordinator_s_master_with_a_write_request_waiting_never_stops_idle(
    parts,
):
    agent = parts.agent()
    await started_for(agent)
    idle(parts, NOW)
    request = await parts.requests.add(
        MasterRequest(0, ACTION, "why", STARTED, master=ACME.key, master_run="r1")
    )
    # Another Master's request keeps nothing running.
    await parts.requests.add(MasterRequest(0, ACTION, "why", STARTED, master=ORG.key))
    parts.now = NOW + 60 * 60

    await agent.tick()
    assert (await parts.sessions.get(ACME.key)).live

    # Answered, it has the idle stop's time again from the last look that saw it waiting.
    await parts.requests.save(request.decided(RequestState.DENIED, None, STARTED))
    parts.now += 15 * 60 - 1
    await agent.tick()
    assert (await parts.sessions.get(ACME.key)).live
    parts.now += 1
    await agent.tick()
    assert not (await parts.sessions.get(ACME.key)).live


async def test_the_owner_s_master_never_stops_on_its_own(parts):
    agent = parts.agent()
    await started(agent)
    idle(parts, NOW)
    parts.now = NOW + 24 * 60 * 60

    await agent.tick()

    assert (await agent.state("usr_ada")).live
    assert parts.events.events == []  # the owner's Master tells nothing


async def test_the_idle_stop_looks_every_while_once_watched(parts):
    agent = MasterAgent(
        "o1",
        parts.settings,
        parts.sessions,
        parts.projects,
        parts.models,
        parts.launcher,
        lambda: next(parts.ids),
        clock=lambda: parts.now,
        every=0.01,
        idle_stop=0.0,
    )
    await started_for(agent)
    idle(parts, NOW)

    await agent.watch()
    for _ in range(100):
        if not (await parts.sessions.get(ACME.key)).live:
            break
        await asyncio.sleep(0.01)

    assert not (await parts.sessions.get(ACME.key)).live
    await agent.close()


async def test_a_coordinator_s_master_whose_session_went_is_gone(parts):
    agent = parts.agent(sight_grace=0.0)
    await started_for(agent)

    parts.launcher.forget("session-5")
    agent.sessions_changed({"session-5"})
    await agent.settled()

    assert (await agent.coordinator(ACME.key)).ended is MasterEnd.GONE
    assert heard(parts)[-1] == (MasterLife.GONE, None)
    assert parts.launcher.stops == []


async def test_after_a_restart_every_master_is_adopted_again(parts):
    agent = parts.agent()
    await started(agent)
    await started_for(agent)
    await started_for(agent, ORG)
    await agent.close()

    parts.launcher.forget("session-7")  # the organisation's Master went meanwhile
    again = parts.agent(sight_grace=0.0)
    await again.adopt()
    await again.settled()

    assert set(again.sessions()) == {"session-5", "session-6"}
    assert again.person_session("usr_ada") == "session-5"
    assert (await again.coordinator(ORG.key)).ended is MasterEnd.GONE


async def test_after_a_restart_cut_a_coordinator_s_master_s_start_it_is_asked_again_with_its_run():
    parts = Parts()
    held(parts)
    before = parts.agent()
    await launched(before, parts, ACME)
    await (
        before.close()
    )  # the work service restarts; the agent session service starts it all the same

    again = parts.agent()
    await again.adopt()
    assert (await again.coordinator(ACME.key)).starting
    parts.launcher.answer.set()
    await again.settled()

    state = await again.coordinator(ACME.key)
    assert (state.live, state.starting, state.session_id, state.request_id) == (
        True,
        False,
        "session-5",
        12,
    )
    [first, repeat] = parts.launcher.launches
    assert (
        repeat == replace(first, by=None)
        and repeat.coordinator == ACME
        and repeat.reason == WHY
    )
    assert heard(parts) == [(MasterLife.STARTING, None), (MasterLife.STARTED, None)]
    await again.close()


async def test_each_event_names_its_coordinator_and_its_request(parts):
    agent = parts.agent()
    await started_for(agent, ORG, 21, "Look at the family branches.")
    await agent.finish(ORG.key, "All fine.")
    await agent.settled()

    assert parts.events.events == [
        MasterEvent(ORG.key, "Organisation coordinator", 21, MasterLife.STARTING),
        MasterEvent(ORG.key, "Organisation coordinator", 21, MasterLife.STARTED),
        MasterEvent(
            ORG.key, "Organisation coordinator", 21, MasterLife.FINISHED, "All fine."
        ),
    ]


async def test_a_listener_that_fails_changes_nothing(parts):
    class Failing:
        async def told(self, event):
            raise RuntimeError("the chat is gone")

    parts.events = Failing()
    agent = parts.agent()
    agent.on_change(lambda: 1 / 0)

    await started_for(agent)

    assert (await agent.coordinator(ACME.key)).live


async def test_open_pages_hear_any_master_s_session_change(parts):
    agent = parts.agent()
    await started(agent)
    await started_for(agent)

    assert parts.session_changes == 2
    await agent.finish(ACME.key, "Done.")
    assert parts.session_changes == 3


# A request is one Master's life's, and an ended Master's session gets stopped


async def test_a_second_master_for_a_coordinator_idle_stops_with_the_first_one_s_request_still_pending(
    parts,
):
    agent = parts.agent()
    await started_for(agent)
    first = await parts.sessions.get(ACME.key)
    await parts.requests.add(
        MasterRequest(
            0, ACTION, "why", STARTED, master=ACME.key, master_run=first.run_id
        )
    )
    await agent.finish(ACME.key, "Done.")
    await agent.settled()
    await started_for(agent, ACME, 14)
    second = await parts.sessions.get(ACME.key)
    assert second.run_id != first.run_id
    idle(parts, NOW, session_id=second.session_id)
    parts.now = NOW + 15 * 60

    await agent.tick()

    assert (
        await agent.coordinator(ACME.key)
    ).ended is MasterEnd.IDLE  # the first one's request kept nothing running


async def test_its_own_request_pending_keeps_the_second_master_running(parts):
    agent = parts.agent()
    await started_for(agent)
    session = await parts.sessions.get(ACME.key)
    await parts.requests.add(
        MasterRequest(
            0, ACTION, "why", STARTED, master=ACME.key, master_run=session.run_id
        )
    )
    idle(parts, NOW)
    parts.now = NOW + 60 * 60

    await agent.tick()

    assert (await parts.sessions.get(ACME.key)).live


class FailingStop(InMemoryAgentLauncher):
    """The service fails a stop once, with an error no one expected: its session runs on."""

    def __init__(self, **options) -> None:
        super().__init__(**options)
        self.fail_next = False

    async def stop(self, session_id):
        if self.fail_next:
            self.fail_next = False
            raise RuntimeError("the link broke")
        await super().stop(session_id)


async def test_a_stop_after_finish_that_fails_says_so_and_the_next_report_stops_its_session(
    parts,
):
    parts.launcher = FailingStop(clock=lambda: parts.now)
    agent = parts.agent()
    await started_for(agent)
    parts.launcher.fail_next = True

    await agent.finish(ACME.key, "Done.")
    await agent.settled()

    assert (
        await agent.coordinator(ACME.key)
    ).error == "Its agent session couldn't be stopped: the link broke"
    assert parts.launcher.stops == []
    agent.sessions_changed({"session-5"})  # the service still reports it
    await agent.settled()
    assert parts.launcher.stops == ["session-5"]
    assert (await agent.coordinator(ACME.key)).error is None
    agent.sessions_changed({"session-5"})  # stopped now: nothing more to stop
    await agent.settled()
    assert len(parts.launcher.stops) == 1


async def test_an_idle_stop_the_service_refused_is_stopped_at_the_next_look(parts):
    agent = parts.agent()
    await started_for(agent)
    idle(parts, NOW)
    parts.now = NOW + 15 * 60
    parts.launcher.answers = False

    await agent.tick()

    state = await agent.coordinator(ACME.key)
    assert (state.live, state.ended, state.error) == (
        False,
        MasterEnd.IDLE,
        "The agent session service did not answer.",
    )
    parts.launcher.answers = True
    await agent.tick()
    assert parts.launcher.stops == ["session-5"]


async def test_after_a_restart_a_finished_master_still_running_has_its_session_stopped():
    session = replace(FOR_ACME, live=False, ended=MasterEnd.FINISHED, outcome="Done.")
    parts = Parts(SETTINGS, session)
    parts.launcher.report(
        "session-5", AgentState.IDLE
    )  # the restart cut its stop: its agent still runs
    agent = parts.agent()

    await agent.adopt()
    await agent.settled()

    assert parts.launcher.stops == ["session-5"]
    assert agent.sessions() == {}


async def test_after_a_restart_an_ended_master_whose_session_is_gone_stops_nothing():
    parts = Parts(SETTINGS, replace(FOR_ACME, live=False, ended=MasterEnd.STOPPED))
    agent = parts.agent()

    await agent.adopt()
    await agent.settled()

    assert parts.launcher.stops == []


async def test_a_coordinator_s_master_that_starts_then_fails_waits_longer_each_time_on_the_runs_launcher(
    parts,
):
    """On the real launcher, a new session reports `starting` first: that is no start yet. Each Master of the
    coordinator that then fails waits twice as long as the one before (30 s, 60 s, 120 s) before its coordinator's
    next request starts one, never 30 s again and again."""
    from naas_abi_core.services.work.master.adapters.secondary.runs_agent_launcher import (
        RunsAgentLauncher,
    )
    from naas_abi_core.services.work.runs.adapters.secondary.in_memory_runs import (
        InMemoryRuns,
    )
    from naas_abi_core.services.work.runs.domain.models import (
        ProjectInfo,
        SessionState,
    )

    class Projects:
        async def project(self, project_id: int) -> ProjectInfo:
            return ProjectInfo(project_id, "web", "acme", (), workspace_id="w1")

    runs = InMemoryRuns()
    runs.start_state = SessionState.STARTING
    parts.launcher = RunsAgentLauncher(runs, Projects(), clock=lambda: parts.now)
    agent = parts.agent()
    await started_for(agent)

    for wait in (30, 60, 120):
        session = list(runs.sessions)[-1]
        agent.sessions_changed({session})  # the service reports it starting
        await agent.settled()
        runs.fail_session(session, "The sandbox broke")
        agent.sessions_changed({session})
        await agent.settled()
        assert not (await agent.coordinator(ACME.key)).live
        starts = len(runs.started)

        parts.now += wait - 1
        with pytest.raises(StartRefused):
            await started_for(agent)
        assert len(runs.started) == starts, wait
        parts.now += 1
        await started_for(agent)
        assert len(runs.started) == starts + 1, wait
    await agent.close()


async def test_a_person_s_approval_starts_a_coordinator_s_master_after_a_failed_start(
    parts,
):
    """A coordinator's Master has no Start of its own: the approval of its request is its person's act, and starts it
    again at once, after a lasting refusal too. A start with no approver still waits for a change."""
    agent = parts.agent()
    await started_for(agent)
    parts.launcher.report(
        "session-5",
        AgentState.FAILED,
        error="No login of yours can run this profile",
        lasting=True,
    )
    agent.sessions_changed({"session-5"})
    await agent.settled()
    with pytest.raises(StartRefused):
        await started_for(agent)

    await agent.start_for(ACME, 13, WHY, by=ADA)
    await agent.settled()
    assert (await agent.coordinator(ACME.key)).live
    await agent.close()


async def test_a_resume_stopped_before_the_service_answers_is_no_longer_the_master_s():
    """A resumed session counts as its Master's from the start, but not once it is stopped (its person's Stop waits
    for the start; a stop inside the service may not): its agent gets no work tools."""
    parts = Parts(SETTINGS, replace(LIVE, live=False, session_id="session-3"))
    agent = parts.agent()
    seen: list[set[str]] = []
    launch = parts.launcher.launch

    async def slow(asked):
        seen.append(set(agent.sessions()))
        key = agent.person("usr_ada")
        async with agent._runtime(key).lock:
            await agent._stop(key)
        seen.append(set(agent.sessions()))
        return await launch(asked)

    parts.launcher.launch = slow
    await agent.start(by=ADA)
    await agent.settled()

    assert seen == [{"session-3"}, set()]
    await agent.close()
