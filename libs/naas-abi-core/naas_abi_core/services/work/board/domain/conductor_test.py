import dataclasses
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from naas_abi_core.services.work.board.adapters.secondary.in_memory_archive_rules import (
    InMemoryArchiveRules,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_board_settings import (
    InMemoryBoardSettings,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_landing_status import (
    InMemoryLandingStatus,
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
from naas_abi_core.services.work.board.adapters.secondary.workflow_view import (
    board_workflow,
)
from naas_abi_core.services.work.board.domain.board import TaskBoard
from naas_abi_core.services.work.board.domain.conductor import Conductor
from naas_abi_core.services.work.board.domain.models import (
    AgentLink,
    InvalidTask,
    SubtaskDraft,
)
from naas_abi_core.services.work.workflows.domain import models as workflows
from naas_abi_core.services.work.workflows.domain.models import SeedData
from naas_abi_core.services.work.workflows.domain.standard import seed_plan
from naas_abi_core.services.work.workflows.domain.validation import validate

pytestmark = pytest.mark.anyio

T0 = datetime(2026, 10, 13, 9, 0, tzinfo=UTC)
READY, IN_PROGRESS, REVIEW, SECURITY, QA, DONE = (
    "ready",
    "in_progress",
    "review",
    "security",
    "qa",
    "done",
)


class Projects:
    async def ids(self):
        return [1]

    async def exists(self, project_id):
        return True

    async def is_git(self, project_id):
        return True


@pytest.fixture
def clock():
    return [T0]


def world(clock, source=None):
    source = source or InMemoryWorkflowSource()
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
    conductor = Conductor(board, status)
    return SimpleNamespace(
        board=board,
        status=status,
        conductor=conductor,
        workflows=source,
        clock=clock,
        panes=iter(range(1, 999)),
    )


@pytest.fixture
def w(clock):
    return world(clock)


async def limit_send_backs(w, limit):
    """Every workflow's send-back limit, as the workflow editor sets each one's."""
    for workflow in await w.workflows.workflows():
        w.workflows.put(dataclasses.replace(workflow, send_back_limit=limit))


def tick(w):
    w.clock[0] += timedelta(minutes=1)


async def settled(w):
    await w.conductor.settled()


async def stages(w, *tasks):
    return [(await w.board.task(t.id)).stage for t in tasks]


async def family(w, parallel=2, plan=None):
    """A: B and C after A; D after B and C."""
    parent = await w.board.create(1, "Big job", description="The whole job")
    plan = plan or [
        SubtaskDraft("A"),
        SubtaskDraft("B", after_drafts=(0,)),
        SubtaskDraft("C", after_drafts=(0,)),
        SubtaskDraft("D", after_drafts=(1, 2)),
    ]
    subtasks = await w.board.split(parent.id, plan)
    await w.board.move(parent.id, READY)
    await w.board.set_parallel(parent.id, parallel)
    await settled(w)
    return parent, subtasks


async def go(w, parent):
    tick(w)
    await w.board.move(parent.id, IN_PROGRESS)
    await settled(w)


async def approve(w, task):
    agent = AgentLink(f"mac:w{next(w.panes)}:p1")
    await w.board.link_agent(task.id, agent)
    await w.board.agent_approve(agent)
    await w.board.unlink_agent(task.id, agent)
    await settled(w)


async def through_security(w, task):
    """What its agents do: the builder built it on its branch and moved it on, Review passed it, Security approved it."""
    tick(w)
    await w.status.built(task.id, f"work/{task.id}-x")
    await w.board.system_move(task.id, REVIEW)
    await w.board.system_move(task.id, SECURITY)
    await approve(w, task)


async def lands(w, task):
    """What landing does once the task is in Done."""
    tick(w)
    await w.status.landing(
        task.id, "landed", f"onto{task.id}", f"commit{task.id}", w.clock[0]
    )
    w.conductor.task_landed(task.id)
    await settled(w)


async def ships(w, task):
    await through_security(w, task)
    assert (await w.board.task(task.id)).stage is DONE
    await lands(w, task)


async def test_a_split_parent_waits_for_the_go(w):
    _, subtasks = await family(w)

    assert await stages(w, *subtasks) == [READY] * 4


async def test_the_go_starts_what_comes_first_and_the_parent_stays_in_progress(w):
    parent, (a, b, c, d) = await family(w)

    await go(w, parent)

    assert await stages(w, parent, a, b, c, d) == [
        IN_PROGRESS,
        IN_PROGRESS,
        READY,
        READY,
        READY,
    ]


async def test_landings_start_what_comes_after_them_up_to_the_cap_and_the_parent_goes_to_review(
    w,
):
    parent, (a, b, c, d) = await family(w)
    await go(w, parent)

    await ships(w, a)
    assert await stages(w, b, c, d) == [IN_PROGRESS, IN_PROGRESS, READY]

    await ships(w, b)
    assert await stages(w, c, d) == [IN_PROGRESS, READY]  # D comes after C too

    await ships(w, c)
    assert await stages(w, d) == [IN_PROGRESS]

    await ships(w, d)
    assert await stages(w, parent) == [REVIEW]


@pytest.mark.parametrize("stage", [REVIEW, SECURITY, QA])
async def test_a_late_subtask_is_released_lands_and_the_parent_gets_its_final_review_again(
    w, stage
):
    """A parent past its final review takes a subtask, goes back to In progress, and comes back by itself."""
    parent, subtasks = await family(w)
    await go(w, parent)
    for subtask in subtasks:
        await ships(w, subtask)
    assert await stages(w, parent) == [REVIEW]
    tick(w)
    await w.board.move(parent.id, stage)

    tick(w)
    late = await w.board.add_subtask(parent.id, "Late one")
    await settled(w)

    assert await stages(w, parent, late) == [
        IN_PROGRESS,
        IN_PROGRESS,
    ]  # released at once: nothing it comes after
    await ships(w, late)
    assert await stages(w, parent) == [REVIEW]


async def test_a_late_subtask_waits_for_the_siblings_it_comes_after_and_the_cap(w):
    parent, (a, b, c, d) = await family(w)
    await go(w, parent)
    for subtask in (a, b, c, d):
        await ships(w, subtask)
    tick(w)
    await w.board.move(parent.id, QA)
    tick(w)
    first = await w.board.add_subtask(parent.id, "First")
    second = await w.board.add_subtask(parent.id, "Second", after=[first.id])
    await settled(w)

    assert await stages(w, parent, first, second) == [IN_PROGRESS, IN_PROGRESS, READY]
    await ships(w, first)
    assert await stages(w, parent, second) == [
        IN_PROGRESS,
        IN_PROGRESS,
    ]  # not back in review before the second lands
    await ships(w, second)
    assert await stages(w, parent) == [REVIEW]


async def test_a_late_subtask_added_while_the_parent_builds_waits_for_it_to_land_before_the_final_review(
    w,
):
    parent, subtasks = await family(w, plan=[SubtaskDraft("A")])
    await go(w, parent)
    [a] = subtasks
    tick(w)
    late = await w.board.add_subtask(parent.id, "Late one")
    await settled(w)
    assert await stages(w, parent, late) == [IN_PROGRESS, IN_PROGRESS]

    await ships(w, a)
    assert await stages(w, parent) == [IN_PROGRESS]  # the late one hasn't landed
    await ships(w, late)
    assert await stages(w, parent) == [REVIEW]


# A subtask's agent adds a sibling


async def builder_of(w, task):
    """A session linked to the subtask for its build, as the runs service does when it starts the builder."""
    agent = AgentLink(f"mac:w{next(w.panes)}:p1")
    await w.board.link_agent(task.id, agent, stage=IN_PROGRESS)
    return agent


async def test_a_sibling_coming_after_the_subtask_that_added_it_starts_once_that_one_has_landed(
    w,
):
    parent, [a] = await family(w, plan=[SubtaskDraft("A")])
    await go(w, parent)
    agent = await builder_of(w, a)

    added = await w.board.agent_add_subtask(
        agent, "Follow-up", "Builds on A", after=[a.id]
    )
    await settled(w)

    sibling = added.subtask
    assert await stages(w, parent, a, sibling) == [
        IN_PROGRESS,
        IN_PROGRESS,
        READY,
    ]  # A carries on; the sibling waits for it
    assert (await w.board.task(a.id)).agents == (agent,)
    await ships(w, a)
    assert await stages(w, parent, sibling) == [
        IN_PROGRESS,
        IN_PROGRESS,
    ]  # the parent does not wait for A alone
    await ships(w, sibling)
    assert await stages(w, parent) == [REVIEW]


async def test_a_sibling_with_no_links_starts_as_the_cap_allows(w):
    parent, [a] = await family(w, parallel=2, plan=[SubtaskDraft("A")])
    await go(w, parent)
    agent = await builder_of(w, a)

    added = await w.board.agent_add_subtask(agent, "Alongside")
    await settled(w)

    assert await stages(w, a, added.subtask) == [IN_PROGRESS, IN_PROGRESS]


async def test_a_sibling_waits_for_a_slot_when_the_cap_is_reached(w):
    parent, [a] = await family(w, parallel=1, plan=[SubtaskDraft("A")])
    await go(w, parent)
    agent = await builder_of(w, a)

    added = await w.board.agent_add_subtask(agent, "Alongside")
    await settled(w)

    assert await stages(w, a, added.subtask) == [IN_PROGRESS, READY]
    await ships(w, a)
    assert await stages(w, added.subtask) == [IN_PROGRESS]


async def test_the_parent_waits_for_the_sibling_even_when_the_subtask_that_added_it_was_the_last_in_flight(
    w,
):
    parent, [a, b] = await family(
        w, parallel=2, plan=[SubtaskDraft("A"), SubtaskDraft("B")]
    )
    await go(w, parent)
    await ships(w, b)
    agent = await builder_of(w, a)  # A is the last one in flight
    added = await w.board.agent_add_subtask(agent, "Late find", after=[a.id])
    await settled(w)

    await ships(w, a)

    assert await stages(w, parent) == [IN_PROGRESS]
    await ships(w, added.subtask)
    assert await stages(w, parent) == [REVIEW]


@pytest.mark.parametrize("stage", [REVIEW, SECURITY, QA])
async def test_a_parent_moved_right_of_its_go_column_goes_back_and_returns_for_its_final_review_again(
    w, stage
):
    parent, [a] = await family(w, plan=[SubtaskDraft("A")])
    await go(w, parent)
    agent = await builder_of(w, a)
    tick(w)
    await w.board.move(parent.id, stage)  # by hand, while A still builds

    added = await w.board.agent_add_subtask(agent, "Follow-up", after=[a.id])
    await settled(w)

    assert await stages(w, parent, added.subtask) == [IN_PROGRESS, READY]
    assert (await w.board.task(parent.id)).send_backs == 0
    await ships(w, a)
    await ships(w, added.subtask)
    assert await stages(w, parent) == [REVIEW]


async def test_a_late_subtask_in_ready_waits_for_the_go_like_the_others(w):
    parent, _subtasks = await family(w)

    late = await w.board.add_subtask(parent.id, "Late one")
    await settled(w)
    assert await stages(w, parent, late) == [READY, READY]

    await go(w, parent)
    assert await stages(w, late) == [IN_PROGRESS]


async def test_a_parent_with_an_agent_of_its_own_waits_for_it_after_the_last_late_subtask_landed(
    w,
):
    """A builder linked by hand after the add keeps the parent in In progress, as it always has."""
    parent, subtasks = await family(w, plan=[SubtaskDraft("A")])
    await go(w, parent)
    await ships(w, subtasks[0])
    tick(w)
    late = await w.board.add_subtask(parent.id, "Late one")
    await w.board.link_agent(parent.id, AgentLink("mac:w99:p1"))

    await ships(w, late)

    assert await stages(w, parent) == [IN_PROGRESS]


async def test_a_subtask_in_done_holds_its_slot_until_it_has_landed(w):
    parent, (a, b, c) = await family(
        w, parallel=1, plan=[SubtaskDraft("A"), SubtaskDraft("B"), SubtaskDraft("C")]
    )
    await go(w, parent)

    await through_security(w, a)
    assert await stages(w, a, b) == [DONE, READY]

    await lands(w, a)
    assert await stages(w, b, c) == [IN_PROGRESS, READY]


async def test_the_cap_applies_at_once_both_ways(w):
    parent, subtasks = await family(
        w, parallel=3, plan=[SubtaskDraft(n) for n in "ABCDE"]
    )
    await go(w, parent)
    a, b, _c, d, e = subtasks
    assert await stages(w, *subtasks) == [IN_PROGRESS] * 3 + [READY] * 2

    await w.board.set_parallel(parent.id, 1)
    await settled(w)
    await ships(w, a)
    await ships(w, b)
    assert await stages(w, d, e) == [
        READY,
        READY,
    ]  # C alone is in flight: that's the cap

    await w.board.set_parallel(parent.id, 3)
    await settled(w)
    assert await stages(w, d, e) == [IN_PROGRESS, IN_PROGRESS]


async def test_moving_the_parent_out_of_in_progress_pauses_new_starts_and_moving_it_back_resumes(
    w,
):
    parent, (a, b, c, _d) = await family(w)
    await go(w, parent)
    await through_security(w, a)

    await w.board.move(parent.id, READY)
    await lands(w, a)
    assert await stages(w, b, c) == [READY, READY]

    await go(w, parent)
    assert await stages(w, b, c) == [IN_PROGRESS, IN_PROGRESS]


async def test_subtasks_in_flight_carry_on_while_paused(w):
    parent, (a, *_) = await family(w)
    await go(w, parent)
    await w.board.move(parent.id, READY)
    await settled(w)

    await through_security(w, a)

    assert await stages(w, a) == [DONE]


async def test_a_top_level_task_security_approved_goes_to_qa_and_waits_for_you_there(w):
    task = await w.board.create(1, "Small job", stage=SECURITY)

    await approve(w, task)
    tick(w)
    await settled(w)

    moved = await w.board.task(task.id)
    assert moved.stage is QA
    assert await w.board.approved(moved)  # its approval goes with it


async def test_a_held_top_level_task_waits_for_you_in_security(w):
    await limit_send_backs(w, 1)
    task = await w.board.create(1, "Small job", stage=REVIEW)
    reviewer = AgentLink("mac:w0:p1")
    await w.board.link_agent(task.id, reviewer)
    await w.board.agent_note(reviewer, "Needs changes")
    await w.board.agent_move(reviewer, IN_PROGRESS)
    await w.board.system_move(task.id, REVIEW)
    await w.board.system_move(task.id, SECURITY)

    await approve(w, await w.board.task(task.id))

    assert await stages(w, task) == [SECURITY]


async def test_an_approval_from_before_the_task_was_sent_back_moves_nothing(w):
    task = await w.board.create(1, "Small job", stage=SECURITY)
    agent = AgentLink("mac:w0:p1")
    await w.board.link_agent(task.id, agent)
    await w.board.agent_approve(agent)  # heard, but not acted on yet
    tick(w)
    await w.board.move(task.id, IN_PROGRESS)  # you sent it back meanwhile
    await w.board.move(task.id, SECURITY)
    await settled(w)

    assert await stages(w, task) == [SECURITY]
    await restart_on(w)
    assert await stages(w, task) == [SECURITY]


async def test_a_task_that_left_security_and_came_back_is_not_moved_by_a_look_from_before(
    w,
):
    task = await w.board.create(1, "Small job", stage=SECURITY)
    entered = (await w.board.task(task.id)).stage_since
    tick(w)
    await w.board.move(task.id, IN_PROGRESS)
    await w.board.move(task.id, SECURITY)

    with pytest.raises(InvalidTask, match="came back meanwhile"):
        await w.board.system_move(task.id, QA, expect=SECURITY, entered=entered)
    assert await stages(w, task) == [SECURITY]


async def test_a_parent_approved_after_its_final_review_goes_to_qa(w):
    parent, (a,) = await family(w, plan=[SubtaskDraft("A")])
    await go(w, parent)
    await ships(w, a)
    assert await stages(w, parent) == [REVIEW]  # its final review

    await w.board.system_move(parent.id, SECURITY)  # Review passed the whole job
    await approve(w, await w.board.task(parent.id))

    assert await stages(w, parent, a) == [QA, DONE]


async def test_subtasks_skip_qa_and_land_by_themselves(w):
    parent, (a, b, c, d) = await family(w)
    await go(w, parent)

    await through_security(w, a)

    assert await stages(w, a) == [DONE]
    await lands(w, a)
    assert await stages(w, b, c, d) == [
        IN_PROGRESS,
        IN_PROGRESS,
        READY,
    ]  # A landed: what comes after it starts


async def test_nothing_leaves_qa_by_itself(w):
    task = await w.board.create(1, "Small job", stage=QA)

    tick(w)
    await w.conductor.adopt()
    await settled(w)

    assert await stages(w, task) == [QA]


async def test_a_subtask_s_workflow_has_no_qa_to_move_it_to(w):
    _parent, (a,) = await family(w, plan=[SubtaskDraft("A")])

    with pytest.raises(InvalidTask, match="Standard subtasks has no column 'qa'"):
        await w.board.move(a.id, QA)


async def test_a_held_subtask_keeps_its_slot_and_waits_for_you_while_its_siblings_go_on(
    w,
):
    parent, (a, b, c, d) = await family(w)
    await go(w, parent)
    await ships(w, a)
    await limit_send_backs(w, 2)  # the loop guard, as you set it
    for _ in range(2):
        await w.board.system_move(b.id, REVIEW)
        agent = AgentLink(f"mac:w{next(w.panes)}:p1")
        await w.board.link_agent(b.id, agent)
        await w.board.agent_note(agent, "Needs changes")
        await w.board.agent_move(agent, IN_PROGRESS)
        await w.board.unlink_agent(b.id, agent)
    await settled(w)
    held = await w.board.task(b.id)
    assert held.send_backs == 2

    await w.board.system_move(b.id, SECURITY)
    await approve(w, held)
    await ships(w, c)

    assert await stages(w, b, d) == [
        SECURITY,
        READY,
    ]  # held: you move it; D waits for it


async def test_the_conductor_reads_the_send_back_limit_when_it_acts(w):
    parent, (a, *_) = await family(w)
    await go(w, parent)
    for _ in range(4):  # one short of the default
        await w.board.system_move(a.id, REVIEW)
        agent = AgentLink(f"mac:w{next(w.panes)}:p1")
        await w.board.link_agent(a.id, agent)
        await w.board.agent_note(agent, "Needs changes")
        await w.board.agent_move(agent, IN_PROGRESS)
        await w.board.unlink_agent(a.id, agent)
    await limit_send_backs(w, 4)
    await w.board.system_move(a.id, SECURITY)
    await approve(w, await w.board.task(a.id))
    assert await stages(w, a) == [SECURITY]  # held at 4: approving it moves nothing

    await limit_send_backs(w, 5)
    await settled(w)
    assert await stages(w, a) == [SECURITY]  # raising it moves nothing by itself
    await approve(w, await w.board.task(a.id))
    assert await stages(w, a) == [DONE]  # the next approval does


async def test_deleting_a_subtask_releases_what_waited_on_it_alone(w):
    parent, (a, b, c, d) = await family(w)
    await go(w, parent)
    await ships(w, a)
    await ships(w, b)

    await w.board.delete(c.id)
    await settled(w)

    assert await stages(w, d) == [IN_PROGRESS]


async def test_added_subtasks_and_edited_links_are_looked_at_once(w):
    parent, (_a, b, _c, _d) = await family(w, parallel=3)
    await go(w, parent)

    e = await w.board.add_subtask(parent.id, "E")
    await settled(w)
    assert await stages(w, e) == [IN_PROGRESS]

    await w.board.set_after(b.id, [])
    await settled(w)
    assert await stages(w, b) == [IN_PROGRESS]


async def test_the_parent_sent_back_from_its_review_builds_and_is_not_moved(w):
    parent, subtasks = await family(w, plan=[SubtaskDraft("A")])
    await go(w, parent)
    await ships(w, subtasks[0])
    assert await stages(w, parent) == [REVIEW]

    tick(w)
    await w.board.system_move(
        parent.id, IN_PROGRESS
    )  # its reviewer sent it back with findings
    await settled(w)

    assert await stages(w, parent) == [IN_PROGRESS]


async def test_a_parent_whose_subtasks_all_landed_goes_to_review_on_the_go(w):
    parent, subtasks = await family(w, plan=[SubtaskDraft("A")])
    await go(w, parent)
    await through_security(w, subtasks[0])
    await w.board.move(parent.id, READY)
    await lands(w, subtasks[0])
    assert await stages(w, parent) == [READY]

    await go(w, parent)

    assert await stages(w, parent) == [REVIEW]


async def test_a_parent_with_an_agent_of_its_own_is_not_moved_when_its_last_subtask_lands(
    w,
):
    parent, (a,) = await family(w, plan=[SubtaskDraft("A")])
    await go(w, parent)
    await w.board.link_agent(parent.id, AgentLink("mac:w99:p1"))

    await ships(w, a)

    assert await stages(w, parent) == [IN_PROGRESS]


@pytest.fixture
def missed(clock):
    """A world whose conductor missed everything, as if the work service restarted."""
    board = TaskBoard(
        InMemoryTaskRepository(),
        InMemoryTaskNoteRepository(),
        Projects(),
        InMemoryArchiveRules(),
        InMemoryBoardSettings(),
        InMemoryWorkflowSource(),
        clock=lambda: clock[0],
    )
    status = InMemoryLandingStatus()

    async def nothing():
        pass

    deaf = SimpleNamespace(task_landed=lambda task_id: None, settled=nothing)
    return SimpleNamespace(
        board=board,
        status=status,
        conductor=deaf,
        clock=clock,
        panes=iter(range(1, 999)),
    )


async def restart(w):
    conductor = Conductor(w.board, w.status)
    await conductor.adopt()
    await conductor.settled()


async def restart_on(w):
    """A restart in a world whose conductor follows the board too."""
    await restart(SimpleNamespace(board=w.board, status=w.status))
    await settled(w)


async def test_approving_moves_a_task_with_no_conductor_and_a_restart_moves_nothing_else(
    missed,
):
    """Security's approval takes its approving edge to QA: no conductor needs to hear it."""
    w = missed
    approved = await w.board.create(1, "Approved", stage=SECURITY)
    await approve(w, approved)
    waiting = await w.board.create(1, "Waiting", stage=QA)
    unapproved = await w.board.create(1, "Unapproved", stage=SECURITY)
    assert await stages(w, approved) == [QA]

    await restart(w)

    assert await stages(w, approved, waiting, unapproved) == [QA, QA, SECURITY]


async def test_after_a_restart_an_approval_from_an_earlier_stay_moves_nothing(missed):
    """Approved, it went to QA; you brought it back to Security for another check, without In progress. The new
    check decides: a restart in the middle of it moves nothing."""
    w = missed
    task = await w.board.create(1, "Small job", stage=SECURITY)
    await approve(w, task)
    tick(w)
    await w.board.move(task.id, SECURITY)

    await restart(w)

    assert await stages(w, task) == [SECURITY]
    await approve(w, await w.board.task(task.id))  # the new check approves it
    assert await stages(w, task) == [QA]


async def test_an_approval_from_an_earlier_stay_moves_nothing_once_the_task_is_back_in_security(
    w,
):
    task = await w.board.create(1, "Small job", stage=SECURITY)
    await approve(w, task)
    assert await stages(w, task) == [QA]
    tick(w)
    await w.board.move(task.id, REVIEW)  # you want another look
    await w.board.system_move(task.id, SECURITY)  # Review passed it again
    await w.conductor.adopt()
    await settled(w)

    assert await stages(w, task) == [SECURITY]


async def test_after_a_restart_a_subtask_security_approved_still_lands_without_qa(
    missed,
):
    w = missed
    parent, (a, b) = await family(
        w, plan=[SubtaskDraft("A"), SubtaskDraft("B", after_drafts=(0,))]
    )
    await go(w, parent)
    await w.board.move(a.id, IN_PROGRESS)
    await through_security(w, a)
    assert await stages(w, a) == [
        DONE
    ]  # approving it took Standard subtasks' approving edge

    await restart(w)

    assert await stages(w, a, b) == [DONE, READY]  # B waits until A has landed


async def test_after_a_restart_parents_in_progress_pick_up_where_they_were(missed):
    w = missed
    parent, (a, b, c, d) = await family(w)
    await go(w, parent)
    await w.board.move(a.id, DONE)
    await lands(w, a)
    await through_security(w, b)

    await restart(w)

    assert await stages(w, a, b, c, d) == [DONE, DONE, IN_PROGRESS, READY]


async def test_a_parent_whose_last_subtask_landed_during_a_restart_goes_to_review(
    missed,
):
    w = missed
    parent, (a,) = await family(w, plan=[SubtaskDraft("A")])
    await go(w, parent)
    await w.board.move(a.id, DONE)
    await lands(w, a)

    await restart(w)

    assert await stages(w, parent) == [REVIEW]


async def test_a_parent_sent_back_before_a_restart_is_left_to_its_builder(missed):
    w = missed
    parent, (a,) = await family(w, plan=[SubtaskDraft("A")])
    await go(w, parent)
    await w.board.move(a.id, DONE)
    await lands(w, a)
    await w.board.system_move(parent.id, REVIEW)
    tick(w)
    await w.board.system_move(
        parent.id, IN_PROGRESS
    )  # its reviewer sent it back with findings

    await restart(w)

    assert await stages(w, parent) == [IN_PROGRESS]


async def test_a_deleted_parent_is_forgotten_quietly(w):
    parent, _ = await family(w)
    await go(w, parent)

    await w.board.delete(parent.id)
    await settled(w)

    assert await w.board.tasks() == []


async def test_a_subtask_s_builder_can_t_carry_it_through_review_and_security_to_a_landing(
    w,
):
    """The security review's chain: a builder moves its subtask on and approves it itself. It must never land."""
    parent, (a, *_) = await family(w)
    await go(w, parent)
    builder = AgentLink("mac:w90:p1")
    await w.board.link_agent(a.id, builder, stage=IN_PROGRESS)
    tick(w)

    await w.board.agent_move(builder, REVIEW)
    with pytest.raises(InvalidTask):
        await w.board.agent_move(builder, SECURITY)
    with pytest.raises(InvalidTask):
        await w.board.agent_approve(builder)
    await settled(w)

    assert await stages(w, a) == [REVIEW]


async def test_a_subtask_s_reviewer_can_t_approve_what_it_passed(w):
    parent, (a, *_) = await family(w)
    await go(w, parent)
    await w.board.system_move(a.id, REVIEW)
    reviewer = AgentLink("mac:w91:p1")
    await w.board.link_agent(a.id, reviewer, stage=REVIEW)
    tick(w)

    await w.board.agent_move(reviewer, SECURITY)
    with pytest.raises(InvalidTask):
        await w.board.agent_approve(reviewer)
    await settled(w)

    assert await stages(w, a) == [SECURITY]


# Projects that turned an agent off follow copies of Standard: their subtask workflow has no such column, so a
# subtask has nowhere to stop in it.


def turned_off(off: set[str]) -> InMemoryWorkflowSource:
    """The workflows seeded for project 1, which turned the agent of the `off` columns off."""
    seeded, placed = seed_plan(SeedData(turned_off={1: frozenset(off)}), first_id=1)
    return InMemoryWorkflowSource([board_workflow(w) for w in seeded], placed)


async def by_agent(w, task, *stages):
    """A fresh agent of each column moves the task on to the next stage."""
    for stage in stages:
        agent = AgentLink(f"mac:w{next(w.panes)}:p1")
        await w.board.link_agent(task.id, agent)
        tick(w)
        await w.board.agent_move(agent, stage)
        await w.board.unlink_agent(task.id, agent)
    await settled(w)


@pytest.mark.parametrize(
    ("off", "path"),
    [
        ({REVIEW}, [SECURITY]),
        ({SECURITY}, [REVIEW]),
        ({REVIEW, SECURITY}, []),
    ],
)
async def test_on_a_copy_a_subtask_goes_through_the_columns_kept_lands_and_the_parent_goes_to_review(
    clock, off, path
):
    w = world(clock, turned_off(off))
    parent, (a,) = await family(w, plan=[SubtaskDraft("A")])
    await go(w, parent)
    assert await stages(w, a) == [IN_PROGRESS]

    await by_agent(w, a, *path)
    assert await stages(w, a) == (path[-1:] or [IN_PROGRESS])
    if path[-1:] == [SECURITY]:
        await approve(w, await w.board.task(a.id))
    else:
        await by_agent(w, await w.board.task(a.id), DONE)
    assert await stages(w, a) == [DONE]
    await lands(w, a)

    assert await stages(w, parent) == [REVIEW]


async def test_on_a_copy_top_level_tasks_keep_the_column_and_wait_there_for_you(clock):
    w = world(clock, turned_off({REVIEW}))
    task = await w.board.create(1, "Small job", stage=IN_PROGRESS)

    await w.board.system_move(task.id, REVIEW)
    await settled(w)

    assert await stages(w, task) == [REVIEW]


# A custom workflow: the parent releases in `build` and comes back for its final review in `final`; its subtasks
# queue in `queue`, are released into `build`, are checked in `check` and land in `ship`.


def custom() -> InMemoryWorkflowSource:
    def agent(id, role, start=workflows.Start.ON_ENTRY):
        return (workflows.Agent(id, id.title(), role, start),)

    parent = workflows.Workflow(
        1,
        "Custom",
        (
            workflows.Column(
                "plan", "Plan", agent("planner", workflows.Role.PLANS), split=True
            ),
            workflows.Column("build", "Build", agent("builder", workflows.Role.BUILDS)),
            workflows.Column(
                "final", "Final review", agent("reviewer", workflows.Role.REVIEWS)
            ),
            workflows.Column(
                "shipped",
                "Shipped",
                agent(
                    "lander", workflows.Role.LANDS, workflows.Start.ON_LANDING_REFUSAL
                ),
                lands=True,
                final=True,
            ),
        ),
        (
            workflows.Edge("plan", "build", workflows.By.YOU),
            workflows.Edge("build", "final"),
            workflows.Edge("final", "build", note=True),
            workflows.Edge("final", "shipped", approves=True),
        ),
        subtasks=2,
        go="build",
        final_review="final",
        default=True,
    )
    subtasks = workflows.Workflow(
        2,
        "Custom subtasks",
        (
            workflows.Column("queue", "Queue"),
            workflows.Column("build", "Build", agent("builder", workflows.Role.BUILDS)),
            workflows.Column(
                "check", "Check", agent("checker", workflows.Role.REVIEWS)
            ),
            workflows.Column(
                "ship",
                "Ship",
                agent(
                    "lander", workflows.Role.LANDS, workflows.Start.ON_LANDING_REFUSAL
                ),
                lands=True,
                final=True,
            ),
        ),
        (
            workflows.Edge("queue", "build", workflows.By.YOU),
            workflows.Edge("build", "check"),
            workflows.Edge("check", "build", note=True),
            workflows.Edge("check", "ship", approves=True),
        ),
        start="build",
    )
    subtasks = validate(subtasks, [parent])
    parent = validate(parent, [subtasks])
    return InMemoryWorkflowSource(
        [board_workflow(parent), board_workflow(subtasks)], {1: 1}
    )


@pytest.fixture
def c(clock):
    return world(clock, custom())


async def custom_family(c, parallel=2):
    """A: B and C after A; D after B and C."""
    parent = await c.board.create(1, "Big job")
    plan = [
        SubtaskDraft("A"),
        SubtaskDraft("B", after_drafts=(0,)),
        SubtaskDraft("C", after_drafts=(0,)),
        SubtaskDraft("D", after_drafts=(1, 2)),
    ]
    subtasks = await c.board.split(parent.id, plan)
    await c.board.set_parallel(parent.id, parallel)
    await settled(c)
    return parent, subtasks


async def custom_ships(c, task):
    """Its builder built it and moved it to Check; its checker approved it into Ship, which lands it."""
    tick(c)
    await c.status.built(task.id, f"work/{task.id}-x")
    await by_agent(c, task, "check")
    await approve(c, await c.board.task(task.id))
    assert await stages(c, task) == ["ship"]
    await lands(c, task)


async def test_a_custom_split_queues_its_subtasks_in_its_subtask_workflow_s_first_column(
    c,
):
    parent, subtasks = await custom_family(c)

    assert [(t.stage, t.workflow_id) for t in subtasks] == [("queue", 2)] * 4
    assert await stages(c, parent, *subtasks) == ["plan"] + ["queue"] * 4


async def test_a_custom_parent_releases_its_subtasks_in_waves_under_the_cap_and_goes_to_its_final_review(
    c,
):
    parent, (a, b, c_, d) = await custom_family(c)

    tick(c)
    await c.board.move(parent.id, "build")  # the go
    await settled(c)
    assert await stages(c, parent, a, b, c_, d) == [
        "build",
        "build",
        "queue",
        "queue",
        "queue",
    ]

    await custom_ships(c, a)
    assert await stages(c, b, c_, d) == [
        "build",
        "build",
        "queue",
    ]  # the second wave, two at a time

    await by_agent(c, await c.board.task(b.id), "check")
    assert await stages(c, d) == [
        "queue"
    ]  # D comes after B and C, which haven't landed

    await approve(c, await c.board.task(b.id))
    await lands(c, b)
    assert await stages(c, d) == ["queue"]  # C hasn't landed yet
    await custom_ships(c, c_)
    assert await stages(c, d) == ["build"]

    await custom_ships(c, d)
    assert await stages(c, parent) == ["final"]


async def test_a_custom_parent_takes_a_late_subtask_back_to_its_go_column_and_to_its_final_review_again(
    c,
):
    parent, subtasks = await custom_family(c)
    tick(c)
    await c.board.move(parent.id, "build")
    await settled(c)
    for subtask in subtasks:
        await custom_ships(c, subtask)
    assert await stages(c, parent) == ["final"]

    tick(c)
    late = await c.board.add_subtask(parent.id, "Late one")
    await settled(c)

    assert await stages(c, parent, late) == [
        "build",
        "build",
    ]  # back in its go column; its subtask in the start column
    await custom_ships(c, late)
    assert await stages(c, parent) == ["final"]


async def test_a_custom_parent_out_of_its_go_column_releases_nothing_and_its_go_resumes(
    c,
):
    parent, (a, b, c_, _) = await custom_family(c)
    await c.board.move(parent.id, "build")
    await settled(c)

    await c.board.move(parent.id, "plan")
    await custom_ships(c, a)
    assert await stages(c, b, c_) == ["queue", "queue"]

    tick(c)
    await c.board.move(parent.id, "build")
    await settled(c)
    assert await stages(c, b, c_) == ["build", "build"]


async def test_a_custom_subtask_holds_its_slot_from_its_start_column_until_it_lands(c):
    parent, subtasks = await custom_family(c, parallel=1)
    for subtask in subtasks:
        await c.board.set_after(subtask.id, [])
    a, b, *_ = subtasks
    await c.board.move(parent.id, "build")
    await settled(c)

    await c.status.built(a.id, f"work/{a.id}-a")
    await by_agent(c, a, "check")
    await approve(c, await c.board.task(a.id))
    assert await stages(c, a, b) == ["ship", "queue"]  # in Ship, not landed yet

    await lands(c, a)
    assert await stages(c, b) == ["build"]
