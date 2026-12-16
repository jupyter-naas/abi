"""Who did what on a task: the people behind notes, moves, edits and archives, and the edits that start from a
version someone else changed since."""

from datetime import timedelta

import pytest

from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.board.adapters.secondary.in_memory_archive_rules import (
    InMemoryArchiveRules,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_board_settings import (
    InMemoryBoardSettings,
)
from naas_abi_core.services.work.board.adapters.secondary.in_memory_task_event_repository import (
    InMemoryTaskEventRepository,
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
from naas_abi_core.services.work.board.domain.board_test import (
    AGENT,
    T0,
    Projects,
    landed_subtasks,
    next_stay,
    task_with_agent,
)
from naas_abi_core.services.work.board.domain.models import (
    BY_WORK,
    CommentSide,
    EventKind,
    LineComment,
    StaleEdit,
    TaskEvent,
    by_hand,
)

pytestmark = pytest.mark.anyio

ADA = Actor("user:3", "Ada")
BOB = Actor("user:4", "Bob")


@pytest.fixture
def clock():
    return [T0]


@pytest.fixture
def events():
    return InMemoryTaskEventRepository()


@pytest.fixture
def rules():
    return InMemoryArchiveRules()


@pytest.fixture
def board(clock, events, rules):
    return TaskBoard(
        InMemoryTaskRepository(),
        InMemoryTaskNoteRepository(),
        Projects(),
        rules,
        InMemoryBoardSettings(),
        InMemoryWorkflowSource(),
        clock=lambda: clock[0],
        events=events,
    )


async def versions(board, task_id) -> dict[str, int]:
    """The version of each field an edit starts from, as a client reads it with the task: its count of edits, 0 for
    none."""
    task = await board.task(task_id)
    return {
        "title": task.edits.get("title", 0),
        "description": task.edits.get("description", 0),
    }


def seen(history: list[TaskEvent]) -> list[tuple]:
    """Each event as what the history shows: what, who, from and to."""
    return [(e.kind, e.author, e.by, e.source or e.field, e.target) for e in history]


async def test_a_note_you_write_keeps_who_wrote_it(board):
    task = await board.create(1, "t")

    note = await board.add_note(task.id, "Looks good.", by=ADA)
    anonymous = await board.add_note(task.id, "From the CLI.")

    assert (note.author, note.by) == ("you", ADA)
    assert (anonymous.author, anonymous.by) == ("you", None)
    assert [n.by for n in await board.notes(task.id)] == [ADA, None]


async def test_a_review_keeps_who_wrote_its_comments_and_who_sent_it_back(board):
    task = await board.create(1, "t", stage="review")
    comment = LineComment("a.py", CommentSide.NEW, 3, 3, "abc1234", "x = 1", "Why?")

    note, _moved, _ = await board.review(
        task.id, "Two things.", [comment], send_back=True, by=BOB
    )

    assert (note.author, note.by, note.comments) == ("you", BOB, (comment,))
    assert seen(await board.history(task.id)) == [
        (EventKind.MOVED, "you", BOB, "review", "in_progress")
    ]


async def test_every_move_says_who_made_it(board, clock):
    task = await task_with_agent(board, "review")

    await board.agent_move(AGENT, "security")
    clock[0] = T0 + timedelta(minutes=1)
    await board.move(task.id, "review", by=ADA)
    await board.move(task.id, "review", by=BOB)  # within its column: no move to record
    await board.system_move(task.id, "in_progress")

    history = await board.history(task.id)
    assert seen(history) == [
        (EventKind.MOVED, "review", None, "review", "security"),
        (EventKind.MOVED, "you", ADA, "security", "review"),
        (EventKind.MOVED, "work", None, "review", "in_progress"),
    ]
    assert [e.at for e in history] == [
        T0,
        T0 + timedelta(minutes=1),
        T0 + timedelta(minutes=1),
    ]


async def test_an_approval_that_moves_the_task_is_the_approving_agent_s_move(board):
    task = await task_with_agent(board, "security")

    await board.agent_approve(AGENT)

    assert seen(await board.history(task.id)) == [
        (EventKind.MOVED, "security", None, "security", "qa")
    ]


async def test_a_manual_start_from_ready_is_a_move_by_whoever_started_it(board):
    task = await board.create(1, "t", stage="ready")

    await board.begin(task.id, "ready", "in_progress", by=ADA)

    assert seen(await board.history(task.id)) == [
        (EventKind.MOVED, "you", ADA, "ready", "in_progress")
    ]


async def test_archives_say_who_took_the_task_off_the_board_and_who_brought_it_back(
    board, clock
):
    task = await board.create(1, "t", stage="done")
    stale = await board.create(1, "u", stage="done")

    await board.archive(task.id, by=ADA)
    await board.unarchive(task.id, by=BOB)
    await board.archive_stale(T0 + timedelta(days=30))

    assert seen(await board.history(task.id)) == [
        (EventKind.ARCHIVED, "you", ADA, None, None),
        (EventKind.UNARCHIVED, "you", BOB, None, None),
        (EventKind.ARCHIVED, "work", None, None, None),
    ]
    assert seen(await board.history(stale.id)) == [
        (EventKind.ARCHIVED, "work", None, None, None)
    ]


async def test_archive_all_says_who_archived_each_task(board):
    first = await board.create(1, "t", stage="done")
    second = await board.create(1, "u", stage="done")

    await board.archive_all([first.id, second.id], by=ADA)

    assert [seen(await board.history(t.id)) for t in (first, second)] == [
        [(EventKind.ARCHIVED, "you", ADA, None, None)]
    ] * 2


async def test_landings_and_discards_by_hand_are_recorded_on_the_task(board):
    task = await board.create(1, "t", stage="done")

    await board.record(task.id, EventKind.LANDING, by_hand(ADA))
    await board.record(task.id, EventKind.DISCARDED, by_hand(BOB))

    assert seen(await board.history(task.id)) == [
        (EventKind.LANDING, "you", ADA, None, None),
        (EventKind.DISCARDED, "you", BOB, None, None),
    ]
    assert seen((await board.history_of([task.id, 99]))[task.id]) == seen(
        await board.history(task.id)
    )
    assert await board.history_of([99]) == {}


async def test_a_deleted_task_forgets_its_history(board):
    task = await board.create(1, "t")
    await board.move(task.id, "ready", by=ADA)

    await board.delete(task.id)

    assert await board.history(task.id) == []


async def test_edits_of_the_title_and_description_are_recorded_and_unchanged_text_is_not(
    board,
):
    task = await board.create(1, "t", description="Why")

    await board.edit(task.id, title="New title", description="Why", by=ADA)
    await board.edit(task.id, links=["https://example.com/1"], summary="Done", by=ADA)

    assert seen(await board.history(task.id)) == [
        (EventKind.EDITED, "you", ADA, "title", None)
    ]


async def test_an_edit_from_before_someone_else_s_save_is_refused_with_who_and_when(
    board, clock
):
    task = await board.create(1, "t", description="Why")
    opened = await versions(board, task.id)
    clock[0] = T0 + timedelta(minutes=5)
    await board.edit(task.id, description="Ada's", by=ADA, versions=opened)

    with pytest.raises(StaleEdit, match="Ada changed its description") as refused:
        await board.edit(task.id, description="Bob's", by=BOB, versions=opened)

    assert (
        refused.value.change.by,
        refused.value.change.at,
        refused.value.change.field,
    ) == (ADA, clock[0], "description")
    assert (await board.task(task.id)).description == "Ada's"
    # Saved again from the version Ada's save made, it goes through.
    await board.edit(
        task.id, description="Bob's", by=BOB, versions=await versions(board, task.id)
    )
    assert (await board.task(task.id)).description == "Bob's"


async def test_your_own_newer_save_never_refuses_your_edit(board):
    task = await board.create(1, "t", description="Why")
    opened = await versions(board, task.id)
    await board.edit(task.id, description="First", by=ADA, versions=opened)

    await board.edit(task.id, description="Second", by=ADA, versions=opened)

    assert (await board.task(task.id)).description == "Second"


async def test_an_edit_saying_what_the_task_says_already_is_never_refused(board):
    task = await board.create(1, "t", description="Why")
    opened = await versions(board, task.id)
    await board.edit(task.id, description="Same", by=ADA)

    await board.edit(task.id, description="Same", by=BOB, versions=opened)

    assert seen(await board.history(task.id)) == [
        (EventKind.EDITED, "you", ADA, "description", None)
    ]


async def test_each_field_has_its_own_version(board):
    task = await board.create(1, "t", description="Why")
    opened = await versions(board, task.id)
    await board.edit(task.id, description="Ada's", by=ADA, versions=opened)

    await board.edit(task.id, title="Bob's title", by=BOB, versions=opened)
    with pytest.raises(StaleEdit, match="Ada changed its description"):
        await board.edit(
            task.id, title="Bob's again", description="Bob's", by=BOB, versions=opened
        )

    assert (
        await board.task(task.id)
    ).title == "Bob's title"  # a refusal saves neither field


async def test_an_agent_s_describe_is_never_refused_but_makes_an_edit_from_before_it_stale(
    board,
):
    task = await task_with_agent(board)
    opened = await versions(board, task.id)
    await board.edit(task.id, description="Ada's", by=ADA, versions=opened)

    await board.agent_describe(AGENT, "## Goal\nShip it")

    with pytest.raises(StaleEdit, match="The Scoping agent changed its description"):
        await board.edit(
            task.id,
            description="Ada's again",
            by=ADA,
            versions=await versions(board, task.id) | {"description": 1},
        )
    assert seen(await board.history(task.id)) == [
        (EventKind.EDITED, "you", ADA, "description", None),
        (EventKind.EDITED, "scoping", None, "description", None),
    ]


async def test_an_edit_without_a_version_is_never_refused(board):
    task = await board.create(1, "t", description="Why")
    await board.edit(task.id, description="Ada's", by=ADA)

    await board.edit(task.id, description="From the CLI")

    assert (await board.task(task.id)).description == "From the CLI"


def writes(board, events) -> list:
    """What the board writes to the history, each write as the events in it, and when it says it changed."""
    log: list = []
    add_many = events.add_many

    async def logged(batch):
        log.append([(e.kind.value, e.task_id, e.field) for e in batch])
        return await add_many(batch)

    events.add_many = logged
    board.on_change(lambda: log.append("board changed"))
    return log


async def test_an_edit_is_in_the_history_before_the_board_shows_its_text(board, events):
    """The board's next build must carry the edit with the text: a page holding Ada's text with an older version would
    have its next save refused, naming Ada."""
    task = await board.create(1, "t", description="Why")
    log = writes(board, events)

    await board.edit(task.id, title="New", description="Ada's", by=ADA)

    assert log == [
        [("edited", task.id, "title"), ("edited", task.id, "description")],
        "board changed",
    ]


async def test_an_agent_s_describe_is_in_the_history_before_the_board_shows_it(
    board, events
):
    task = await task_with_agent(board)
    log = writes(board, events)

    await board.agent_describe(AGENT, "## Goal\nShip it")

    assert log == [[("edited", task.id, "description")], "board changed"]


async def test_archiving_a_family_writes_its_history_once_before_the_board_changes(
    board, events
):
    first, second = (
        await board.create(1, "t", stage="done"),
        await board.create(1, "u", stage="done"),
    )
    log = writes(board, events)

    await board.archive(first.id, by=ADA)
    await board.unarchive(first.id, by=BOB)
    await board.archive_all([first.id, second.id], by=ADA)

    assert log == [
        [("archived", first.id, None)],
        "board changed",
        [("unarchived", first.id, None)],
        "board changed",
        [("archived", first.id, None)],
        "board changed",
        [("archived", second.id, None)],
        "board changed",
    ]


async def test_a_family_archived_together_is_one_write_of_its_history(
    board, events, rules
):
    parent, (a, b, c) = await landed_subtasks(board, rules)
    await board.move(parent.id, "done", by=ADA)
    log = writes(board, events)

    await board.archive_with_subtasks(parent.id, by=BOB)
    await board.unarchive(parent.id, by=ADA)

    assert log == [
        [("archived", t.id, None) for t in (parent, a, b, c)],
        "board changed",
        [("unarchived", t.id, None) for t in (parent, a, b, c)],
        "board changed",
    ]
    assert [e.by for e in (await board.history(b.id))[-2:]] == [BOB, ADA]


async def test_a_board_without_a_history_records_nothing_and_refuses_nothing():
    board = TaskBoard(
        InMemoryTaskRepository(),
        InMemoryTaskNoteRepository(),
        Projects(),
        InMemoryArchiveRules(),
        InMemoryBoardSettings(),
        InMemoryWorkflowSource(),
    )
    task = await board.create(1, "t")

    await board.edit(task.id, description="Ada's", by=ADA, versions={"description": 0})
    await board.move(task.id, "ready", by=ADA)
    await board.record(task.id, EventKind.LANDING, BY_WORK)

    assert (
        await board.history(task.id) == [] and await board.history_of([task.id]) == {}
    )


async def test_agents_moves_are_signed_by_the_agent_they_act_as(board):
    task = await task_with_agent(board, "in_progress")
    await board.agent_move(AGENT, "review")
    await next_stay(board, task.id, "review")
    await board.agent_note(AGENT, "Fix the test.")
    await board.agent_move(AGENT, "in_progress")

    assert [(e.author, e.target) for e in await board.history(task.id)] == [
        ("build", "review"),
        ("review", "in_progress"),
    ]


async def test_turning_landing_on_or_off_by_hand_says_who_did(board):
    """The landing switch by hand, as the step of an approved request is, names its person; no person, no line."""
    lin = Actor("user:5", "Lin")
    task = await board.create(1, "Fix", stage="review")

    await board.choose_landing(task.id, False, by=lin)
    await board.choose_landing(task.id, True, by=lin)
    await board.choose_landing(task.id, False)

    assert [(e.kind.value, e.by) for e in await board.history(task.id)] == [
        ("landing_off", lin),
        ("landing_on", lin),
    ]
