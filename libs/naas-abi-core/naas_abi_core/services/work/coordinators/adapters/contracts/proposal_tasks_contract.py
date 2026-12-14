"""Generic tests every ProposalTasks adapter must pass. Provide a `tasks` fixture and a `board` fixture: a harness with
`add(project_id, archived=False, stage="in_progress", owner_id=None) -> int` (a top-level task), `archive(task_id)` (the task and its
subtasks leave the board), `notes(task_id) -> [(author, body)]` and `made(task_id) -> {title, description, stage, from_task_id, parent_id}`. Projects 1 and 2 exist; project 1's
workflow for new tasks has an Incoming column labelled Incoming."""

import dataclasses
from datetime import UTC, datetime

import pytest

from naas_abi_core.services.work.coordinators.domain.proposal_models import (
    Proposal,
    ProposalRefused,
)

T0 = datetime(2026, 11, 13, 9, 0, tzinfo=UTC)


def proposal(
    origin_id: int, project_id: int = 1, title: str = "Flaky upload test"
) -> Proposal:
    return Proposal(
        7,
        project_id,
        origin_id,
        f"the Builder agent of task {origin_id}",
        title,
        "It fails 1 in 8.",
        T0,
    )


class ProposalTasksContract:
    async def test_a_task_s_project_or_none_when_it_is_gone_or_archived(
        self, tasks, board
    ):
        one, two, archived = (
            await board.add(1),
            await board.add(2),
            await board.add(1, archived=True),
        )

        assert await tasks.project_of(one) == 1
        assert await tasks.project_of(two) == 2
        assert await tasks.project_of(archived) is None
        assert await tasks.project_of(999) is None

    async def test_a_task_s_owner_or_none_when_it_has_none_is_gone_or_archived(
        self, tasks, board
    ):
        ann, nobody, archived = (
            await board.add(1, owner_id="ann"),
            await board.add(1),
            await board.add(1, archived=True, owner_id="ann"),
        )

        assert await tasks.owner_of(ann) == "ann"
        assert await tasks.owner_of(nobody) is None
        assert await tasks.owner_of(archived) is None
        assert await tasks.owner_of(999) is None

    async def test_filing_makes_a_task_in_incoming_from_its_origin_with_the_note(
        self, tasks, board
    ):
        origin = await board.add(1)

        task_id, column = await tasks.file(
            proposal(origin), "coordinator", "Filed: worth its own task."
        )

        assert column == "Incoming"
        made = await board.made(task_id)
        assert (
            made["title"],
            made["description"],
            made["from_task_id"],
            made["parent_id"],
        ) == ("Flaky upload test", "It fails 1 in 8.", origin, None)
        assert await board.notes(task_id) == [
            ("coordinator", "Filed: worth its own task.")
        ]

    async def test_filing_signs_the_note_as_told(self, tasks, board):
        task_id, _ = await tasks.file(
            proposal(await board.add(1)), "work", "Filed: not settled in time."
        )

        assert await board.notes(task_id) == [("work", "Filed: not settled in time.")]

    async def test_filing_from_an_origin_gone_keeps_its_number(self, tasks, board):
        task_id, _ = await tasks.file(proposal(999), "work", "Filed.")

        assert (await board.made(task_id))["from_task_id"] == 999

    async def test_a_subtask_goes_under_its_parent_with_the_note(self, tasks, board):
        origin, parent = await board.add(1), await board.add(1)

        task_id = await tasks.subtask(
            proposal(origin), parent, "Made a subtask: part of this job."
        )

        made = await board.made(task_id)
        assert (made["title"], made["parent_id"]) == ("Flaky upload test", parent)
        assert await board.notes(task_id) == [
            ("coordinator", "Made a subtask: part of this job.")
        ]

    async def test_a_note_lands_on_the_task_signed(self, tasks, board):
        task = await board.add(1)

        await tasks.note(task, "coordinator", "Folded in: same bug.")

        assert await board.notes(task) == [("coordinator", "Folded in: same bug.")]

    async def test_a_note_on_a_task_gone_or_archived_is_refused(self, tasks, board):
        archived = await board.add(1, archived=True)

        for task_id in (archived, 999):
            with pytest.raises(ProposalRefused):
                await tasks.note(task_id, "coordinator", "x")

    async def test_a_subtask_of_a_parent_gone_is_refused(self, tasks, board):
        with pytest.raises(ProposalRefused):
            await tasks.subtask(proposal(await board.add(1)), 999, "x")

    async def test_filing_the_same_proposal_again_gives_the_task_the_first_filing_made(
        self, tasks, board
    ):
        origin = await board.add(1)
        first, column = await tasks.file(proposal(origin), "coordinator", "Filed.")

        again, again_column = await tasks.file(
            proposal(origin), "coordinator", "Filed."
        )

        assert (again, again_column) == (first, column)
        assert await board.notes(first) == [("coordinator", "Filed.")]
        other = await tasks.file(
            dataclasses.replace(proposal(origin), id=8), "coordinator", "Filed."
        )
        assert other[0] != first

    async def test_a_subtask_from_the_same_proposal_again_is_the_one_the_first_add_made(
        self, tasks, board
    ):
        origin, parent = await board.add(1), await board.add(1)
        first = await tasks.subtask(proposal(origin), parent, "Part of this job.")

        again = await tasks.subtask(proposal(origin), parent, "Part of this job.")

        assert again == first
        assert await board.notes(first) == [("coordinator", "Part of this job.")]

    async def test_a_subtask_from_the_same_proposal_again_is_found_once_its_parent_is_archived(
        self, tasks, board
    ):
        origin, parent = await board.add(1), await board.add(1)
        first = await tasks.subtask(proposal(origin), parent, "Part of this job.")
        await board.archive(parent)

        again = await tasks.subtask(proposal(origin), parent, "Part of this job.")

        assert again == first
        assert await board.notes(first) == [("coordinator", "Part of this job.")]

    async def test_a_first_subtask_of_an_archived_parent_is_refused(self, tasks, board):
        parent = await board.add(1, archived=True)

        with pytest.raises(ProposalRefused):
            await tasks.subtask(proposal(await board.add(1)), parent, "x")
