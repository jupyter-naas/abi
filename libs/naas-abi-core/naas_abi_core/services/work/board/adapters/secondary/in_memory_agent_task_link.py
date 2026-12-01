from typing import Any

from naas_abi_core.services.work.board.domain.models import Unreachable
from naas_abi_core.services.work.board.ports import AgentTaskHandler


class _Client:
    def __init__(self, link: "InMemoryAgentTaskLink", session_id: str) -> None:
        self._link = link
        self._session_id = session_id

    async def request(self, op: str, args: dict[str, Any]) -> dict[str, Any]:
        if self._link.handler is None:
            raise Unreachable("The work service did not answer.")
        return await self._link.handler.handle(self._session_id, op, args)


class InMemoryAgentTaskLink:
    """The agent link in one process: an agent session's client calls the handler the service serves."""

    def __init__(self) -> None:
        self.handler: AgentTaskHandler | None = None

    async def start(self) -> None:
        """Nothing to connect."""

    async def serve_agent_tasks(self, handler: AgentTaskHandler) -> None:
        self.handler = handler

    def client(self, session_id: str) -> _Client:
        return _Client(self, session_id)
