"""Generic tests every QuietTasks adapter must pass. Provide a `quiet` fixture and a `board` fixture: a harness with
`add(project_id, stage, title="…", archived=False, subtask_of=None) -> int` (a task in that column of Standard, or a
subtask of `subtask_of` on Standard subtasks) and `order(task_id, before_id)`: the owner puts the task before the other
in their column."""

from naas_abi_core.services.work.coordinators.domain.quiet_models import QuietColumn


class QuietTasksContract:
    async def test_each_project_s_tasks_come_with_their_workflow_s_columns(
        self, quiet, board
    ):
        ready = await board.add(1, "ready", "Export")

        [task] = (await quiet.tasks([1]))[1]

        assert (task.id, task.project_id, task.title, task.stage, task.parent_id) == (
            ready,
            1,
            "Export",
            "ready",
            None,
        )
        assert [c.id for c in task.columns] == [
            "incoming",
            "scoping",
            "ready",
            "in_progress",
            "review",
            "security",
            "qa",
            "done",
        ]
        assert task.columns[0] == QuietColumn("incoming", "Incoming", incoming=True)
        assert task.columns[1] == QuietColumn(
            "scoping", "Scoping", agents=True, split=True
        )
        assert task.columns[2] == QuietColumn("ready", "Ready")
        assert task.columns[3] == QuietColumn(
            "in_progress", "In progress", agents=True, builds=True
        )
        assert (task.held, task.starts_after, task.linked) == (None, False, False)

    async def test_only_the_projects_asked_for_and_none_without_tasks(
        self, quiet, board
    ):
        one, two = await board.add(1, "ready"), await board.add(2, "incoming")

        found = await quiet.tasks([2, 3])

        assert {project: [t.id for t in tasks] for project, tasks in found.items()} == {
            2: [two]
        }
        assert await quiet.tasks([]) == {}
        assert one not in [t.id for tasks in found.values() for t in tasks]

    async def test_archived_tasks_are_left_out(self, quiet, board):
        kept = await board.add(1, "ready")
        await board.add(1, "done", archived=True)

        assert [t.id for t in (await quiet.tasks([1]))[1]] == [kept]

    async def test_in_the_board_s_order_column_by_column_then_the_owner_s_order(
        self, quiet, board
    ):
        incoming = await board.add(1, "incoming")
        first = await board.add(1, "ready")
        second = await board.add(1, "ready")
        await board.order(second, first)

        assert [t.id for t in (await quiet.tasks([1]))[1]] == [incoming, second, first]

    async def test_a_subtask_names_its_parent_and_follows_its_own_workflow(
        self, quiet, board
    ):
        parent = await board.add(1, "in_progress")
        subtask = await board.add(1, "ready", subtask_of=parent)

        tasks = {t.id: t for t in (await quiet.tasks([1]))[1]}

        assert tasks[subtask].parent_id == parent
        assert "incoming" not in [c.id for c in tasks[subtask].columns]
