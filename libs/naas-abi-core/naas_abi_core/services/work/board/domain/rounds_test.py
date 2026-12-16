"""Review rounds: each move that sends a task back into a column that builds opens one, with its note, its mover and
the head of the task's branch, recorded on the move's event."""

import dataclasses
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
from naas_abi_core.services.work.board.domain.board import TaskBoard, _review_op
from naas_abi_core.services.work.board.domain.board_test import (
    AGENT,
    T0,
    Projects,
    task_with_agent,
)
from naas_abi_core.services.work.board.domain.models import (
    CommentSide,
    Doer,
    EventKind,
    InvalidTask,
    LineComment,
    NoteKind,
    Round,
)

pytestmark = pytest.mark.anyio

ADA = Actor("user:3", "Ada")
BOB = Actor("user:4", "Bob")
HEAD = "c0ffee" + "0" * 34
COMMENT = LineComment("a.py", CommentSide.NEW, 3, 3, "abc1234", "x = 1", "Why?")


@pytest.fixture
def clock():
    return [T0]


@pytest.fixture
def notes():
    return InMemoryTaskNoteRepository()


@pytest.fixture
def board(clock, notes):
    return TaskBoard(
        InMemoryTaskRepository(),
        notes,
        Projects(),
        InMemoryArchiveRules(),
        InMemoryBoardSettings(),
        InMemoryWorkflowSource(),
        clock=lambda: clock[0],
        events=InMemoryTaskEventRepository(),
    )


async def test_a_move_back_into_the_build_column_opens_a_round_with_its_mover_s_note(
    board, clock
):
    task = await task_with_agent(board, "review")
    clock[0] = T0 + timedelta(minutes=5)
    findings = await board.agent_note(AGENT, "## Findings\n- leaks the token")
    clock[0] = T0 + timedelta(minutes=6)
    await board.agent_move(AGENT, "in_progress")

    [first] = await board.rounds(task.id)
    assert first == Round(
        1,
        task.id,
        "review",
        first.at,
        "review",
        "in_progress",
        None,
        None,
        findings.id,
        first.event_id,
    )


async def test_only_moves_back_into_a_column_that_builds_are_rounds(board, clock):
    task = await board.create(1, "t", stage="review")
    await board.move(task.id, "security", by=ADA)  # forward
    await board.move(task.id, "review", by=ADA)  # back, but review doesn't build
    clock[0] = T0 + timedelta(minutes=1)
    await board.move(task.id, "in_progress", by=BOB)  # a person's move: a round
    await board.move(task.id, "review", by=BOB)
    clock[0] = T0 + timedelta(minutes=2)
    await board.system_move(task.id, "in_progress", note="It conflicts: rebase it.")

    rounds = await board.rounds(task.id)
    assert [(r.number, r.author, r.by, r.source) for r in rounds] == [
        (1, "you", BOB, "review"),
        (2, "work", None, "review"),
    ]
    # Bob wrote no note during that stay; the work service's own note goes with its move.
    notes = await board.notes(task.id)
    assert (rounds[0].note_id, rounds[1].note_id) == (None, notes[-1].id)


async def test_a_note_from_before_the_stay_or_by_someone_else_is_not_the_round_s(
    board, clock
):
    task = await board.create(1, "t", stage="review")
    await board.add_note(task.id, "From before.", by=BOB)
    clock[0] = T0 + timedelta(minutes=1)
    await board.move(task.id, "security", by=ADA)
    clock[0] = T0 + timedelta(minutes=2)
    await board.add_note(task.id, "Bob's.", by=BOB)
    mine = await board.add_note(task.id, "Ada's.", by=ADA)
    await board.add_note(task.id, "Bob's again.", by=BOB)
    await board.move(task.id, "in_progress", by=ADA)

    [only] = await board.rounds(task.id)
    assert only.note_id == mine.id


async def test_a_review_that_sends_back_names_its_own_note_on_the_round(board):
    task = await board.create(1, "t", stage="review")

    note, moved, _ = await board.review(
        task.id, "Two things.", [COMMENT], send_back=True, by=BOB
    )

    [only] = await board.rounds(task.id)
    assert moved.stage == "in_progress"
    assert (only.note_id, only.author, only.by) == (note.id, "you", BOB)


