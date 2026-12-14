"""Generic tests every MasterBoard adapter must pass.

Provide a `make` fixture: `make(projects, tasks, archived)` builds the adapter over these projects (`id`, `name`) and
tasks (the board's fields, plus their `notes` and `sessions`): `tasks` on the board, `archived` off it."""

import pytest

from naas_abi_core.services.work.master.domain.models import InvalidRequest, Place

PROJECTS = [
    {"id": 1, "name": "web"},
    {"id": 2, "name": "api"},
    {"id": 3, "name": "docs"},
]
TASKS = [
    {
        "id": 44, "project_id": 2, "title": "Repair", "stage": "in_progress", "parent_id": None, "target": None,
        "base": "main", "family_branch": "work/44-repair", "landed": False, "notes": [], "sessions": [],
        "owner_id": "usr_ada",
    },
    {
        "id": 45, "project_id": 2, "title": "Its subtask", "stage": "in_progress", "parent_id": 44, "target": None,
        "base": "work/44-old", "family_branch": "work/44-repair", "landed": False, "owner_id": "usr_ada",
        "notes": [{"author": "Ada", "body": "builds on the wrong branch"}],
        "sessions": [{"session_id": "session-3", "branch": "work/45-x", "started_at": "2026-10-15T09:00:00+00:00"}],
    },
    {
        "id": 12, "project_id": 1, "title": "Fix login", "stage": "ready", "parent_id": None, "target": None,
        "base": None, "family_branch": None, "landed": False, "notes": [], "sessions": [],
        "owner_id": "usr_ada",
    },
    {
        "id": 46, "project_id": 3, "title": "Someone else's", "stage": "ready", "parent_id": None, "target": None,
        "base": None, "family_branch": None, "landed": False, "notes": [], "sessions": [],
        "owner_id": "usr_bob",
    },
]  # fmt: skip
ARCHIVED = [
    {
        "id": 7, "project_id": 1, "title": "Old", "stage": "done", "parent_id": None, "target": None, "base": "main",
        "family_branch": None, "landed": True, "notes": [], "sessions": [], "owner_id": "usr_ada",
    }
]  # fmt: skip


class MasterBoardContract:
    @pytest.fixture
    def board(self, make):
        return make(PROJECTS, TASKS, ARCHIVED)

    async def test_tasks_lists_every_task_on_the_board_with_its_project(self, board):
        listed = await board.tasks()

        assert {(t["id"], t["project"]) for t in listed} == {
            (44, "api"),
            (45, "api"),
            (12, "web"),
            (46, "docs"),
        }
        subtask = next(t for t in listed if t["id"] == 45)
        assert {k: subtask[k] for k in ("title", "stage", "parent_id", "base", "family_branch")} == {
            "title": "Its subtask", "stage": "in_progress", "parent_id": 44, "base": "work/44-old",
            "family_branch": "work/44-repair",
        }  # fmt: skip

    async def test_tasks_gives_each_task_s_owner(self, board):
        owners = {t["id"]: t["owner_id"] for t in await board.tasks()}

        assert owners == {44: "usr_ada", 45: "usr_ada", 12: "usr_ada", 46: "usr_bob"}

    @pytest.mark.parametrize("project", ["api", "API", "2"])
    async def test_tasks_of_one_project(self, board, project):
        assert sorted(t["id"] for t in await board.tasks(project)) == [44, 45]

    async def test_tasks_of_an_unknown_project_is_refused(self, board):
        with pytest.raises(InvalidRequest, match="No project"):
            await board.tasks("nope")

    async def test_show_gives_the_task_its_notes_sessions_and_project(self, board):
        shown = await board.show(45)

        assert shown["task"]["id"] == 45 and shown["task"]["base"] == "work/44-old"
        assert [n["body"] for n in shown["notes"]] == ["builds on the wrong branch"]
        assert shown["sessions"][0]["branch"] == "work/45-x"
        assert shown["project"] == {"id": 2, "name": "api"}

    async def test_show_reads_an_archived_task_too(self, board):
        assert (await board.show(7))["task"]["title"] == "Old"

    async def test_show_of_an_unknown_task_is_refused(self, board):
        with pytest.raises(InvalidRequest, match="No task 99"):
            await board.show(99)

    async def test_a_task_s_git_runs_in_its_sandbox(self, board):
        assert await board.task_place(45) == Place(2, 45, "task 45's sandbox (api)")
        with pytest.raises(InvalidRequest):
            await board.task_place(99)

    async def test_a_project_s_git_runs_in_its_checkout(self, board):
        assert await board.project_place("web") == Place(
            1, None, "project web's checkout"
        )
        with pytest.raises(InvalidRequest):
            await board.project_place("nope")
