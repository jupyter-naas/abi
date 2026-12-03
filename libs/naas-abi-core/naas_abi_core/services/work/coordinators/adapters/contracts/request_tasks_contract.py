"""Generic tests every RequestTasks adapter must pass. Provide a `tasks` fixture and a `board` fixture: a harness with
`add(project_id=1, stage="review", archived=False, held=None) -> int` (a top-level task that lands when done, on
Standard; `held` "lifts" holds it in a way lifting clears, "stays" in a way it doesn't), `notes(task_id) -> [(author,
body)]`, `landed -> [task_id]` (the landings asked for) and `refuse_landing(why)` (the next landing is refused, saying
why)."""

import pytest

from naas_abi_core.services.work.coordinators.domain.models import ActionRefused
from naas_abi_core.services.work.coordinators.domain.request_models import (
    ChangedMeanwhile,
)


async def as_is(tasks, task_id):
    """The column and last change a step expects of the task as it is now."""
    task = await tasks.task(task_id)
    return task.stage, task.changed_at


class RequestTasksContract:
    async def test_a_task_as_requests_check_it(self, tasks, board):
        task_id = await board.add(1, stage="review")

        task = await tasks.task(task_id)

        assert (
            task.id,
            task.project_id,
            task.stage,
            task.archived,
            task.held,
            task.lands,
        ) == (task_id, 1, "review", False, None, True)
        assert task.label("done") == "Done" and task.column("Done").id == "done"
        assert task.changed_at is not None

    async def test_none_when_there_is_no_such_task_and_archived_ones_say_so(
        self, tasks, board
    ):
        archived = await board.add(1, archived=True)

        assert await tasks.task(999) is None
        assert (await tasks.task(archived)).archived is True

    async def test_a_held_task_says_why(self, tasks, board):
        task = await tasks.task(await board.add(1, held="lifts"))

        assert task.held

    async def test_a_move_is_the_owner_s_to_any_column_and_changes_the_task(
        self, tasks, board
    ):
        task_id = await board.add(1, stage="review")
        before = await tasks.task(task_id)

        await tasks.move(task_id, "scoping", *await as_is(tasks, task_id))

        after = await tasks.task(task_id)
        assert after.stage == "scoping" and after.changed_at != before.changed_at

    async def test_a_move_to_a_column_the_workflow_lacks_is_refused(self, tasks, board):
        task_id = await board.add(1)

        with pytest.raises(ActionRefused):
            await tasks.move(task_id, "nowhere", *await as_is(tasks, task_id))

    async def test_a_change_expecting_another_column_changes_nothing(
        self, tasks, board
    ):
        task_id = await board.add(1, stage="review")
        _, since = await as_is(tasks, task_id)

        for act in (
            lambda: tasks.move(task_id, "scoping", "ready", since),
            lambda: tasks.choose_landing(task_id, False, "ready", None),
            lambda: tasks.land(task_id, "ready", None),
        ):
            with pytest.raises(ChangedMeanwhile):
                await act()
        assert await as_is(tasks, task_id) == ("review", since)
        assert (await tasks.task(task_id)).lands is True and board.landed == []

    async def test_a_change_after_the_task_was_saved_again_changes_nothing(
        self, tasks, board
    ):
        task_id = await board.add(1, stage="review")
        stage, since = await as_is(tasks, task_id)
        await tasks.choose_landing(
            task_id, False, stage, None
        )  # saved again since `since`

        with pytest.raises(ChangedMeanwhile):
            await tasks.move(task_id, "scoping", stage, since)
        with pytest.raises(ChangedMeanwhile):
            await tasks.choose_landing(task_id, True, stage, since)
        assert (await tasks.task(task_id)).stage == "review" and (
            await tasks.task(task_id)
        ).lands is False

    async def test_lifting_a_hold_leaves_it_where_it_is(self, tasks, board):
        task_id = await board.add(1, stage="review", held="lifts")

        await tasks.lift_hold(task_id, *await as_is(tasks, task_id))

        after = await tasks.task(task_id)
        assert (after.held, after.stage) == (None, "review")

    async def test_a_hold_lifting_wouldn_t_clear_is_refused_with_nothing_saved(
        self, tasks, board
    ):
        task_id = await board.add(1, stage="review", held="stays")
        before = await tasks.task(task_id)

        with pytest.raises(ActionRefused, match="would stay held"):
            await tasks.lift_hold(task_id, before.stage, before.changed_at)

        assert await tasks.task(task_id) == before

    async def test_landing_switches_off_and_on(self, tasks, board):
        task_id = await board.add(1)

        await tasks.choose_landing(task_id, False, "review", None)
        assert (await tasks.task(task_id)).lands is False
        await tasks.choose_landing(task_id, True, "review", None)
        assert (await tasks.task(task_id)).lands is True

    async def test_an_archived_task_takes_no_landing_switch(self, tasks, board):
        task_id = await board.add(1, archived=True)

        with pytest.raises(ActionRefused):
            await tasks.choose_landing(task_id, False, "done", None)

    async def test_land_asks_for_the_landing_and_says_why_it_is_refused(
        self, tasks, board
    ):
        task_id = await board.add(1, stage="done")

        await tasks.land(task_id, *await as_is(tasks, task_id))
        assert board.landed == [task_id]
        board.refuse_landing("Move the task to Done to land it.")
        with pytest.raises(ActionRefused, match="Move the task to Done"):
            await tasks.land(task_id, "done", None)

    async def test_a_note_is_signed_work(self, tasks, board):
        task_id = await board.add(1)

        await tasks.note(task_id, "Approved from the acme/web coordinator's request 3.")

        assert await board.notes(task_id) == [
            ("work", "Approved from the acme/web coordinator's request 3.")
        ]

    async def test_a_task_gone_refuses_every_change(self, tasks, board):
        for act in (
            lambda: tasks.land(999, "done", None),
            lambda: tasks.move(999, "done", "review", None),
            lambda: tasks.lift_hold(999, "review", None),
            lambda: tasks.choose_landing(999, False, "review", None),
            lambda: tasks.note(999, "x"),
        ):
            with pytest.raises(ActionRefused):
                await act()