async def test_a_keyed_review_repeated_writes_one_note_and_moves_once(board):
    task = await board.create(1, "t", stage="review")
    heard = []
    board.on_note(lambda task, note: heard.append(note.id))

    note, moved, _ = await board.review(
        task.id, "Fix it.", [COMMENT], send_back=True, by=BOB, key="k1"
    )
    again, still, repeated = await board.review(
        task.id, "Fix it.", [COMMENT], send_back=True, by=BOB, key="k1"
    )

    assert again == note and still.stage == moved.stage == "in_progress"
    assert repeated
    assert len(await board.notes(task.id)) == 1
    assert len(await board.rounds(task.id)) == 1
    assert heard == [note.id]


async def test_a_keyed_review_whose_move_was_lost_moves_with_its_first_note(
    board, notes
):
    task = await board.create(1, "t", stage="review")
    # The first call wrote its note, then stopped before its move.
    first = await notes.add(
        task.project_id,
        task.id,
        "you",
        NoteKind.NOTE,
        "Fix it.",
        T0,
        comments=[COMMENT],
        by=BOB,
        key="k1",
    )

    note, moved, repeated = await board.review(
        task.id, "Fix it.", [COMMENT], send_back=True, by=BOB, key="k1"
    )

    assert note == first and moved.stage == "in_progress"
    assert not repeated  # it moved the task
    assert len(await board.notes(task.id)) == 1
    assert [r.note_id for r in await board.rounds(task.id)] == [first.id]


async def test_a_keyed_review_repeated_after_the_task_moved_on_does_not_move_it(
    board, notes, clock
):
    task = await board.create(1, "t", stage="review")
    # The first call wrote its note, then stopped before its move; then someone moved the task on.
    await notes.add(
        task.project_id,
        task.id,
        "you",
        NoteKind.NOTE,
        "Fix it.",
        T0,
        comments=[COMMENT],
        by=BOB,
        key="k1",
    )
    clock[0] = T0 + timedelta(minutes=1)
    await board.move(task.id, "security", by=ADA)

    _, still, repeated = await board.review(
        task.id, "Fix it.", [COMMENT], send_back=True, by=BOB, key="k1"
    )

    assert (still.stage, repeated) == ("security", True)
    assert await board.rounds(task.id) == []


async def test_a_keyed_review_whose_lost_move_was_overtaken_does_not_move_it(
    board, notes
):
    task = await board.create(1, "t", stage="review")
    note = await notes.add(
        task.project_id,
        task.id,
        "you",
        NoteKind.NOTE,
        "Fix it.",
        T0,
        comments=[COMMENT],
        by=BOB,
        key="k1",
    )
    # Its move's events were written for the card as read; the card was saved by another change since, not by it.
    lost = board._event(
        task,
        EventKind.MOVED,
        Doer("you", BOB),
        source="review",
        target="in_progress",
        sent_back=True,
        note_id=note.id,
    )
    await board._events.add_many(
        [
            dataclasses.replace(
                lost,
                op=_review_op(task.id, "k1"),
                task_version=task.version,
                real=False,
            )
        ]
    )
    await board.edit(task.id, title="t2")

    _, still, repeated = await board.review(
        task.id, "Fix it.", [COMMENT], send_back=True, by=BOB, key="k1"
    )

    assert (still.stage, repeated) == ("review", True)


async def test_a_review_refused_writes_nothing(board):
    task = await board.create(1, "t", stage="in_progress")

    with pytest.raises(InvalidTask, match="nothing to send back"):
        await board.review(task.id, "x", [COMMENT], send_back=True, by=BOB, key="k")

    assert await board.notes(task.id) == []


async def test_a_round_s_head_is_recorded_once_on_the_move_it_names(board, clock):
    task = await board.create(1, "t", stage="review")
    first = await board.move(task.id, "in_progress", by=ADA)
    await board.move(task.id, "review", by=ADA)
    clock[0] = T0 + timedelta(minutes=1)
    second = await board.move(task.id, "in_progress", by=ADA)
    changes = []
    board.on_change(lambda: changes.append(1))

    # A slow read for the first move ends after the second: its head goes on the first round, not the newest.
    recorded = await board.record_round_head(
        task.id, "review", "in_progress", first.stage_since, HEAD
    )

    assert recorded is not None and (recorded.number, recorded.head) == (1, HEAD)
    assert [r.head for r in await board.rounds(task.id)] == [HEAD, None]
    assert changes
    assert (
        await board.record_round_head(
            task.id, "review", "in_progress", first.stage_since, "f" * 40
        )
        is None
    )
    assert (
        await board.record_round_head(
            task.id, "qa", "in_progress", second.stage_since, HEAD
        )
        is None
    )
    assert [r.at for r in await board.rounds(task.id)] == [
        first.stage_since,
        second.stage_since,
    ]
