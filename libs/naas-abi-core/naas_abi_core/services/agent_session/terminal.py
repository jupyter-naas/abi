"""The terminal stream of a taken-over session: one PTY, many tabs.

The runner holds one ``TerminalHub`` for each TUI that runs. The hub reads the
PTY's output and gives it to each attached tab (``TerminalTab``), and writes
to the PTY the input of one tab only, the writer. A tab that attaches gets
the current screen: the last output, kept in a ring buffer in memory
(``buffer_bytes``), then a resize that makes the TUI draw again.

**Raw terminal bytes are never stored or logged.** They are in memory only:
the ring buffer, the queued input and each tab's queue. All of it goes when
the TUI ends. A log line of this module says what happened (a tab, a size, a
count of bytes), never which bytes.

Threads: the hub's tasks run on the runner's loop. A tab's methods are safe
to call from any thread: they change the hub's state under its lock, and
wake its tasks with ``call_soon_threadsafe``.
"""

from __future__ import annotations

import asyncio
import contextlib
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from naas_abi_core import logger
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    TERMINAL_MESSAGE_BYTES,
    AgentConnection,
    InvalidContentError,
    TerminalEnded,
    TerminalMessage,
    TerminalSize,
    TerminalStatus,
    TerminalStream,
)

# Why a tab's stream ended, besides the give-back reasons.
ENDED_DETACHED = "detached"  # the tab closed it
ENDED_SLOW = "slow"  # the tab did not read its output in time


@dataclass(frozen=True)
class TerminalLimits:
    # The last output kept for a tab that attaches (memory only).
    buffer_bytes: int = 256 * 1024
    # The input that waits for the PTY; more is dropped.
    input_bytes: int = 1024 * 1024
    # One message, both ways.
    message_bytes: int = TERMINAL_MESSAGE_BYTES
    # Output that a tab holds unread; past it, the tab is detached (``slow``):
    # it attaches again and gets the current screen.
    tab_backlog_bytes: int = 4 * 1024 * 1024


class _Ring:
    """The last ``limit`` bytes of the output."""

    def __init__(self, limit: int) -> None:
        self._limit = max(0, limit)
        self._data = bytearray()

    def add(self, data: bytes) -> None:
        if self._limit == 0:
            return
        self._data.extend(data)
        extra = len(self._data) - self._limit
        if extra > 0:
            del self._data[:extra]

    def snapshot(self) -> bytes:
        return bytes(self._data)

    def clear(self) -> None:
        self._data = bytearray()


def _wake(future: asyncio.Future[None]) -> None:
    if not future.done():
        future.set_result(None)


class TerminalTab(TerminalStream):
    """One tab of a ``TerminalHub`` (``TerminalStream``)."""

    def __init__(self, hub: TerminalHub, tab_id: str, size: TerminalSize) -> None:
        self.id = tab_id
        self.ended = False
        self.size = size
        self._hub = hub
        self._cond = threading.Condition()
        self._queue: deque[TerminalMessage] = deque()
        self._queued = 0  # output bytes in the queue
        self._end: TerminalEnded | None = None
        self._waiters: list[tuple[asyncio.AbstractEventLoop, asyncio.Future[None]]] = []
        # The owner's ``give_back`` for this tab (the service sets it, so IAM
        # checks the caller again); None: the hub's ``on_give_back``.
        self.on_give_back: Callable[[], None] | None = None

    # -- the hub's side ---------------------------------------------------------

    def _deliver(self, message: TerminalMessage) -> bool:
        """Queue a message for the reader. False when the tab holds more
        output than its backlog allows (the hub detaches it)."""
        with self._cond:
            if self._end is not None:
                return True
            if isinstance(message, bytes):
                if self._queued + len(message) > self._hub.limits.tab_backlog_bytes:
                    return False
                self._queued += len(message)
            self._queue.append(message)
            self._notify()
        return True

    def _finish(self, reason: str) -> None:
        """The last message: the reader gets what is queued, then the end."""
        with self._cond:
            if self._end is not None:
                return
            self._end = TerminalEnded(reason)
            self._notify()

    def _notify(self) -> None:
        self._cond.notify_all()
        waiters, self._waiters = self._waiters, []
        for loop, future in waiters:
            try:
                loop.call_soon_threadsafe(_wake, future)
            except RuntimeError:  # its loop is closed: nobody waits there
                pass

    # -- the reader's side (``TerminalStream``) ---------------------------------

    def _take(self) -> TerminalMessage | None:
        """The next message, under the lock; None when there is none yet."""
        if self._queue:
            message = self._queue.popleft()
            if isinstance(message, bytes):
                self._queued -= len(message)
            return message
        if self._end is not None:
            self.ended = True
            return self._end
        return None

    def receive(self, timeout: float | None = None) -> TerminalMessage | None:
        deadline = None if timeout is None else time.monotonic() + timeout
        with self._cond:
            while True:
                message = self._take()
                if message is not None:
                    return message
                wait = None if deadline is None else deadline - time.monotonic()
                if wait is not None and wait <= 0:
                    return None
                self._cond.wait(wait)

    async def areceive(self, timeout: float | None = None) -> TerminalMessage | None:
        loop = asyncio.get_running_loop()
        deadline = None if timeout is None else loop.time() + timeout
        while True:
            wait = None if deadline is None else deadline - loop.time()
            with self._cond:
                message = self._take()
                if message is not None:
                    return message
                if wait is not None and wait <= 0:
                    return None
                future: asyncio.Future[None] = loop.create_future()
                waiter = (loop, future)
                self._waiters.append(waiter)
            try:
                await asyncio.wait_for(future, wait)
            except TimeoutError:  # the built-in one from 3.11
                return None
            finally:
                # Timed out or cancelled: ``_notify`` will not remove it.
                with self._cond, contextlib.suppress(ValueError):
                    self._waiters.remove(waiter)

    def send(self, data: bytes) -> bool:
        return self._hub.input(self, data)

    def resize(self, cols: int, rows: int) -> None:
        self._hub.resize(self, TerminalSize(cols, rows))

    def take_keyboard(self) -> None:
        self._hub.take_keyboard(self)

    def give_back(self) -> None:
        self._hub.give_back(self)

    def close(self) -> None:
        self._hub.detach(self, ENDED_DETACHED)


