"""Settling proposals on the board itself: the work service's own TaskBoard, called in-process. A filing carries the
proposal's idempotency key (`proposal:<organisation>:<id>`): filing the same proposal again gets the task the first
filing made. Proposal ids count per organisation, and a key is unique across the board's tasks: the organisation is
in it."""

import logging
from collections.abc import Awaitable, Callable
from typing import Literal

from naas_abi_core.services.work.board.domain.board import TaskBoard
from naas_abi_core.services.work.board.domain.models import TaskError, TaskNotFound
from naas_abi_core.services.work.coordinators.domain.proposal_models import (
    Proposal,
    ProposalRefused,
)

log = logging.getLogger(__name__)


def idempotency_key(organisation_id: str, proposal_id: int) -> str:
    """The key of the task (or subtask) a proposal of the organisation is filed as."""
    return f"proposal:{organisation_id}:{proposal_id}"


WHO = "The project coordinator"  # how the parent's note names whoever adds a subtask from a proposal


class BoardProposalTasks:
    def __init__(
        self,
        board: TaskBoard,
        organisation_id: str,
        first_owner: Callable[[int], Awaitable[str | None]] | None = None,
    ) -> None:
        """For the proposals of one organisation. `first_owner(project_id)`: whose a filed task is once its origin task
        is gone; without it, no one's."""
        self._board = board
        self._organisation_id = organisation_id
        self._first_owner = first_owner

    async def project_of(self, task_id: int) -> int | None:
        try:
            task = await self._board.task(task_id)
        except TaskNotFound:
            return None
        return None if task.archived else task.project_id

    async def owner_of(self, task_id: int) -> str | None:
        try:
            task = await self._board.task(task_id)
        except TaskNotFound:
            return None
        return None if task.archived else task.owner_id

    async def file(self, proposal: Proposal, author: str, note: str) -> tuple[int, str]:
        with _refused():
            first_owner = self._first_owner
            fallback = (
                (lambda: first_owner(proposal.project_id))
                if first_owner is not None
                else None
            )
            task, column = await self._board.file_proposal(
                proposal.project_id,
                proposal.origin_id,
                proposal.title,
                proposal.description,
                note,
                author,
                fallback,
                idempotency_key=idempotency_key(self._organisation_id, proposal.id),
            )
        return task.id, column

    async def subtask(self, proposal: Proposal, parent_id: int, note: str) -> int:
        with _refused(parent_id):
            added = await self._board.add_subtask(
                parent_id,
                proposal.title,
                proposal.description,
                who=WHO,
                idempotency_key=idempotency_key(self._organisation_id, proposal.id),
            )
        # The subtask exists: its proposal is settled whatever becomes of the note. A repeat finds the subtask, and
        # its note if it has it.
        try:
            if not any(
                n.author == "coordinator" and n.body == note.strip()
                for n in await self._board.notes(added.id)
            ):
                await self.note(added.id, "coordinator", note)
        except Exception:
            log.exception(
                "no note on subtask %s from proposal %s", added.id, proposal.id
            )
        return added.id

    async def note(self, task_id: int, author: str, body: str) -> None:
        with _refused(task_id):
            await self._board.add_note(task_id, body, author)


class _refused:
    """The board's refusal, as a ProposalRefused saying why."""

    def __init__(self, task_id: int | None = None) -> None:
        self._task_id = task_id

    def __enter__(self) -> None:
        return None

    def __exit__(self, kind, error, trace) -> Literal[False]:
        if isinstance(error, TaskNotFound) and self._task_id is not None:
            raise ProposalRefused(f"Task {self._task_id} is gone.") from error
        if isinstance(error, TaskError):
            raise ProposalRefused(str(error)) from error
        return False
