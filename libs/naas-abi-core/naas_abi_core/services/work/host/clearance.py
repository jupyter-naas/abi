"""What the work service asks again right before an act that waited (`Clearance`): a start from the queue, the fires of
the schedules, a merge.

**The stop of all agents** (`AgentSessions.agents_stop`, a platform administrator's) is read from the `agent_session`
service as the engine. While it holds, or while it can't be read, each of them is held: nothing starts, nothing merges,
and nothing is lost. They go on once a person allows agents again. With no `agent_session` service here there is no
such stop.

**The limits of the person** it acts for are read from IAM as they are now, for that person alone: an agent's account, or
the engine, that acts for them holds no feature of its own, and its own rights are checked where it acts.

- The `work` feature in the task's workspace (`nexus:UseFeature` on its switch), as the Work routes check it.
- A start from the queue: one of the rights that put a start there (`STARTS`). A cap of the work service at `read` takes
  them all; a person who lost only one of them keeps what the others start. A start by hand needs `work:StartRun` too,
  checked where the start is made.
- A merge: `work:LandTask` on the task. The right to merge on the forge is checked by the merge itself.

**A read that failed decides nothing** (`Cleared.unread`): the act is not made and not refused. It is asked again.

**Limit.** A right that a person has only by a group of their sign-in counts while their own call goes on. A start from
the queue, and a landing that goes on after a restart, are decided with what IAM stores."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from naas_abi_core.engine.call_context import (
    CallContext,
    as_service_account,
    current_call_context,
)
from naas_abi_core.services.iam.IAMPorts import IAuthorizer
from naas_abi_core.services.work.runs.domain.models import CLEAR, Cleared

log = logging.getLogger(__name__)

USE_FEATURE = "nexus:UseFeature"
LAND = "work:LandTask"
# What puts a start in the queue: a start by hand, and the moves, the approvals and the new tasks that start the agent
# of a column.
STARTS = ("work:StartRun", "work:MoveTask", "work:CreateTask", "work:ApproveStage")

STOPPED = "All agents are stopped by a platform administrator: it goes on once they allow agents again."
STOP_NOT_READ = "Whether all agents are stopped could not be read: it is asked again."
NOT_READ = "Whether you may still do this could not be read: it is asked again."
NO_FEATURE_TO_START = (
    "You may not use Work in this workspace any more, so the agent that waited for a place did not start: ask an "
    "administrator of the workspace."
)
NO_RIGHT_TO_START = (
    "You may not start agents or move tasks here any more, so the agent that waited for a place did not start: ask an "
    "administrator of the workspace."
)
NO_FEATURE_TO_LAND = (
    "You may not use Work in this workspace any more, so nothing merged: ask an administrator of the workspace."
)
NO_RIGHT_TO_LAND = (
    "You may not land this task any more (work:LandTask), so nothing merged: ask an administrator of the workspace."
)


class IAMClearance:
    """`Clearance` on IAM and on the `agent_session` service.

    `place(task_id)`: the task's IAM name, and the name of the `work` feature's switch in its workspace; called in a
    worker thread, in the call's context. `authorizer`: IAM's; None (no IAM here): every person may. `agents_stop`: the
    service's read; None: no service, so no stop."""

    def __init__(
        self,
        place: Callable[[int], tuple[str, str]],
        authorizer: IAuthorizer | None,
        agents_stop: Callable[[], Any] | None,
    ) -> None:
        self._place = place
        self._authorizer = authorizer
        self._agents_stop = agents_stop

    async def agents(self) -> Cleared:
        return await asyncio.to_thread(self._agents)

    async def start(self, task_id: int) -> Cleared:
        return await asyncio.to_thread(
            self._ask, task_id, STARTS, NO_FEATURE_TO_START, NO_RIGHT_TO_START
        )

    async def merge(self, task_id: int) -> Cleared:
        return await asyncio.to_thread(
            self._ask, task_id, (LAND,), NO_FEATURE_TO_LAND, NO_RIGHT_TO_LAND
        )

    def _agents(self) -> Cleared:
        if self._agents_stop is None:
            return CLEAR
        try:
            with as_service_account("engine"):
                stopped = self._agents_stop().stopped
        except Exception as error:  # noqa: BLE001 - not known: nothing starts
            log.warning(
                "work: whether all agents are stopped was not read (%s)",
                type(error).__name__,
            )
            return Cleared(held=STOP_NOT_READ, unread=True)
        return Cleared(held=STOPPED) if stopped else CLEAR

    def _ask(
        self, task_id: int, actions: tuple[str, ...], no_feature: str, no_right: str
    ) -> Cleared:
        halted = self._agents()
        if halted.held is not None:
            return halted
        if self._authorizer is None:
            return CLEAR
        context = current_call_context()
        # The person alone, with the groups that their own call carries. A call for no person is its account's.
        who = CallContext(principal=context.user or context.principal)
        feature = context.user is not None
        try:
            task, switch = self._place(task_id)
            if (
                feature
                and not self._authorizer.check(who, USE_FEATURE, switch).allowed
            ):
                return Cleared(refused=no_feature)
            if any(
                self._authorizer.check(who, action, task).allowed for action in actions
            ):
                return CLEAR
        except Exception as error:  # noqa: BLE001 - nobody said no: asked again
            log.warning(
                "work: the limits on task #%d were not read (%s)",
                task_id,
                type(error).__name__,
            )
            return Cleared(held=NOT_READ, unread=True)
        return Cleared(refused=no_right)
