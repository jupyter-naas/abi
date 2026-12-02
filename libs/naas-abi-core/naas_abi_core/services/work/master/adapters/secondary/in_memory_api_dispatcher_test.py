import pytest

from naas_abi_core.services.work.actor import Actor
from naas_abi_core.services.work.master.adapters.contracts.api_dispatcher_contract import (
    ApiDispatcherContract,
)
from naas_abi_core.services.work.master.adapters.secondary.in_memory_api_dispatcher import (
    InMemoryApiDispatcher,
)

pytestmark = pytest.mark.anyio


class TestInMemoryApiDispatcher(ApiDispatcherContract):
    @pytest.fixture
    def moves(self):
        return []

    @pytest.fixture
    def dispatcher(self, moves):
        def task(body, id):
            return (
                (200, {"id": 44, "title": "Fix login"})
                if id == "44"
                else (404, {"detail": "No such task"})
            )

        def move(body, id):
            moves.append(body["stage"])
            return 200, {"id": int(id), "moved_to": body["stage"]}

        dispatcher = InMemoryApiDispatcher(
            {
                "GET /api/work/tasks/{id}": task,
                "POST /api/work/tasks/{id}/move": move,
                "DELETE /api/work/tasks/{id}": lambda body, id: (204, None),
                "GET /api/work/text": lambda body: (200, "plain"),
            }
        )
        dispatcher.route(
            "GET /api/work/me",
            lambda body: (
                200,
                {"user": dispatcher.acting.id if dispatcher.acting else None},
            ),
        )
        return dispatcher


async def test_it_records_each_call():
    dispatcher = InMemoryApiDispatcher()
    ada = Actor("user:ada", "Ada")

    await dispatcher.call("POST", "/api/work/x?y=1", {"a": 1})
    await dispatcher.call("GET", "/api/work/x", as_actor=ada)

    assert dispatcher.calls == [
        ("POST", "/api/work/x?y=1", {"a": 1}),
        ("GET", "/api/work/x", None),
    ]
    assert dispatcher.acting_as == [None, ada]
