import pytest

from naas_abi_core.services.work.coordinators.adapters.contracts.coordinator_board_contract import (
    CoordinatorBoardContract,
)
from naas_abi_core.services.work.coordinators.adapters.secondary.route_coordinator_board import (
    RouteCoordinatorBoard,
)
from naas_abi_core.services.work.coordinators.domain.models import CoordinatorError
from naas_abi_core.services.work.master.adapters.secondary.in_memory_api_dispatcher import (
    InMemoryApiDispatcher,
)

pytestmark = pytest.mark.anyio


def dispatcher(tasks, sessions, waits, archived) -> InMemoryApiDispatcher:
    board = {
        "tasks": tasks,
        "sessions": {str(k): v for k, v in sessions.items()},
        "projects": [],
    }
    if waits is not None:
        board["waits"] = waits

    def whole(_body, task_id):
        task = next((t for t in [*tasks, *archived] if t["id"] == int(task_id)), None)
        if task is None:
            return 404, {"detail": "No task"}
        return 200, {
            "task": task,
            "notes": [],
            "sessions": sessions.get(task["id"], []),
        }

    return InMemoryApiDispatcher(
        {
            "GET /api/work/board": lambda _body: (200, board),
            "GET /api/work/tasks/{task_id}": whole,
        }
    )


class TestRouteCoordinatorBoard(CoordinatorBoardContract):
    @pytest.fixture
    def board_with(self):
        async def make(tasks, sessions, waits, archived):
            return RouteCoordinatorBoard(dispatcher(tasks, sessions, waits, archived))

        return make


async def test_an_api_that_fails_says_so():
    board = RouteCoordinatorBoard(
        InMemoryApiDispatcher(
            {
                "GET /api/work/board": lambda _b: (500, "boom"),
                "GET /api/work/tasks/{task_id}": lambda _b, task_id: (500, "boom"),
            }
        )
    )

    with pytest.raises(CoordinatorError, match="HTTP 500"):
        await board.board()
    with pytest.raises(CoordinatorError, match="HTTP 500"):
        await board.task(4)
