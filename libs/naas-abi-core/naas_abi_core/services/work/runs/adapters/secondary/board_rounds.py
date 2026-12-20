"""`RoundRecords` on the board: the review rounds a workspace's `TaskBoard` keeps on its tasks' move events."""

from __future__ import annotations

from datetime import datetime

from naas_abi_core.services.work.board.domain.board import TaskBoard


class BoardRounds:
    def __init__(self, board: TaskBoard) -> None:
        self._board = board

    async def record_head(
        self, task_id: int, source: str, target: str, at: datetime, head: str
    ) -> bool:
        return (
            await self._board.record_round_head(task_id, source, target, at, head)
            is not None
        )

    async def latest_head(self, task_id: int) -> str | None:
        rounds = await self._board.rounds(task_id)
        return rounds[-1].head if rounds else None