class TerminalHub:
    """One TUI's PTY and its tabs.

    ``on_writer`` (``(tab id or None, previous tab id or None)``) runs when
    the writer moves, ``on_tabs`` (``(number of tabs)``) when a tab attaches
    or leaves, ``on_exit`` when the PTY's output ends (the TUI exited), each
    on the runner's loop. ``on_give_back`` (``(tab)``) runs on the caller's
    thread: it is the owner's ``give_back``, which IAM checks again."""

    def __init__(
        self,
        *,
        session_id: str,
        holder: str,
        connection: AgentConnection,
        loop: asyncio.AbstractEventLoop,
        size: TerminalSize,
        limits: TerminalLimits | None = None,
        new_id: Callable[[], str],
        on_writer: Callable[[str | None, str | None], None],
        on_tabs: Callable[[int], None],
        on_exit: Callable[[], None],
        on_give_back: Callable[[TerminalTab], None],
        state: str = "taken_over",
    ) -> None:
        self.session_id = session_id
        self.holder = holder
        self.connection = connection
        self.limits = limits or TerminalLimits()
        self.size = size
        self.state = state
        self._loop = loop
        self._new_id = new_id
        self._on_writer, self._on_tabs = on_writer, on_tabs
        self._on_exit, self._on_give_back = on_exit, on_give_back
        self._lock = threading.Lock()
        self._tabs: dict[str, TerminalTab] = {}
        self._writer: str | None = None
        self._ring = _Ring(self.limits.buffer_bytes)
        self._input: deque[bytes] = deque()
        self._input_bytes = 0
        self._input_dropped = False  # one log line for each overflow
        self._input_ready = asyncio.Event()
        self._resizing = asyncio.Lock()  # one resize at a time, in order
        self._tasks: set[asyncio.Task[Any]] = set()
        self.ended: str | None = None  # the reason, once the hub ended

    # -- life (runner's loop) ---------------------------------------------------

    def start(self) -> None:
        for coro in (self._pump_output(), self._pump_input()):
            task = asyncio.ensure_future(coro)
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    @property
    def tab_count(self) -> int:
        with self._lock:
            return len(self._tabs)

    @property
    def writer(self) -> str | None:
        with self._lock:
            return self._writer

    async def end(self, reason: str) -> None:
        """End every tab's stream with ``reason``, drop the buffered output and
        the queued input, stop the pumps. The runner closes the PTY."""
        with self._lock:
            if self.ended is not None:
                return
            self.ended = reason
            tabs = list(self._tabs.values())
            self._tabs.clear()
            self._writer = None
            self._ring.clear()
            self._input.clear()
            self._input_bytes = 0
        for tab in tabs:
            tab._finish(reason)
        current = asyncio.current_task()
        tasks = [task for task in self._tasks if task is not current]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _pump_output(self) -> None:
        """The PTY's output to the ring buffer and to each tab."""
        while True:
            try:
                data = await self.connection.read()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - by type only: no byte
                logger.warning(
                    f"agent_session {self.session_id}: the terminal's output "
                    f"ended ({type(exc).__name__})"
                )
                data = b""
            if not data:
                break
            slow: list[TerminalTab] = []
            with self._lock:
                if self.ended is not None:
                    return
                self._ring.add(data)
                tabs = list(self._tabs.values())
            for tab in tabs:
                if not tab._deliver(data):
                    slow.append(tab)
            for tab in slow:
                logger.info(
                    f"agent_session {self.session_id}: terminal tab {tab.id} "
                    "detached: it did not read its output in time"
                )
                self._detach(tab, ENDED_SLOW)
        if self.ended is None:
            self._on_exit()

    async def _pump_input(self) -> None:
        """The writer's input to the PTY, in order."""
        while True:
            await self._input_ready.wait()
            with self._lock:
                if not self._input:
                    self._input_ready.clear()
                    continue
                data = self._input.popleft()
                self._input_bytes -= len(data)
                if self._input_bytes < self.limits.input_bytes:
                    self._input_dropped = False
            try:
                await self.connection.write(data)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - by type only: no byte
                logger.info(
                    f"agent_session {self.session_id}: terminal input not "
                    f"written ({type(exc).__name__})"
                )

    # -- tabs (any thread) ------------------------------------------------------

    def attach(self, size: TerminalSize) -> TerminalTab:
        """A new tab: its status, then the current screen. The first tab, or
        a tab when no tab has the keyboard, becomes the writer."""
        tab = TerminalTab(self, self._new_id(), size)
        with self._lock:
            if self.ended is not None:
                raise RuntimeError("The terminal has ended")
            self._tabs[tab.id] = tab
            previous = self._writer
            writer = previous is None
            if writer:
                self._writer = tab.id
            screen = self._ring.snapshot()
            count = len(self._tabs)
        tab._deliver(TerminalStatus(self.state, writer, self.holder))
        if screen:
            tab._deliver(screen)
        if writer:
            self._call(self._on_writer, tab.id, previous)
            self._schedule_resize(size, redraw=True)
        else:
            self._schedule_resize(self.size, redraw=True)
        self._call(self._on_tabs, count)
        return tab

    def input(self, tab: TerminalTab, data: bytes) -> bool:
        if len(data) > self.limits.message_bytes:
            raise InvalidContentError(
                f"A terminal message is at most {self.limits.message_bytes} bytes"
            )
        with self._lock:
            if self.ended is not None or tab.id != self._writer or not data:
                return False  # a read-only tab's input is dropped
            if self._input_bytes + len(data) > self.limits.input_bytes:
                first = not self._input_dropped
                self._input_dropped = True
                queued = self._input_bytes
            else:
                self._input.append(bytes(data))
                self._input_bytes += len(data)
                first = None
        if first is None:
            self._loop.call_soon_threadsafe(self._input_ready.set)
            return True
        if first:
            logger.warning(
                f"agent_session {self.session_id}: terminal input dropped: "
                f"{queued} bytes wait for the TUI already"
            )
        return False

    def resize(self, tab: TerminalTab, size: TerminalSize) -> None:
        with self._lock:
            tab.size = size
            writer = tab.id == self._writer and self.ended is None
        if writer:
            self._schedule_resize(size)

    def take_keyboard(self, tab: TerminalTab) -> None:
        with self._lock:
            if self.ended is not None or tab.id not in self._tabs:
                return
            previous = self._writer
            if previous == tab.id:
                return
            self._writer = tab.id
            tabs = list(self._tabs.values())
        self._statuses(tabs)
        self._call(self._on_writer, tab.id, previous)
        self._schedule_resize(tab.size, redraw=True)

    def give_back(self, tab: TerminalTab) -> None:
        with self._lock:
            known = tab.id in self._tabs and self.ended is None
        if not known:
            return
        if tab.on_give_back is not None:
            tab.on_give_back()
        else:
            self._on_give_back(tab)

    def detach(self, tab: TerminalTab, reason: str) -> None:
        self._detach(tab, reason)

    def _detach(self, tab: TerminalTab, reason: str) -> None:
        with self._lock:
            if self._tabs.pop(tab.id, None) is None:
                return
            was_writer = self._writer == tab.id
            if was_writer:
                self._writer = None
            tabs = list(self._tabs.values())
            count = len(self._tabs)
        tab._finish(reason)
        if was_writer:
            self._statuses(tabs)
            self._call(self._on_writer, None, tab.id)
        self._call(self._on_tabs, count)

    def _statuses(self, tabs: list[TerminalTab]) -> None:
        writer = self.writer
        for tab in tabs:
            tab._deliver(TerminalStatus(self.state, tab.id == writer, self.holder))

    # -- helpers ------------------------------------------------------------------

    def _call(self, callback: Callable[..., None], *args: Any) -> None:
        """Run a callback of the runner on its loop."""
        try:
            self._loop.call_soon_threadsafe(callback, *args)
        except RuntimeError:  # the loop stopped: the runner has gone
            pass

    def _schedule_resize(self, size: TerminalSize, *, redraw: bool = False) -> None:
        async def resize() -> None:
            try:
                async with self._resizing:
                    if redraw and size.rows > 1:
                        # A size that does not change sends no SIGWINCH: one
                        # row less first, so the TUI draws its screen again.
                        await self.connection.resize(size.cols, size.rows - 1)
                    await self.connection.resize(size.cols, size.rows)
                    self.size = size
            except Exception as exc:  # noqa: BLE001 - by type only
                logger.info(
                    f"agent_session {self.session_id}: terminal resize failed "
                    f"({type(exc).__name__})"
                )

        def run() -> None:
            if self.ended is None:
                task = asyncio.ensure_future(resize())
                self._tasks.add(task)
                task.add_done_callback(self._tasks.discard)

        try:
            self._loop.call_soon_threadsafe(run)
        except RuntimeError:
            pass
