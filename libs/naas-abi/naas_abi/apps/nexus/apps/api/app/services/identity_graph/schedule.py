"""When the identity graph and the platform's graphs are rebuilt.

A change (an identity event, a role, a workspace's offer) asks for a sync; the ones asked
within ``delay`` seconds are one. A change that arrives while a sync runs is not in the
snapshot that sync read: another follows it.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable


class SyncSchedule:
    def __init__(self, run: Callable[[], Awaitable[None]], delay: float = 2.0) -> None:
        self._run = run
        self._delay = delay
        self._loop: asyncio.AbstractEventLoop | None = None
        self._asked = False
        self._task: asyncio.Task[None] | None = None

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        """The application's loop: what a change in a worker thread is synced on."""
        self._loop = loop

    def ask(self) -> None:
        """Sync soon. From any thread; without a loop (a script), nothing."""
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        loop = self._loop if self._loop is not None else running
        if loop is None or loop.is_closed():
            return
        if loop is running:
            self._ask()
        else:
            loop.call_soon_threadsafe(self._ask)

    def _ask(self) -> None:
        self._asked = True
        if self._task is None or self._task.done():
            self._task = asyncio.get_running_loop().create_task(self._serve())

    async def _serve(self) -> None:
        while self._asked:
            await asyncio.sleep(self._delay)
            self._asked = False
            await self._run()
