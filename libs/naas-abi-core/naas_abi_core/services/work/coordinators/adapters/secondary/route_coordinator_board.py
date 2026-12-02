"""The board as coordinators read it, through the work API's own routes, as the Master's reads go
(`/api/work/board`, `/api/work/tasks/{id}`): what the web app reads. A read runs as the coordinator itself (no actor)."""

from typing import Any

from naas_abi_core.services.work.coordinators.domain.models import (
    BoardView,
    CoordinatorError,
)
from naas_abi_core.services.work.master.ports import ApiDispatcher


class RouteCoordinatorBoard:
    def __init__(self, api: ApiDispatcher) -> None:
        self._api = api

    async def board(self) -> BoardView:
        reply = await self._api.call("GET", "/api/work/board")
        if reply.status != 200 or not isinstance(reply.body, dict):
            raise CoordinatorError(
                f"The work API didn't give the board (HTTP {reply.status})."
            )
        body = reply.body
        sessions = {
            int(task_id): runs for task_id, runs in (body.get("sessions") or {}).items()
        }
        # The open waits when this API has them.
        return BoardView(
            list(body.get("tasks") or []), sessions, list(body.get("waits") or [])
        )

    async def task(self, task_id: int) -> dict[str, Any] | None:
        reply = await self._api.call("GET", f"/api/work/tasks/{task_id}")
        if reply.status == 404:
            return None
        if reply.status != 200 or not isinstance(reply.body, dict):
            raise CoordinatorError(
                f"The work API didn't give #{task_id} (HTTP {reply.status})."
            )
        return reply.body
