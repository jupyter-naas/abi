"""The board's owner change hook, as the coordinators hear it: a task handed over to another person leaves its old
owner's chain and goes to its new owner's. Routing drops what the old owner's coordinators and threads held of its
waits, and reads the waits again (`WaitRouting.handed_over`); then each thread of the old owner's that followed it stops
following it, with a line in its log (`Threads.handed_over`)."""

import asyncio
import logging
from typing import Protocol

from naas_abi_core.services.work.coordinators.domain.routing import WaitRouting
from naas_abi_core.services.work.coordinators.domain.threads import Threads

log = logging.getLogger(__name__)


class HandedOver(Protocol):
    """A task as the hook reads it: its id and its owner now."""

    @property
    def id(self) -> int: ...

    @property
    def owner_id(self) -> str | None: ...


class BoardHandOvers:
    def __init__(self, routing: WaitRouting, threads: Threads) -> None:
        self._routing = routing
        self._threads = threads
        self._pending: set[asyncio.Task[None]] = set()

    def heard(self, task: HandedOver, before: str | None) -> None:
        """The board's `on_owner_change` listener: synchronous, as the board's listeners are. The threads' part runs in
        the background; `settled` waits for it."""
        self._routing.handed_over(task.id, before, task.owner_id)
        try:
            job = asyncio.get_running_loop().create_task(
                self._unfollow(task.id, task.owner_id)
            )
        except RuntimeError:
            log.warning("no loop: the threads that follow #%s keep it", task.id)
            return
        self._pending.add(job)
        job.add_done_callback(self._pending.discard)

    async def _unfollow(self, task_id: int, after: str | None) -> None:
        try:
            await self._threads.handed_over(task_id, after)
        except Exception:
            log.exception("the threads that follow #%s could not let it go", task_id)

    async def settled(self) -> None:
        """Waits for the threads' part of each hand-over heard so far: for tests."""
        while self._pending:
            await asyncio.gather(*list(self._pending))
