from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_conversation_log import (
    InMemoryConversationLog,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_coordinator_places import (
    InMemoryCoordinatorPlaces,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_coordinator_threads import (
    InMemoryCoordinatorThreads,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_routed_waits import (
    InMemoryRoutedWaits,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.in_memory_task_agents import (
    InMemoryTaskAgents,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.log_open_items import (
    LogOpenItems,
)
from naas_abi_core.services.work.coordinators.domain.conversations import Conversations
from naas_abi_core.services.work.coordinators.domain.coordinators import (
    OFF,
    Coordinators,
)
from naas_abi_core.services.work.coordinators.domain.coordinators_test import Parts
from naas_abi_core.services.work.coordinators.domain.models import (
    CoordinatorConfig,
    CoordinatorNotFound,
    CoordinatorSettings,
    EntryKind,
    InvalidRequest,
    NewEntry,
    NewThread,
    Opener,
    OutOfScope,
    Place,
    ScopeProject,
    ScopeWorkspace,
    StartRefused,
    TaskView,
    ThreadEventKind,
    ThreadStatus,
    organisation_key,
    project_key,
    workspace_key,
)
from naas_abi_core.services.work.coordinators.domain.threads import (
    ThreadRefused,
    Threads,
    acting_place,
)
from naas_abi_core.services.work.runs.domain.models import SessionState

pytestmark = pytest.mark.anyio

WEB = project_key(3, "ann")
API = project_key(4, "ann")
DOCS = project_key(5, "ann")
ACME = workspace_key("w1", "ann")
GLOBEX = workspace_key("w2", "ann")
ORG = organisation_key("o1", "ann")
WEB_P = ScopeProject(3, "web", "acme", "w1")
API_P = ScopeProject(4, "api", "acme", "w1")
DOCS_P = ScopeProject(5, "docs", "globex", "w2")
WEB_PLACE = Place(WEB, "w1", "acme", "web", (WEB_P,), organisation_id="o1")
API_PLACE = Place(API, "w1", "acme", "api", (API_P,), organisation_id="o1")
DOCS_PLACE = Place(DOCS, "w2", "globex", "docs", (DOCS_P,), organisation_id="o1")
ACME_PLACE = Place(ACME, "w1", "acme", None, (WEB_P, API_P), organisation_id="o1")
GLOBEX_PLACE = Place(GLOBEX, "w2", "globex", None, (DOCS_P,), organisation_id="o1")
ORG_PLACE = Place(
    ORG,
    None,
    "",
    None,
    (WEB_P, API_P, DOCS_P),
    workspaces=(ScopeWorkspace("w1", "acme"), ScopeWorkspace("w2", "globex")),
    organisation_id="o1",
)
PLACES = (WEB_PLACE, API_PLACE, DOCS_PLACE, ACME_PLACE, GLOBEX_PLACE, ORG_PLACE)
ADA = Opener("Ada", "ann")  # the person of every coordinator here
AT = datetime(2026, 11, 17, 9, 0, tzinfo=UTC)
IDLE_STOP = 15 * 60
FIRST = "session-5"  # the first agent session the launcher starts


def task(task_id: int, project_id: int, title: str = "A task") -> TaskView:
    return TaskView(task_id, project_id, title, "in_progress", (), owner_id="ann")


class Setup(Parts):
    """Coordinators with threads: acme's web and api, globex's docs, their workspaces' and the organisation
    coordinator."""

    def __init__(self, *configs, settings=None):
        super().__init__(
            *(configs or (CoordinatorConfig(WEB, enabled=True),)), settings=settings
        )
        self.places = InMemoryCoordinatorPlaces(*PLACES)
        self.threads = InMemoryCoordinatorThreads()
        self.log = InMemoryConversationLog()
        self.items = LogOpenItems(self.log)
        self.tasks = InMemoryTaskAgents(
            [task(44, 3), task(45, 3), task(46, 4, "Api's"), task(47, 5, "Docs'")]
        )
        self.now = AT

    def build(self) -> tuple[Coordinators, Threads]:
        coordinators = self.coordinators()
        conversations = Conversations(
            self.log, coordinators, self.places, self.items, clock=lambda: self.now
        )
        return coordinators, Threads(
            self.threads,
            coordinators,
            conversations,
            self.log,
            self.places,
            self.tasks,
            clock=lambda: self.now,
        )

    def routed(self):
        """As `build`, with the waits routed: threads take their tasks' waits, hold up a wrap-up while holding one
        and hand them back at a Close; what they hold is their open items."""
        from naas_abi_core.services.work.coordinators.domain.routing import WaitRouting

        self.routing = None
        self.routed_waits = InMemoryRoutedWaits()
        self.items = LogOpenItems(
            self.log,
            held=lambda: self.routing.held() if self.routing else {},
            held_threads=lambda: self.routing.held_threads() if self.routing else {},
        )
        coordinators = self.coordinators()
        conversations = Conversations(
            self.log, coordinators, self.places, self.items, clock=lambda: self.now
        )
        self.routing = WaitRouting(
            coordinators,
            conversations,
            self.places,
            store=self.routed_waits,
            tasks=self.tasks,
            clock=lambda: self.now,
            settle=0,
            threads=self.threads,
        )
        coordinators.on_change(self.routing.coordinators_changed)
        threads = Threads(
            self.threads,
            coordinators,
            conversations,
            self.log,
            self.places,
            self.tasks,
            self.routing,
            clock=lambda: self.now,
        )
        threads.on_change(self.routing.threads_changed)
        return coordinators, threads, self.routing


@pytest.fixture
def setup():
    return Setup()


async def opened(
    threads,
    coordinators,
    key=WEB,
    title="Fix the CI",
    text="The CI fails: find why.",
    **given,
):
    thread = await threads.open(key, title, text, ADA, **given)
    await coordinators.settled()
    return thread


async def idle(setup, coordinators, session_id=FIRST, after=5.0):
    """Its agent's turn ends `after` seconds from now, and the agent session service says so."""
    setup.clock.now += after
    setup.launcher.report(session_id, SessionState.IDLE)
    coordinators.sessions_changed({session_id})
    await coordinators.settled()


# One chain per person


async def test_a_thread_follows_its_coordinator_s_person_s_tasks_alone(setup):
    setup.tasks.tasks[45] = replace(setup.tasks.tasks[45], owner_id="bob")
    coordinators, threads = setup.build()
    try:
        with pytest.raises(OutOfScope, match="#45 is not your person's task"):
            await opened(threads, coordinators, tasks=[44, 45])
        thread = await opened(threads, coordinators, tasks=[44])
        with pytest.raises(OutOfScope, match="#45 is not your person's task"):
            await threads.follow(thread, 45)
        with pytest.raises(OutOfScope, match="their own coordinators alone"):
            await threads.open(WEB, "Mine", "Go.", Opener("Bob", "bob"), tasks=[44])
        # An opener of no known person opens none on a coordinator.
        with pytest.raises(OutOfScope, match="their own coordinators alone"):
            await threads.open(WEB, "Mine", "Go.", Opener("Ada"), tasks=[44])
    finally:
        await coordinators.close()


async def test_a_task_handed_over_leaves_its_old_owner_s_threads_with_a_line_in_their_log(
    setup,
):
    coordinators, threads = setup.build()
    try:
        thread = await opened(threads, coordinators, tasks=[44, 45])
        setup.tasks.tasks[44] = replace(setup.tasks.tasks[44], owner_id="bob")

        await threads.handed_over(44, "bob")

        kept = await setup.threads.get(thread.id)
        assert kept.tasks == (45,) and kept.projects == thread.projects
        entries = (await threads._conversations.page(WEB, thread=thread.id))[0]
        assert (
            entries[-1].text
            == "Stopped following #44: it was handed over to another person."
        )
        assert entries[-1].task_id == 44
        await threads.handed_over(45, "ann")  # still ann's: nothing changes
        assert (await setup.threads.get(thread.id)).tasks == (45,)
    finally:
        await coordinators.close()


# Opening


async def test_a_thread_opens_on_a_coordinator_that_is_on_and_its_agent_starts_on_its_opening(
    setup,
):
    coordinators, threads = setup.build()

    thread = await opened(threads, coordinators, tasks=[44])

    assert (thread.key, thread.title, thread.projects, thread.tasks, thread.status) == (
        WEB,
        "Fix the CI",
        (3,),
        (44,),
        ThreadStatus.OPEN,
    )
    [launch] = setup.launcher.launches
    assert (launch.place, launch.run_id, launch.label) == (
        WEB_PLACE,
        "r1",
        "Thread · Fix the CI",
    )
    assert (launch.thread.thread, launch.thread.projects, launch.resume) == (
        thread,
        (WEB_P,),
        None,
    )
    session = await setup.sessions.get(WEB, thread.id)
    assert (session.live, session.thread_id, session.label) == (
        True,
        thread.id,
        "Thread · Fix the CI",
    )
    assert (
        await setup.sessions.get(WEB) is None
    )  # the coordinator's main session never started
    assert coordinators.live_sessions()[FIRST].thread_id == thread.id
    # Its opening is the thread's first entry, and the main chat says it opened.
    [first] = (await threads.page(WEB, thread.id))[0]
    assert (first.kind, first.text, first.author, first.thread_id) == (
        EntryKind.YOU,
        "The CI fails: find why.",
        "Ada",
        1,
    )
    [said] = setup.log._of(WEB)
    assert (
        said.kind,
        said.thread.event,
        said.thread.thread_id,
        said.thread.by,
        said.thread.by_you,
    ) == (
        EntryKind.THREAD,
        ThreadEventKind.OPENED,
        thread.id,
        "Ada",
        True,
    )
    assert said.text == 'Ada opened thread 1 "Fix the CI" on acme/web.'
    # Nothing waits to go in: its brief holds the opening.
    assert await setup.reasons.pending(WEB, thread.id) == []


async def test_a_thread_s_title_is_one_line_and_its_opening_is_said(setup):
    _coordinators, threads = setup.build()

    with pytest.raises(InvalidRequest, match="title"):
        await threads.open(WEB, "  ", "go", ADA)
    with pytest.raises(InvalidRequest, match="empty"):
        await threads.open(WEB, "Fix", " ", ADA)
    thread = await threads.open(WEB, "Fix\n  the   CI", "go", ADA)
    assert thread.title == "Fix the CI"


async def test_a_project_coordinator_s_thread_has_its_project_and_no_other(setup):
    _coordinators, threads = setup.build()

    with pytest.raises(OutOfScope, match="outside the scope of Coordinator · acme/web"):
        await threads.open(WEB, "Api too", "go", ADA, tasks=[46])
    with pytest.raises(InvalidRequest, match="99"):
        await threads.open(WEB, "Gone", "go", ADA, tasks=[99])
    assert setup.threads.threads == {} and setup.launcher.launches == []


async def test_a_workspace_s_thread_works_on_projects_it_names_within_the_workspace():
    setup = Setup(CoordinatorConfig(ACME, enabled=True))
    coordinators, threads = setup.build()

    with pytest.raises(InvalidRequest, match="Name the thread's projects or tasks"):
        await threads.open(ACME, "Anything", "go", ADA)
    with pytest.raises(OutOfScope):
        await threads.open(ACME, "Docs", "go", ADA, projects=[5])
    thread = await opened(threads, coordinators, key=ACME, projects=[4], tasks=[44])

    assert thread.projects == (4, 3)  # named first, then its tasks' projects
    [launch] = setup.launcher.launches
    assert (launch.place, launch.thread.projects) == (ACME_PLACE, (API_P, WEB_P))


# Which coordinator


async def test_two_projects_of_different_workspaces_land_on_the_organisation_coordinator():
    setup = Setup(
        CoordinatorConfig(ACME, enabled=True),
        CoordinatorConfig(ORG, enabled=True),
    )
    coordinators, threads = setup.build()

    thread = await opened(threads, coordinators, key=None, tasks=[44, 47])

    assert (thread.key, thread.projects) == (ORG, (3, 5))
    [launch] = setup.launcher.launches
    assert launch.thread.projects == (WEB_P, DOCS_P)


async def test_two_projects_of_one_workspace_land_on_its_coordinator_when_on_else_on_the_organisation_s():
    org = CoordinatorConfig(ORG, enabled=True)
    setup = Setup(CoordinatorConfig(ACME, enabled=True), org)
    coordinators, threads = setup.build()
    assert await threads.cover((3, 4), person="ann") == ACME

    setup = Setup(
        CoordinatorConfig(ACME, enabled=False),
        CoordinatorConfig(WEB, enabled=True),
        org,
    )
    coordinators, threads = setup.build()
    thread = await opened(threads, coordinators, key=None, projects=[3, 4])
    assert (thread.key, thread.projects) == (ORG, (3, 4))


async def test_one_project_lands_on_its_own_coordinator_first():
    setup = Setup(
        CoordinatorConfig(WEB, enabled=True), CoordinatorConfig(ACME, enabled=True)
    )
    _coordinators, threads = setup.build()

    assert await threads.cover((3,), person="ann") == WEB
    assert await threads.cover((4,), person="ann") == ACME  # api's own is off


async def test_with_no_covering_coordinator_on_opening_is_refused_naming_which_to_switch_on():
    setup = Setup(CoordinatorConfig(WEB, enabled=False))
    _coordinators, threads = setup.build()

    with pytest.raises(ThreadRefused) as refused:
        await threads.open(None, "Fix", "go", ADA, projects=[4])
    assert str(refused.value) == (
        "No coordinator covering acme/api is on: switch on the coordinator of acme/api, the coordinator of acme "
        "or the organisation coordinator."
    )
    with pytest.raises(ThreadRefused, match="switch on the organisation coordinator"):
        await threads.cover((3, 5), person="ann")
    with pytest.raises(InvalidRequest, match="no project 9"):
        await threads.cover((9,), person="ann")
    assert setup.threads.threads == {}


# Its agent's runtime


async def test_two_threads_run_at_once_stop_when_idle_and_resume_their_own_conversation(
    setup,
):
    coordinators, threads = setup.build()
    first = await opened(threads, coordinators, title="One")
    second = await opened(threads, coordinators, title="Two")
    assert [launch.run_id for launch in setup.launcher.launches] == ["r1", "r2"]
    one, two = (
        (await setup.sessions.get(WEB, first.id)),
        (await setup.sessions.get(WEB, second.id)),
    )
    assert (one.session_id, two.session_id) == ("session-5", "session-6")
    for key, thread in ((one, first), (two, second)):
        await setup.log.add(_reply(thread.id))  # each answered its opening
    await idle(setup, coordinators, "session-5")
    await idle(setup, coordinators, "session-6")

    setup.clock.now += IDLE_STOP
    await coordinators.tick()

    assert not (await setup.sessions.get(WEB, first.id)).live
    assert not (await setup.sessions.get(WEB, second.id)).live
    assert set(setup.launcher.stops) == {"session-5", "session-6"}

    await threads.message(WEB, first.id, "Ada", "And the lint?", "ann")
    await coordinators.settled()
    *_, again = setup.launcher.launches
    assert (again.resume, again.thread.thread.id, again.run_id) == (
        "session-5",
        first.id,
        "r3",
    )
    await idle(setup, coordinators, "session-5")
    assert setup.launcher.briefs[-1] == ("session-5", "From Ada:\n\nAnd the lint?")
    assert not (await setup.sessions.get(WEB, second.id)).live  # the other sleeps on


async def test_only_its_person_s_own_message_starts_again_a_thread_s_agent_refused_for_good(
    setup,
):
    """A thread's agent that never starts, in a way a retry cannot clear: a message written for its person but not in
    person (an agent's session key, a personal API key) queues and starts nothing; their own message starts it."""
    coordinators, threads = setup.build()
    setup.launcher.refusing = "No login of yours can run this profile"
    thread = await opened(threads, coordinators)
    coordinators.sessions_changed({"session-5"})
    await coordinators.settled()
    assert len(setup.launcher.launches) == 1

    setup.launcher.refusing = None
    await threads.message(WEB, thread.id, "Ada", "Any news?", "ann", in_person=False)
    await coordinators.settled()
    assert len(setup.launcher.launches) == 1

    await threads.message(WEB, thread.id, "Ada", "Try again.", "ann")
    await coordinators.settled()
    assert len(setup.launcher.launches) == 2


async def test_a_thread_with_a_message_it_hasn_t_answered_doesn_t_stop(setup):
    coordinators, threads = setup.build()
    thread = await opened(threads, coordinators)
    await idle(setup, coordinators)

    setup.clock.now += IDLE_STOP
    await coordinators.tick()

    assert (await setup.sessions.get(WEB, thread.id)).live  # its opening is unanswered
    await setup.log.add(_reply(thread.id))
    setup.clock.now += IDLE_STOP
    await coordinators.tick()
    assert not (await setup.sessions.get(WEB, thread.id)).live


async def test_thread_agents_are_adopted_after_a_restart(setup):
    coordinators, threads = setup.build()
    thread = await opened(threads, coordinators)
    await coordinators.close()

    again, _ = setup.build()
    await again.adopt()

    assert again.live_sessions()[FIRST].thread_id == thread.id
    assert again.thread_runs()[thread.id].live
    await again.close()


async def test_a_thread_opens_only_on_a_coordinator_that_is_on():
    setup = Setup(CoordinatorConfig(WEB, enabled=False))
    _coordinators, threads = setup.build()

    with pytest.raises(StartRefused, match="Its coordinator is off"):
        await threads.open(WEB, "Fix", "go", ADA)


async def test_switching_the_coordinator_off_stops_its_threads_agents_which_stay_open(
    setup,
):
    coordinators, threads = setup.build()
    thread = await opened(threads, coordinators)

    await coordinators.configure(CoordinatorConfig(WEB, enabled=False), by="ann")

    assert not (await setup.sessions.get(WEB, thread.id)).live
    assert (await threads.get(thread.id)).status is ThreadStatus.OPEN
    with pytest.raises(StartRefused, match=OFF):
        await threads.message(WEB, thread.id, "Ada", "Still there?", "ann")
    assert await setup.reasons.pending(WEB, thread.id) == []
    assert [e.text for e in (await threads.page(WEB, thread.id))[0]] == [
        "The CI fails: find why."
    ]

    await coordinators.configure(CoordinatorConfig(WEB, enabled=True), by="ann")
    await threads.message(WEB, thread.id, "Ada", "Back on.", "ann")
    await coordinators.settled()
    assert (await setup.sessions.get(WEB, thread.id)).live


# The cap


async def test_the_seventh_open_thread_is_refused_naming_the_open_ones(setup):
    coordinators, threads = setup.build()
    for n in range(6):
        await opened(threads, coordinators, title=f"T{n}")

    with pytest.raises(ThreadRefused) as refused:
        await threads.open(WEB, "Seventh", "go", ADA)

    assert (
        "Coordinator · acme/web has 6 open threads, as many as Settings → Coordinators allows (6)"
        in str(refused.value)
    )
    assert 'Open: 1 "T0"; 2 "T1"' in str(refused.value)
    # Wrapped-up and closed threads don't count.
    await threads.close(WEB, 1, "Ada", "ann")
    await opened(threads, coordinators, title="Seventh")


async def test_the_setting_changes_the_cap():
    setup = Setup(settings=CoordinatorSettings(max_open_threads=2))
    coordinators, threads = setup.build()
    await opened(threads, coordinators, title="One")
    await opened(threads, coordinators, title="Two")

    with pytest.raises(ThreadRefused, match=r"allows \(2\)"):
        await threads.open(WEB, "Three", "go", ADA)

    with pytest.raises(InvalidRequest, match="from 1 to 50"):
        await coordinators.configure_settings(CoordinatorSettings(max_open_threads=0))
    await coordinators.configure_settings(CoordinatorSettings(max_open_threads=3))
    await opened(threads, coordinators, title="Three")


# Following tasks


async def test_one_open_thread_per_task(setup):
    coordinators, threads = setup.build()
    first = await opened(threads, coordinators, title="One", tasks=[44])

    with pytest.raises(ThreadRefused) as refused:
        await threads.open(WEB, "Two", "go", ADA, tasks=[44])
    assert (
        str(refused.value)
        == '#44 is followed by thread 1 "One": a task is followed by one open thread at most.'
    )

    second = await opened(threads, coordinators, title="Two")
    with pytest.raises(ThreadRefused, match='thread 1 "One"'):
        await threads.follow(second, 44)
    await threads.wrap_up(first, "Done.")
    second, entry = await threads.follow(second, 44)
    assert second.tasks == (44,)
    assert (entry.kind, entry.text, entry.thread_id) == (
        EntryKind.ACTION,
        'Followed #44 "A task".',
        second.id,
    )


async def test_following_a_task_of_another_project_of_the_scope_adds_the_project():
    setup = Setup(CoordinatorConfig(ACME, enabled=True))
    coordinators, threads = setup.build()
    thread = await opened(threads, coordinators, key=ACME, tasks=[44])

    thread, entry = await threads.follow(thread, 46)

    assert (thread.projects, thread.tasks) == ((3, 4), (44, 46))
    assert (
        entry.text
        == "Followed #46 \"Api's\". Its project acme/api joins this thread's projects."
    )
    assert (await threads.follow(thread, 46))[1] is None  # again: nothing changes
    with pytest.raises(OutOfScope, match="outside your coordinator's scope"):
        await threads.follow(thread, 47)
    thread, entry = await threads.unfollow(thread, 44)
    assert (thread.tasks, thread.projects, entry.text) == (
        (46,),
        (3, 4),
        "Stopped following #44.",
    )
    with pytest.raises(InvalidRequest, match="doesn't follow #44"):
        await threads.unfollow(thread, 44)


async def test_follow_and_unfollow_racing_a_close_or_a_wrap_up_change_nothing():
    setup = Setup(CoordinatorConfig(ACME, enabled=True))
    coordinators, threads = setup.build()
    thread = await opened(threads, coordinators, key=ACME, tasks=[44])
    seen = thread  # as the agent's command read it, before the owner's Close took the thread's lock
    await threads.close(ACME, thread.id, "Ada", "ann")
    logged = await setup.log.page(ACME, None, 100, thread.id)

    with pytest.raises(
        InvalidRequest, match=f"^Thread {thread.id} is closed already.$"
    ):
        await threads.follow(seen, 46)
    with pytest.raises(InvalidRequest, match="closed already"):
        await threads.unfollow(seen, 44)

    after = await threads.get(thread.id)
    assert (after.tasks, after.projects) == ((44,), (3,))
    assert (
        await setup.log.page(ACME, None, 100, thread.id) == logged
    )  # no follow logged in a closed thread
    other = await opened(threads, coordinators, key=ACME, title="Other", tasks=[45])
    await threads.wrap_up(other, "Done.")
    with pytest.raises(InvalidRequest, match="wrapped up already"):
        await threads.follow(other, 46)


async def test_a_thread_acts_on_its_own_projects_alone():
    place = ACME_PLACE
    thread = replace(await InMemoryCoordinatorThreads().add(_new(ACME, (4,))))

    assert acting_place(place, thread).projects == (API_P,)
    assert acting_place(place, thread).key == ACME


# Ending


async def test_wrap_up_stops_the_thread_and_tells_the_main_chat_without_waking_the_coordinator(
    setup,
):
    coordinators, threads = setup.build()
    thread = await opened(threads, coordinators, tasks=[44])

    with pytest.raises(InvalidRequest, match="summary"):
        await threads.wrap_up(thread, " ")
    wrapped, entry = await threads.wrap_up(thread, "Green again: #44 lands.")

    assert (wrapped.status, wrapped.summary, wrapped.ended_at) == (
        ThreadStatus.WRAPPED_UP,
        "Green again: #44 lands.",
        AT,
    )
    assert not (await setup.sessions.get(WEB, thread.id)).live
    assert (
        entry.kind,
        entry.thread_id,
        entry.thread.event,
        entry.thread.summary,
        entry.thread.by_you,
    ) == (
        EntryKind.THREAD,
        None,
        ThreadEventKind.WRAPPED_UP,
        "Green again: #44 lands.",
        False,
    )
    assert entry.unread
    # The coordinator's main session never woke for it.
    assert (
        await setup.sessions.get(WEB) is None and await setup.reasons.pending(WEB) == []
    )
    with pytest.raises(InvalidRequest, match="wrapped up already"):
        await threads.wrap_up(wrapped, "Again.")


async def test_writing_in_a_wrapped_up_thread_opens_it_again_in_the_same_conversation(
    setup,
):
    coordinators, threads = setup.build()
    thread = await opened(threads, coordinators)
    await threads.wrap_up(thread, "Done.")

    await threads.message(WEB, thread.id, "Ada", "One more thing.", "ann")
    await coordinators.settled()

    assert (await threads.get(thread.id)).status is ThreadStatus.OPEN
    *_, again = setup.launcher.launches
    assert again.resume == FIRST


async def test_reopening_is_refused_when_the_cap_is_full_or_a_task_has_another_open_thread():
    setup = Setup(settings=CoordinatorSettings(max_open_threads=1))
    coordinators, threads = setup.build()
    first = await opened(threads, coordinators, title="One", tasks=[44])
    await threads.close(WEB, first.id, "Ada", "ann")
    second = await opened(threads, coordinators, title="Two", tasks=[44])

    with pytest.raises(
        ThreadRefused, match="Thread 1 can't open again: .* open threads"
    ):
        await threads.message(WEB, first.id, "Ada", "Back?", "ann")

    await coordinators.configure_settings(CoordinatorSettings(max_open_threads=3))
    with pytest.raises(
        ThreadRefused,
        match='Thread 1 can\'t open again: #44 is followed by thread 2 "Two"',
    ):
        await threads.message(WEB, first.id, "Ada", "Back?", "ann")
    await threads.close(WEB, second.id, "Ada", "ann")
    await threads.message(WEB, first.id, "Ada", "Back?", "ann")
    assert (await threads.get(first.id)).is_open


async def test_close_stops_the_thread_and_logs_a_closed_entry(setup):
    coordinators, threads = setup.build()
    thread = await opened(threads, coordinators, tasks=[44])

    closed = await threads.close(WEB, thread.id, "Ada", "ann")

    assert closed.status is ThreadStatus.CLOSED
    assert not (await setup.sessions.get(WEB, thread.id)).live
    *_, entry = setup.log._of(WEB)
    assert (entry.thread.event, entry.thread.by, entry.thread.by_you, entry.text) == (
        ThreadEventKind.CLOSED,
        "Ada",
        True,
        'Ada closed thread 1 "Fix the CI".',
    )
    assert not entry.unread
    assert (
        await threads.close(WEB, thread.id, "Ada", "ann") == closed
    )  # again: as it is
    with pytest.raises(CoordinatorNotFound):
        await threads.close(API, thread.id, "Ada", "ann")  # through another coordinator


async def test_another_person_neither_writes_in_a_thread_nor_closes_it(setup):
    coordinators, threads = setup.build()
    thread = await opened(threads, coordinators, tasks=[44])
    entries = len(setup.log._of(WEB))

    with pytest.raises(OutOfScope, match="their own coordinators alone"):
        await threads.message(WEB, thread.id, "Bob", "Stop that.", "bob")
    with pytest.raises(OutOfScope, match="their own coordinators alone"):
        await threads.close(WEB, thread.id, "Bob", "bob")

    assert (await threads.get(thread.id)).status is ThreadStatus.OPEN
    assert len(setup.log._of(WEB)) == entries
    await coordinators.close()


async def test_a_thread_that_holds_a_wait_isn_t_wrapped_up_and_its_close_hands_it_back(
    setup,
):
    """The seam routing fills: threads take no wait here."""
    calls = []

    class Waits:
        async def check_wrap_up(self, thread):
            raise ThreadRefused(
                "Thread 1 holds the wait of #44: settle or escalate it first."
            )

        async def closed(self, thread):
            calls.append(thread.id)

    coordinators, plain = setup.build()
    threads = Threads(
        setup.threads,
        coordinators,
        plain._conversations,
        setup.log,
        setup.places,
        setup.tasks,
        Waits(),
    )
    thread = await opened(threads, coordinators)

    with pytest.raises(ThreadRefused, match="holds the wait"):
        await threads.wrap_up(thread, "Done.")
    await threads.close(WEB, thread.id, "Ada", "ann")
    assert calls == [thread.id]


# Places gone


async def test_a_thread_loses_a_project_removed_and_closes_with_none_left():
    setup = Setup(CoordinatorConfig(ACME, enabled=True))
    coordinators, threads = setup.build()
    thread = await opened(threads, coordinators, key=ACME, projects=[3, 4])
    await threads.board()  # names read once

    setup.places.places_by_key[ACME.scope] = replace(ACME_PLACE, projects=(WEB_P,))
    setup.places.places_by_key[ORG.scope] = replace(ORG_PLACE, projects=(WEB_P, DOCS_P))
    await threads.prune()

    kept = await threads.get(thread.id)
    assert (kept.projects, kept.status) == ((3,), ThreadStatus.OPEN)
    *_, said = (await threads.page(ACME, thread.id))[0]
    assert (
        said.text
        == "acme/api is gone from this thread's scope: removed, or moved to another workspace."
    )

    setup.places.places_by_key[ACME.scope] = replace(ACME_PLACE, projects=())
    await threads.prune()
    await coordinators.settled()
    assert (await threads.get(thread.id)).status is ThreadStatus.CLOSED
    assert not (await setup.sessions.get(ACME, thread.id)).live
    *_, entry = setup.log._of(ACME)
    assert (entry.thread.by, entry.thread.by_you) == ("work", False)
    assert (
        entry.text == 'Work closed thread 1 "Fix the CI": none of its projects is left.'
    )


async def test_a_thread_whose_coordinator_is_gone_closes(setup):
    coordinators, threads = setup.build()
    thread = await opened(threads, coordinators)

    del setup.places.places_by_key[WEB.scope]
    await threads.prune()

    assert (await threads.get(thread.id)).status is ThreadStatus.CLOSED


# Reading


async def test_threads_are_listed_open_first_then_wrapped_up_then_closed_with_unread_and_their_run(
    setup,
):
    coordinators, threads = setup.build()
    one = await opened(threads, coordinators, title="One")
    two = await opened(threads, coordinators, title="Two")
    three = await opened(threads, coordinators, title="Three")
    await threads.close(WEB, one.id, "Ada", "ann")
    await threads.wrap_up(two, "Done.")
    await setup.log.add(_reply(three.id))

    listed = await threads.listed(WEB)

    assert [(v.thread.title, v.thread.status) for v in listed] == [
        ("Three", ThreadStatus.OPEN),
        ("Two", ThreadStatus.WRAPPED_UP),
        ("One", ThreadStatus.CLOSED),
    ]
    assert (listed[0].tally.unread, listed[0].run.live, listed[0].run.session_id) == (
        1,
        True,
        "session-7",
    )
    assert [str(p) for p in listed[0].projects] == ["acme/web"]
    with pytest.raises(OutOfScope, match="their own coordinators alone"):
        await threads.mark_read(WEB, three.id, 10_000, "bob")
    view = await threads.mark_read(WEB, three.id, 10_000, "ann")
    assert view.tally.unread == 0
    assert set(await threads.board()) == {WEB}


async def test_listing_with_a_limit_keeps_the_open_ones_and_the_latest_ended_alone(
    setup,
):
    """The `threads` view: the open ones, then the latest ended first, only that many viewed."""
    coordinators, threads = setup.build()
    one = await opened(threads, coordinators, title="One")
    two = await opened(threads, coordinators, title="Two")
    three = await opened(threads, coordinators, title="Three")
    await opened(threads, coordinators, title="Four")
    await threads.wrap_up(one, "Done.")  # ended first
    setup.now += timedelta(minutes=1)
    await threads.close(WEB, three.id, "Ada", "ann")
    setup.now += timedelta(minutes=1)
    await threads.wrap_up(two, "Done too.")  # ended last

    listed = await threads.listed(WEB, ended=2)

    assert [v.thread.title for v in listed] == ["Four", "Two", "Three"]
    assert await threads.ended_count(WEB) == 3


def _reply(thread_id: int):
    return NewEntry(
        WEB, EntryKind.REPLY, "On it.", AT + timedelta(minutes=1), thread_id=thread_id
    )


def _new(key, projects):
    return NewThread(key, "T", "go", ADA, projects, (), AT)


async def test_a_prune_soon_runs_in_the_background(setup):
    coordinators, threads = setup.build()
    thread = await opened(threads, coordinators)
    del setup.places.places_by_key[WEB.scope]

    threads.prune_soon()
    await threads.settled()

    assert (await threads.get(thread.id)).status is ThreadStatus.CLOSED
    await threads.stop()


# Races and edges


async def test_a_live_thread_agent_is_no_state_of_its_coordinator(setup):
    coordinators, threads = setup.build()
    from naas_abi_core.services.work.coordinators.domain.coordinators_test import woken

    await woken(coordinators, key=WEB)
    await coordinators.stop(WEB, "ann")
    thread = await opened(threads, coordinators)

    [state] = [s for s in await coordinators.states(person="ann") if s.key == WEB]
    assert (state.live, state.session_id) == (False, None)
    assert (await coordinators.state(WEB)).live is False
    assert coordinators.thread_runs()[thread.id].live


async def test_a_reopening_whose_agent_can_t_take_the_message_leaves_the_thread_as_it_was(
    setup,
):
    coordinators, threads = setup.build()
    thread = await opened(threads, coordinators, tasks=[44])
    await threads.wrap_up(thread, "Done.")
    wrapped = await threads.get(thread.id)

    async def refused(*args, **kwargs):
        raise StartRefused("The agent session service did not answer.")

    coordinators.wake_thread = (
        refused  # the service stopped answering between the checks and the start
    )
    with pytest.raises(StartRefused, match="did not answer"):
        await threads.message(WEB, thread.id, "Ada", "One more thing.", "ann")

    assert (
        await threads.get(thread.id) == wrapped
    )  # not open: no slot of the cap, task 44 free
    assert "One more thing." not in [
        e.text for e in (await threads.page(WEB, thread.id))[0]
    ]  # nothing kept
    other = await threads.open(WEB, "Other", "go", ADA, tasks=[44])
    assert other.tasks == (44,)


async def test_a_message_that_reopens_a_thread_while_its_wrap_up_stops_the_agent_goes_in():
    import asyncio

    setup = Setup()
    coordinators, threads = setup.build()
    thread = await opened(threads, coordinators)
    await setup.log.add(_reply(thread.id))
    stopping, release = asyncio.Event(), asyncio.Event()
    plain_stop = setup.launcher.stop

    async def slow_stop(session_id):
        stopping.set()
        await release.wait()
        return await plain_stop(session_id)

    setup.launcher.stop = slow_stop
    wrapping = asyncio.create_task(threads.wrap_up(thread, "Done."))
    await stopping.wait()
    writing = asyncio.create_task(
        threads.message(WEB, thread.id, "Ada", "Wait, one more thing.", "ann")
    )
    await asyncio.sleep(0.01)
    assert not writing.done()  # it waits for the stop
    release.set()
    await wrapping
    await writing
    await coordinators.settled()

    assert (await threads.get(thread.id)).is_open
    *_, again = setup.launcher.launches
    assert (again.thread.thread.id, again.resume) == (thread.id, FIRST)
    assert (await setup.sessions.get(WEB, thread.id)).live
    pending = await setup.reasons.pending(WEB, thread.id)
    sent = [text for _, text in setup.launcher.briefs]
    assert [r.text for r in pending] + sent == ["From Ada:\n\nWait, one more thing."]


async def test_a_wrap_up_waits_for_a_message_not_typed_in_yet(setup):
    coordinators, threads = setup.build()
    thread = await opened(
        threads, coordinators
    )  # working on its brief: nothing goes in yet
    await threads.message(WEB, thread.id, "Ada", "Also the lint.", "ann")

    with pytest.raises(InvalidRequest, match="hasn't reached you yet"):
        await threads.wrap_up(thread, "Done.")
    assert (await threads.get(thread.id)).is_open


async def test_reopening_drops_the_last_wrap_up_s_summary_and_end(setup):
    coordinators, threads = setup.build()
    thread = await opened(threads, coordinators)
    await threads.wrap_up(thread, "Done.")

    await threads.message(WEB, thread.id, "Ada", "One more thing.", "ann")

    reopened = await threads.get(thread.id)
    assert (reopened.status, reopened.summary, reopened.ended_at) == (
        ThreadStatus.OPEN,
        "",
        None,
    )
    *_, card = setup.log._of(WEB)
    assert card.thread.summary == "Done."  # the main chat's card keeps it


async def test_following_stops_at_the_most_tasks_and_projects_a_thread_holds(
    monkeypatch,
):
    import naas_abi_core.services.work.coordinators.domain.threads as module

    setup = Setup(CoordinatorConfig(ACME, enabled=True))
    coordinators, threads = setup.build()
    thread = await opened(threads, coordinators, key=ACME, tasks=[44])
    monkeypatch.setattr(module, "MAX_THREAD_TASKS", 2)
    monkeypatch.setattr(module, "MAX_THREAD_PROJECTS", 1)

    with pytest.raises(InvalidRequest, match="up to 1 projects"):
        await threads.follow(thread, 46)  # api would be its second project
    thread, _ = await threads.follow(thread, 45)
    with pytest.raises(
        InvalidRequest, match="follows 2 tasks, the most a thread follows"
    ):
        await threads.follow(thread, 46)
    assert (await threads.get(thread.id)).tasks == (44, 45)


async def test_a_close_the_service_didn_t_answer_is_no_failed_agent(setup):
    coordinators, threads = setup.build()
    thread = await opened(threads, coordinators)
    setup.launcher.answers = False  # the agent session service stops answering

    await threads.close(WEB, thread.id, "Ada", "ann")

    run = coordinators.thread_runs()[thread.id]
    assert (run.live, run.stop_unanswered, run.failed) == (False, True, False)
    assert "did not answer" in run.error


async def test_a_message_in_a_thread_waits_as_a_message(setup):
    """It goes in before what else waits for the thread's agent."""
    coordinators, threads = setup.build()
    thread = await opened(threads, coordinators)  # its agent works on its opening

    await threads.message(WEB, thread.id, "Ada", "And this.", "ann")

    assert [
        (r.message, r.task_id) for r in await setup.reasons.pending(WEB, thread.id)
    ] == [(True, None)]
