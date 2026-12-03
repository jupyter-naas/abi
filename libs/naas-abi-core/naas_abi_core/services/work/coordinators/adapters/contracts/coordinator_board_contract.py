"""Generic tests every CoordinatorBoard adapter must pass. Provide a `board_with` fixture: `(tasks, sessions, waits,
archived)` → the adapter over that board, `sessions` by task id."""

TASKS = [
    {"id": 44, "project_id": 3, "title": "Talking", "stage": "In progress"},
    {"id": 45, "project_id": 4, "title": "Elsewhere", "stage": "Review"},
]
SESSIONS = {44: [{"id": 7, "task_id": 44, "agent": "build", "status": "running"}]}
WAITS = [{"id": "agent:s7", "task_id": 44, "project_id": 3, "kind": "blocked"}]
ARCHIVED = [{"id": 12, "project_id": 3, "title": "Old", "stage": "Done"}]


class CoordinatorBoardContract:
    async def test_the_board_holds_every_task_with_its_sessions_and_the_open_waits(
        self, board_with
    ):
        board = await (await board_with(TASKS, SESSIONS, WAITS, ARCHIVED)).board()

        assert [(t["id"], t["project_id"], t["stage"]) for t in board.tasks] == [
            (44, 3, "In progress"),
            (45, 4, "Review"),
        ]
        assert board.sessions == SESSIONS
        assert board.waits == WAITS

    async def test_a_board_without_waits_has_none(self, board_with):
        board = await (await board_with(TASKS, {}, None, [])).board()

        assert board.waits == [] and board.sessions == {}

    async def test_one_task_comes_whole_archived_or_not(self, board_with):
        adapter = await board_with(TASKS, SESSIONS, WAITS, ARCHIVED)

        shown = await adapter.task(44)
        assert shown["task"]["title"] == "Talking"
        assert [s["id"] for s in shown["sessions"]] == [7]
        assert (await adapter.task(12))["task"]["title"] == "Old"

    async def test_an_unknown_task_is_none(self, board_with):
        assert (
            await (await board_with(TASKS, SESSIONS, WAITS, ARCHIVED)).task(99) is None
        )
