"""`secret.list` and `secret.run` from a coordinator's agent session. The client asks as a task's agent does, and the
request comes over the task agents' link: this `AgentTaskHandler` sends `secrets` and `secret_values` from a live
coordinator's agent session to the coordinators' secret ops, with their refusals as the board's, and every other
request where it goes today. It adds no subject or permission."""

from typing import Any

from naas_abi_core.services.work.board.domain.models import InvalidTask
from naas_abi_core.services.work.board.ports import AgentTaskHandler
from naas_abi_core.services.work.coordinators.domain.models import CoordinatorError
from naas_abi_core.services.work.coordinators.domain.secret_ops import (
    OPS,
    CoordinatorSecretOps,
)

ONLY_WORKSPACES_NAME_A_PROJECT = "Only a workspace's coordinator names a project."


class CoordinatorSecretRouting:
    def __init__(self, ops: AgentTaskHandler, secrets: CoordinatorSecretOps) -> None:
        self._ops = ops
        self._secrets = secrets

    async def handle(
        self, session_id: str, op: str, args: dict[str, Any]
    ) -> dict[str, Any]:
        if op in OPS:
            if self._secrets.serves(session_id):
                try:
                    return await self._secrets.handle(session_id, op, args)
                except (
                    CoordinatorError
                ) as refused:  # its messages name secrets, never a value
                    raise InvalidTask(str(refused)) from None
            if args.get("project") is not None:
                raise InvalidTask(ONLY_WORKSPACES_NAME_A_PROJECT)
        return await self._ops.handle(session_id, op, args)
