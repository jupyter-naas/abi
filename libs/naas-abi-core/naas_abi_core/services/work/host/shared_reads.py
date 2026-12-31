"""One read for everyone who asks for the same thing at the same moment.

When people have a board open, a change of it, or a start of the API, makes all their browsers read it at once. The
read itself is the same for each of them: only what each one may see of it differs, and that is decided after it.

A request takes only a read that began after it came, so nobody gets an answer older than their question: while a read
runs, those who come wait for the next one, and share it."""

import asyncio
import dataclasses
from collections.abc import Awaitable, Callable, Hashable
from typing import Any, TypeVar

from naas_abi_core.engine.call_context import as_service_account

T = TypeVar("T")


@dataclasses.dataclass(eq=False)
class _Read:
    task: asyncio.Task[Any]
    waiting: int = 0


class SharedReads:
    """On one event loop: the host's."""

    def __init__(self) -> None:
        # By what is asked: the read that runs, then the next one.
        self._lines: dict[Hashable, list[_Read]] = {}

    async def get(self, asked: Hashable, read: Callable[[], Awaitable[T]]) -> T:
        """What `read` gives, from a read that began after this call. It runs as the engine, for no caller in
        particular: the caller decides after it what each person sees. Its error is the error of all who share it."""
        line = self._lines.setdefault(asked, [])
        if len(line) < 2:
            before = line[-1].task if line else None
            with as_service_account("engine"):
                task = asyncio.get_running_loop().create_task(self._after(before, read))
            line.append(new := _Read(task))
            task.add_done_callback(lambda _: self._leaves(asked, new))
        mine = line[-1]
        mine.waiting += 1
        try:
            return await asyncio.shield(mine.task)
        finally:
            mine.waiting -= 1
            if not mine.waiting and not mine.task.done():
                self._leaves(asked, mine)  # nobody waits for it: nobody may join it now
                mine.task.cancel()

    @staticmethod
    async def _after(
        before: asyncio.Task[Any] | None, read: Callable[[], Awaitable[T]]
    ) -> T:
        if before is not None:
            await asyncio.wait({before})
        return await read()

    def _leaves(self, asked: Hashable, read: _Read) -> None:
        line = self._lines.get(asked, [])
        if read in line:
            line.remove(read)
        if not line:
            self._lines.pop(asked, None)
