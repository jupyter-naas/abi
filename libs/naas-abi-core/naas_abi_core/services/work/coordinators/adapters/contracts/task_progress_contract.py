"""Generic tests every TaskProgress adapter must pass. Provide a `progress` fixture and a `board` fixture: a harness with
`add(stage, archived=False, subtask=False) -> int` (a task in that column of Standard, or of Standard subtasks with
`subtask`) and `move(task_id, stage)`."""


class TaskProgressContract:
    async def test_each_task_s_columns_left_before_done(self, progress, board):
        incoming, ready, review, done = [
            await board.add(stage) for stage in ("incoming", "ready", "review", "done")
        ]

        assert await progress.columns_left([incoming, ready, review, done]) == {
            incoming: 7,
            ready: 5,
            review: 3,
            done: 0,
        }

    async def test_a_subtask_counts_on_its_own_workflow(self, progress, board):
        subtask = await board.add("review", subtask=True)

        assert await progress.columns_left([subtask]) == {subtask: 2}

    async def test_a_task_gone_or_archived_is_left_out(self, progress, board):
        kept, archived = await board.add("qa"), await board.add("done", archived=True)

        assert await progress.columns_left([kept, archived, 999]) == {kept: 1}
        assert await progress.columns_left([]) == {}

    async def test_a_task_counts_from_where_it_is_now(self, progress, board):
        task = await board.add("ready")
        assert await progress.columns_left([task]) == {task: 5}

        await board.move(task, "security")

        assert await progress.columns_left([task]) == {task: 2}
