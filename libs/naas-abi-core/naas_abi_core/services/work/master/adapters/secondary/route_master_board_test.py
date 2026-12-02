import pytest

from naas_abi_core.services.work.master.adapters.contracts.master_board_contract import (
    MasterBoardContract,
)
from naas_abi_core.services.work.master.adapters.secondary.in_memory_api_dispatcher import (
    InMemoryApiDispatcher,
)
from naas_abi_core.services.work.master.adapters.secondary.route_master_board import (
    RouteMasterBoard,
)
from naas_abi_core.services.work.master.domain.models import MasterError

pytestmark = pytest.mark.anyio


def api(projects, tasks, archived) -> InMemoryApiDispatcher:
    """The routes the web app reads, as the work API shapes them."""

    def task_json(task):
        return {k: v for k, v in task.items() if k not in ("notes", "sessions")}

    def whole(body, id):
        task = next((t for t in [*tasks, *archived] if t["id"] == int(id)), None)
        if task is None:
            return 404, {"detail": "No such task"}
        return 200, {
            "task": task_json(task),
            "notes": task["notes"],
            "files": [],
            "sessions": task["sessions"],
        }

    listed = [{**p, "workspace_id": "w1", "instructions": ""} for p in projects]
    return InMemoryApiDispatcher(
        {
            "GET /api/work/board": lambda body: (
                200,
                {"tasks": [task_json(t) for t in tasks], "projects": listed},
            ),
            "GET /api/work/projects": lambda body: (200, {"projects": listed}),
            "GET /api/work/tasks/{id}": whole,
        }
    )


class TestRouteMasterBoard(MasterBoardContract):
    @pytest.fixture
    def make(self):
        def build(projects, tasks, archived):
            return RouteMasterBoard(api(projects, tasks, archived))

        return build


async def test_an_api_that_fails_says_so():
    board = RouteMasterBoard(
        InMemoryApiDispatcher(
            {"GET /api/work/board": lambda body: (500, {"detail": "boom"})}
        )
    )

    with pytest.raises(MasterError, match="HTTP 500"):
        await board.tasks()
