import dataclasses
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from naas_abi_core.services.work.board.adapters.secondary.in_memory_archive_rules import (
    InMemoryArchiveRules,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_board_settings import (
    InMemoryBoardSettings,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_column_sessions import (
    InMemoryColumnSessions,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_landing_status import (
    InMemoryLandingStatus,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_project_labels import (
    InMemoryProjectLabels,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_task_links import (
    InMemoryTaskLinks,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_task_note_repository import (
    InMemoryTaskNoteRepository,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_task_repository import (
    InMemoryTaskRepository,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_workflow_source import (
    InMemoryWorkflowSource,
)
from naas_abi_core.services.work.board.domain.board import TaskBoard
from naas_abi_core.services.work.board.domain.conductor import Conductor
from naas_abi_core.services.work.board.domain.models import (
    AfterHold,
    AfterKind,
    InvalidTask,
    LinkView,
    SubtaskDraft,
    TaskLink,
    TaskNotFound,
)
from naas_abi_core.services.work.board.domain.task_order import LinkWaits, TaskOrder

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 11, 17, 9, 0, tzinfo=UTC)
WEB, API, PAPER = 10, 20, 30
READY, IN_PROGRESS, REVIEW, QA, DONE = "ready", "in_progress", "review", "qa", "done"
STARTS, LANDS = AfterKind.STARTS, AfterKind.LANDS


class Projects:
    async def ids(self):
        return [WEB, API, PAPER]

    async def exists(self, project_id):
        return True

    async def is_git(self, project_id):
        return True


def world(clock=None):
    clock = clock or [T0]
    source = InMemoryWorkflowSource()
    board = TaskBoard(
        InMemoryTaskRepository(),
        InMemoryTaskNoteRepository(),
        Projects(),
        InMemoryArchiveRules(),
        InMemoryBoardSettings(),
        source,
        clock=lambda: clock[0],
    )
    status = InMemoryLandingStatus()
    labels = InMemoryProjectLabels(
        [
            (WEB, "acme", "web"),
            (API, "demo", "docs"),
            (PAPER, "demo", "paper"),
        ]
    )
    links = InMemoryTaskLinks()
    sessions = InMemoryColumnSessions()
    order = TaskOrder(
        board, links, status, labels, clock=lambda: clock[0], sessions=sessions
    )
    conductor = Conductor(board, status, order=order)
    lifts, changes = [], []
    order.on_lift(lambda task, kind, link: lifts.append((task.id, kind)))
    order.on_change(lambda: changes.append(1))
    return SimpleNamespace(
        board=board,
        workflows=source,
        status=status,
        order=order,
        links=links,
        sessions=sessions,
        conductor=conductor,
        clock=clock,
        lifts=lifts,
        changes=changes,
    )


@pytest.fixture
def w():
    return world()


async def all_links(w):
    """Every link of the projects' tasks."""
    return [
        link
        for project in (WEB, API, PAPER)
        for link in await w.links.of_project(project)
    ]


async def settled(w):
    for _ in range(3):
        await w.order.settled()
        await w.conductor.settled()


async def new(w, project_id, title, stage=READY, **options):
    return await w.board.create(project_id, title, stage=stage, **options)


async def lands(w, task):
    """What landing does once the task is in Done: its branch landed."""
    await w.status.built(task.id, f"work/{task.id}-x")
    await w.board.move(task.id, DONE)
    await w.status.landing(task.id, "landed", "main", f"commit{task.id}", w.clock[0])
    await w.board.landed(task.id)
    w.order.task_landed(task.id)
    await settled(w)


async def notes(w, task):
    return [(note.author, note.body) for note in await w.board.notes(task.id)]


async def test_a_task_comes_after_a_task_of_another_customer_named_with_its_project(w):
    api = await new(w, API, "The API")
    client = await new(w, WEB, "Its client")

    links = await w.order.add(client.id, api.id)

    assert links == [LinkView(api.id, STARTS, False, "The API", "demo / docs")]
    assert await w.order.links(client.id) == links
    assert (await w.order.states([api]))[api.id].before == (
        LinkView(client.id, STARTS, False, "Its client", "acme / web"),
    )
    assert await notes(w, client) == []  # yours: nothing to say
    assert w.changes


async def test_linking_on_your_behalf_says_who_did_on_the_task(w):
    api, client = await new(w, API, "The API"), await new(w, WEB, "Its client")

    await w.order.add(client.id, api.id, LANDS, by="The organisation coordinator")
    assert await w.order.remove(client.id, api.id, by="The web coordinator") is True
    assert (
        await w.order.remove(client.id, api.id, by="The web coordinator") is False
    )  # none left: no second note

    assert await notes(w, client) == [
        (
            "work",
            f"The organisation coordinator linked #{client.id} to land after #{api.id}.",
        ),
        (
            "work",
            f"The web coordinator removed the link that had #{client.id} come after #{api.id}.",
        ),
    ]
    assert await w.order.links(client.id) == []


async def test_linking_again_says_whether_it_changed_and_a_new_kind_keeps_who_linked_it_first(
    w,
):
    api, client = await new(w, API, "The API"), await new(w, WEB, "Its client")
    assert (
        await w.order.link(client.id, api.id, by="The organisation coordinator") is True
    )
    w.clock[0] = T0.replace(hour=10)

    assert (
        await w.order.link(client.id, api.id, by="The web coordinator") is False
    )  # the same link: nothing written
    assert await w.order.link(client.id, api.id, LANDS, by="you") is True

    [link] = await w.links.of_task(client.id)
    assert (link.kind, link.created_at, link.by) == (
        LANDS,
        T0,
        "The organisation coordinator",
    )
    assert await notes(w, client) == [
        (
            "work",
            f"The organisation coordinator linked #{client.id} to come after #{api.id}.",
        ),
    ]


async def test_a_starts_after_link_is_refused_while_the_build_it_would_hold_runs(w):
    api, client = await new(w, API, "The API"), await new(w, WEB, "Its client")
    await w.board.move(client.id, IN_PROGRESS)
    w.sessions.record(client.id, "builder", IN_PROGRESS, T0, live=True)

    with pytest.raises(
        InvalidTask,
        match=f"^#{client.id}'s build is running: stop it first, or link it to land after.$",
    ):
        await w.order.add(client.id, api.id)
    assert await w.order.links(client.id) == []
    assert await w.order.add(
        client.id, api.id, LANDS
    )  # holds nothing in In progress: the build goes on
    with pytest.raises(
        InvalidTask, match="build is running"
    ):  # nor may the link become one that would hold it
        await w.order.add(client.id, api.id, STARTS)

    w.sessions.clear(client.id)
    w.sessions.record(
        client.id, "builder", IN_PROGRESS, T0, live=False
    )  # it ended: nothing runs
    await w.order.add(client.id, api.id, STARTS)
    assert (await w.order.hold(client.id)).kind is STARTS


async def test_a_starts_after_link_is_refused_while_a_subtask_of_the_task_builds(w):
    api = await new(w, API, "The API")
    parent = await new(w, WEB, "Big job", stage="scoping")
    [first, _] = await w.board.split(
        parent.id, [SubtaskDraft("A"), SubtaskDraft("B", after_drafts=(0,))]
    )
    await w.board.move(parent.id, READY)
    await w.board.move(parent.id, IN_PROGRESS)
    await settled(w)
    assert (
        await w.board.task(first.id)
    ).stage == IN_PROGRESS  # released: its builder runs
    w.sessions.record(first.id, "builder", IN_PROGRESS, T0, live=True)

    with pytest.raises(InvalidTask, match=f"#{parent.id}'s build is running"):
        await w.order.add(parent.id, api.id)


async def test_a_link_is_refused_while_the_landing_it_would_hold_is_under_way(w):
    api, client = await new(w, API, "The API"), await new(w, WEB, "Its client")
    await w.status.built(client.id, f"work/{client.id}-x")
    await w.board.move(client.id, DONE)
    await w.status.landing(client.id, "landing", "main")

    with pytest.raises(
        InvalidTask,
        match=f"^#{client.id} is landing: stop its landing first, or link it once the landing has ended.$",
    ):
        await w.order.add(client.id, api.id, LANDS)
    await w.status.landing(client.id, "failed", "main", error="conflict")
    w.sessions.record(
        client.id, "lander", DONE, T0, live=True
    )  # its landing agent works on it
    with pytest.raises(InvalidTask, match="is landing"):
        await w.order.add(client.id, api.id)

    w.sessions.clear(client.id)
    await w.order.add(
        client.id, api.id
    )  # its landing failed and nothing runs: the link holds it
    assert (await w.order.hold(client.id)).kind is LANDS


async def test_a_loop_through_projects_is_refused_with_the_way_round(w):
    lib, api, client = (
        await new(w, PAPER, "Lib"),
        await new(w, API, "API"),
        await new(w, WEB, "Client"),
    )
    await w.order.add(api.id, lib.id)
    await w.order.add(client.id, api.id, LANDS)

    with pytest.raises(
        InvalidTask,
        match=f"#{lib.id} can't come after #{client.id}: #{client.id} comes after #{api.id}, which comes after #{lib.id}",
    ):
        await w.order.add(lib.id, client.id)
    with pytest.raises(TaskNotFound):
        await w.order.add(client.id, 999)


async def test_a_task_moved_to_build_early_waits_without_its_build_and_starts_once_the_other_lands(
    w,
):
    api = await new(w, API, "The API")
    client = await new(w, WEB, "Its client")
    await w.order.add(client.id, api.id)

    await w.board.move(client.id, IN_PROGRESS)
    await settled(w)

    assert await w.order.hold(client.id) == AfterHold(
        STARTS, (api.id,), f"Waits for #{api.id} (demo / docs) to land"
    )
    assert await w.order.waits(client.id) == LinkWaits(
        starts=f"Waits for #{api.id} to land",
        lands=f"Lands after #{api.id}",
        links=(LinkView(api.id, STARTS, False, "The API", "demo / docs"),),
    )
    assert (
        await w.board.held(await w.board.task(client.id)) is None
    )  # waiting on a link is no hold: nothing waits on you

    await lands(w, api)

    assert w.lifts == [(client.id, STARTS)]
    assert await w.order.hold(client.id) is None
    assert await notes(w, client) == [("work", f"#{api.id} landed: the build starts.")]
    assert await w.order.links(client.id) == [
        LinkView(api.id, STARTS, True, "The API", "demo / docs")
    ]


async def test_a_task_that_lands_after_another_waits_in_the_column_that_lands_and_lands_once_it_has(
    w,
):
    api = await new(w, API, "The API")
    client = await new(w, WEB, "Its client")
    await w.order.add(client.id, api.id, LANDS)

    await w.board.move(client.id, IN_PROGRESS)
    assert await w.order.hold(client.id) is None  # it builds as usual
    await w.status.built(client.id, "work/client")
    await w.board.move(client.id, DONE)
    await settled(w)

    assert await w.order.hold(client.id) == AfterHold(
        LANDS, (api.id,), f"Lands after #{api.id} (demo / docs)"
    )

    await lands(w, api)

    assert w.lifts == [(client.id, LANDS)]
    assert await notes(w, client) == [("work", f"#{api.id} landed: it lands now.")]


async def test_only_the_last_link_lets_the_task_go(w):
    first, second = await new(w, API, "One"), await new(w, PAPER, "Two")
    task = await new(w, WEB, "After both")
    await w.order.add(task.id, first.id)
    await w.order.add(task.id, second.id)
    await w.board.move(task.id, IN_PROGRESS)

    await lands(w, first)

    assert w.lifts == []
    assert (await w.order.hold(task.id)).ids == (second.id,)
    assert await notes(w, task) == [("work", f"#{first.id} landed.")]

    await lands(w, second)

    assert w.lifts == [(task.id, STARTS)]
    assert (await notes(w, task))[-1] == (
        "work",
        f"#{second.id} landed: the build starts.",
    )


async def test_a_task_with_its_landing_off_counts_once_in_its_final_column(w):
    spike = await new(w, API, "Spike", lands=False)
    task = await new(w, WEB, "After the spike")
    await w.order.add(task.id, spike.id)
    await w.board.move(task.id, IN_PROGRESS)

    await w.board.move(spike.id, QA)
    await settled(w)
    assert w.lifts == []

    await w.board.move(spike.id, DONE)
    await settled(w)

    assert w.lifts == [(task.id, STARTS)]
    assert await notes(w, task) == [
        ("work", f"#{spike.id} is done, with its landing off: the build starts.")
    ]


async def test_a_task_on_a_workflow_that_never_lands_counts_once_in_its_final_column(w):
    standard = await w.board.workflow_of(await new(w, PAPER, "Any"))
    never = dataclasses.replace(
        standard,
        id=99,
        name="No landing",
        columns=tuple(dataclasses.replace(c, lands=False) for c in standard.columns),
    )
    w.workflows.put(never)
    notes_task = await new(w, API, "Notes", workflow_id=99)
    task = await new(w, WEB, "After the notes")
    await w.order.add(task.id, notes_task.id)
    await w.board.move(task.id, IN_PROGRESS)

    await w.board.move(notes_task.id, DONE)
    await settled(w)

    assert w.lifts == [(task.id, STARTS)]
    assert await notes(w, task) == [
        (
            "work",
            f"#{notes_task.id} is done, on a workflow that never lands: the build starts.",
        )
    ]


async def test_a_lands_after_link_holds_nothing_on_a_task_whose_landing_is_off_and_says_so(
    w,
):
    api = await new(w, API, "The API")
    task = await new(w, WEB, "Kept", lands=False)
    await w.order.add(task.id, api.id, LANDS)
    await w.board.move(task.id, DONE)

    state = (await w.order.states([await w.board.task(task.id)]))[task.id]

    assert state.hold is None
    assert (
        state.off == "Landing is off for this task: its lands-after links hold nothing."
    )
    assert (await w.order.waits(task.id)).lands is None


async def test_a_linked_task_deleted_without_landing_cuts_the_link_with_a_note(w):
    api = await new(w, API, "The API")
    client = await new(w, WEB, "Its client")
    other = await new(w, PAPER, "Later")
    await w.order.add(client.id, api.id)
    await w.order.add(api.id, other.id, LANDS)
    await w.board.move(client.id, IN_PROGRESS)

    await w.board.delete(api.id)
    await settled(w)

    assert await w.order.links(client.id) == []
    assert await all_links(w) == []  # its own links went with it
    assert w.lifts == [(client.id, STARTS)]
    assert await notes(w, client) == [
        (
            "work",
            f"#{api.id} was deleted without landing, which cuts the link to it: the build starts.",
        )
    ]


async def test_a_linked_task_archived_once_landed_keeps_its_link(w):
    landed, spike = (
        await new(w, API, "Landed"),
        await new(w, API, "Spike", lands=False),
    )
    task = await new(w, WEB, "Waits")
    await w.order.add(task.id, landed.id)
    await w.order.add(task.id, spike.id)
    await lands(w, landed)
    await w.board.move(
        spike.id, DONE
    )  # with its landing off, it counts as landed there
    await settled(w)

    await w.board.archive(landed.id)
    await w.board.archive(spike.id)
    await settled(w)

    assert await w.order.links(task.id) == [
        LinkView(landed.id, STARTS, True, "Landed", "demo / docs"),
        LinkView(spike.id, STARTS, True, "Spike", "demo / docs"),
    ]


async def test_archiving_a_task_that_never_landed_cuts_its_links(w):
    kept = await new(w, API, "Kept", lands=False)
    task = await new(w, WEB, "Waits")
    await w.order.add(task.id, kept.id)
    await w.board.move(task.id, IN_PROGRESS)

    w.order.task_archived(
        await w.board.task(kept.id)
    )  # archived from Ready, where it never counted
    await settled(w)

    assert await w.order.links(task.id) == []
    assert await notes(w, task) == [
        (
            "work",
            f"#{kept.id} was archived without landing, which cuts the link to it: the build starts.",
        )
    ]


async def test_a_link_to_a_task_that_landed_already_holds_nothing(w):
    api = await new(w, API, "The API")
    await lands(w, api)
    client = await new(w, WEB, "Its client", stage=IN_PROGRESS)

    assert await w.order.add(client.id, api.id) == [
        LinkView(api.id, STARTS, True, "The API", "demo / docs")
    ]
    assert await w.order.hold(client.id) is None
    assert w.lifts == []


async def test_removing_or_loosening_the_link_that_held_a_task_lets_it_go(w):
    api = await new(w, API, "The API")
    client = await new(w, WEB, "Its client", stage=IN_PROGRESS)
    shown = await new(w, PAPER, "Shown", stage=DONE)
    await w.status.built(shown.id, "work/shown")
    await w.order.add(client.id, api.id)
    await w.order.add(shown.id, api.id)

    await w.order.add(client.id, api.id, LANDS)  # it may build now
    await w.order.remove(shown.id, api.id)

    assert w.lifts == [(client.id, STARTS), (shown.id, LANDS)]


async def test_a_parent_that_comes_after_a_task_keeps_its_subtasks_waiting_until_it_lands(
    w,
):
    api = await new(w, API, "The API")
    parent = await new(w, WEB, "Big job", stage="scoping")
    [first, _] = await w.board.split(
        parent.id, [SubtaskDraft("A"), SubtaskDraft("B", after_drafts=(0,))]
    )
    await w.board.move(parent.id, READY)
    await w.order.add(parent.id, api.id)

    await w.board.move(parent.id, IN_PROGRESS)
    await settled(w)

    assert (await w.board.task(first.id)).stage == READY

    w.order.on_lift(lambda task, kind, link: w.conductor.family_changed(task.id))
    await lands(w, api)

    assert (await w.board.task(first.id)).stage == IN_PROGRESS


async def test_after_a_restart_links_to_tasks_that_landed_meanwhile_let_go(w):
    api = await new(w, API, "The API")
    client = await new(w, WEB, "Its client", stage=IN_PROGRESS)
    await lands(w, api)
    # Linked while it was landing, and the service stopped before it heard the landing.
    await w.links.put(
        TaskLink(client.id, api.id, STARTS, T0), client.project_id, api.project_id
    )
    w.lifts.clear()

    restarted = TaskOrder(
        w.board, w.links, w.status, InMemoryProjectLabels(), follow=False
    )
    restarted.on_lift(lambda task, kind, link: w.lifts.append((task.id, kind)))
    await restarted.adopt()

    assert w.lifts == [(client.id, STARTS)]
    assert (await all_links(w))[0].landed


async def test_states_carry_each_task_s_links_both_ways_and_what_holds_it(w):
    api, client = (
        await new(w, API, "API"),
        await new(w, WEB, "Client", stage=IN_PROGRESS),
    )
    lone = await new(w, PAPER, "Alone")
    await w.order.add(client.id, api.id)
    tasks = [await w.board.task(t.id) for t in (api, client, lone)]

    states = await w.order.states(tasks)

    assert states[client.id].hold.kind is STARTS
    assert states[api.id].before == (
        LinkView(client.id, STARTS, False, "Client", "acme / web"),
    )
    assert states[lone.id].links == states[lone.id].before == ()


async def test_a_task_that_reaches_the_column_that_lands_just_as_the_other_lands_is_let_go(
    w,
):
    api = await new(w, API, "The API")
    client = await new(w, WEB, "Its client", stage=QA)
    await w.status.built(client.id, "work/client")
    await w.order.add(client.id, api.id, LANDS)
    marking = w.links.mark_landed

    async def moved_meanwhile(other_id, at):
        await w.board.move(
            client.id, DONE
        )  # its landing read the link as waiting: nothing landed
        return await marking(other_id, at)

    w.links.mark_landed = moved_meanwhile
    await lands(w, api)

    assert w.lifts == [(client.id, LANDS)]


async def test_reading_a_task_s_links_reads_only_its_own_links_and_the_tasks_at_their_ends_at_once(
    w,
):
    api, client = await new(w, API, "API"), await new(w, WEB, "Client")
    other, elsewhere = await new(w, PAPER, "Other"), await new(w, PAPER, "Elsewhere")
    await w.order.add(client.id, api.id)
    await w.order.add(other.id, elsewhere.id)
    found, find = [], w.board.find

    async def finding(task_ids):
        found.append(set(task_ids))
        return await find(task_ids)

    w.board.find = finding
    waits = await w.order.waits(await w.board.task(client.id))

    assert [link.other_id for link in waits.links] == [api.id]
    assert found == [{api.id}]
    alone = await new(w, PAPER, "Alone")
    assert await w.order.waits(alone.id) == LinkWaits()


async def test_deleting_a_task_that_only_comes_after_others_takes_it_off_their_lists_and_says_so(
    w,
):
    api, client = await new(w, API, "API"), await new(w, WEB, "Client")
    await w.order.add(client.id, api.id)
    w.changes.clear()

    await w.board.delete(client.id)
    await settled(w)

    assert (await w.order.states([await w.board.task(api.id)]))[api.id].before == ()
    assert w.changes  # the board stream is built again without it
    assert await notes(w, api) == []


async def test_the_tasks_a_starts_after_link_waits_on_are_known_wherever_they_sit_in_one_read(
    w,
):
    """A quiet project's coordinator leaves them out of what it suggests, Ready ones included."""
    api = await new(w, API, "The API")
    client = await new(w, WEB, "Its client")
    after_landing = await new(w, WEB, "After its landing")
    free = await new(w, WEB, "Free")
    await w.order.add(client.id, api.id)
    await w.order.add(after_landing.id, api.id, LANDS)
    reads = []
    real = w.links.of_project

    async def counted(project_id):
        reads.append(project_id)
        return await real(project_id)

    w.links.of_project = counted

    assert await w.order.starts_waiting(
        [client.id, after_landing.id, free.id, 999]
    ) == {client.id}
    assert await w.order.after_holds([await w.board.task(client.id)]) == {
        client.id: None
    }  # in Ready, it holds nothing yet
    assert await w.order.starts_waiting([]) == set()
    assert (
        reads == [WEB, WEB]
    )  # starts_waiting and after_holds read the links of the tasks' project; none for no task

    await lands(w, api)

    assert await w.order.starts_waiting([client.id]) == set()
