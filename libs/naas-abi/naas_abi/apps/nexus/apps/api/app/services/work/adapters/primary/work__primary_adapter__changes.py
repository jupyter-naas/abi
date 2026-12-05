"""Live board changes: one bus subscription in each API process, and a stream of
Server-Sent Events for each workspace (``GET /api/work/workspaces/{id}/changes``).

**Where the changes come from.** Each write of the work service puts one
``work.changed`` event in the document outbox, in the transaction of the write
(``naas_abi_core.services.work.store.change_events``). The document relay of the
serving engine publishes it on the bus, on ``outbox_topic(NAMESPACE)`` with the
partition (``project:<id>`` or ``workspace:<id>``) as the routing key. So a change
made through any API process reaches every API process.

**The hub** (``ChangeHub``, ``HUB`` in each process). It starts with the API
(``start``) and holds one bus subscription to that topic, every partition. It
reads each envelope (``read_change``), keeps only the expected fields, and gives
the change to the open streams of its workspace. ``stop`` (at shutdown) ends
every stream; the subscription ends at its next message.

**A stream** (``ChangeStream``). Each SSE message is::

    event: work.changed
    data: {"workspace": "...", "project": 42, "documents": [{"collection": "tasks", "id": "7", "version": 3}]}

``project`` is null for the workspace's own documents (its projects, workflows
and board settings). A document is named by its collection and id, with the
version the write made, or ``"deleted": true``; a put that replaced the document
whatever its version names no version. With ``"all": true`` and no documents,
every document of the project (or workspace) may have changed. The data holds
ids and versions only: the browser reads what changed through the routes, which
check each read.

There is no replay and no ``id:``: the outbox ``seq`` has gaps (the events of
both deliveries share it), so a gap tells nothing. After each connect, the
browser reads the board again. It opens the stream first, then reads, so that it
hears every change after its read. ``event: reset`` says the same: this stream
lost changes (its client was too slow), read the board again.

**Who hears what.** The stream opens only when the caller may use the feature
``work`` in a workspace IAM knows (404 otherwise, as the other routes). It sends
a change of a project only when the caller may list the project's tasks
(``work:ListTasks``); of the workspace's documents, a project only when the
caller may list it (``work:ListProjects``). Each decision is kept for
``CHECK_SECONDS`` per stream and project. Every ``CHECK_SECONDS`` the stream
checks the feature again, and ends when it is refused.

**Limits.** A comment line after ``KEEP_ALIVE_SECONDS`` with no message.
``MAX_OPEN_STREAMS`` streams in each process (a 503 after). A stream ends after
``MAX_STREAM_SECONDS`` (the browser connects again after ``RETRY_MS``, and so
proves its session again), at shutdown, and when the client goes away.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import time
import weakref
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from fastapi.concurrency import run_in_threadpool
from naas_abi_core.engine.call_context import CallContext, use_call_context
from naas_abi_core.services.document.DocumentPort import (
    OutboxEvent,
    outbox_topic,
    validate_portable_id,
)
from naas_abi_core.services.iam.guard import NEW_ID
from naas_abi_core.services.iam.names import container_name, resource_name
from naas_abi_core.services.work.iam_catalog import PROJECT, SERVICE, TASK
from naas_abi_core.services.work.store.change_events import EVENT_TYPE
from naas_abi_core.services.work.store.documents import NAMESPACE, PROJECTS

logger = logging.getLogger(__name__)

# The bus topic of the work service's change events (every partition: routing key ``#``).
TOPIC = outbox_topic(NAMESPACE)
# A comment line after this many seconds with no message.
KEEP_ALIVE_SECONDS = 15.0
# How long a stream keeps a decision of IAM, and how often it checks the feature again.
CHECK_SECONDS = 30.0
# A stream ends after this many seconds; the browser connects again.
MAX_STREAM_SECONDS = 600.0
# How long the browser waits before it connects again (the SSE ``retry`` field).
RETRY_MS = 1000
# The open streams of one process, at most.
MAX_OPEN_STREAMS = 256
# The changes that wait for one stream, at most; past it, the stream sends ``reset``.
QUEUE_SIZE = 256
# The documents one change names, at most (an outbox payload is at most 64 KB).
MAX_DOCUMENTS = 2000

RESET_EVENT = "reset"
# Headers that stop proxy buffering and caching: the messages must arrive one by one.
SSE_HEADERS = {
    "Cache-Control": "no-cache, no-transform",
    "X-Accel-Buffering": "no",
}

_COLLECTION = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_MAX_ID_LENGTH = 200
_MAX_VERSION = 2**63 - 1


# -- a change ----------------------------------------------------------------------


@dataclass(frozen=True)
class ChangedDocument:
    collection: str
    id: str
    version: int | None = None
    deleted: bool = False

    def data(self) -> dict[str, Any]:
        found: dict[str, Any] = {"collection": self.collection, "id": self.id}
        if self.deleted:
            found["deleted"] = True
        elif self.version is not None:
            found["version"] = self.version
        return found


@dataclass(frozen=True)
class BoardChange:
    """One ``work.changed`` event, with only the fields a stream sends."""

    workspace: str
    project: int | None
    documents: tuple[ChangedDocument, ...] = ()
    all: bool = False

    def data(self) -> dict[str, Any]:
        found: dict[str, Any] = {
            "workspace": self.workspace,
            "project": self.project,
            "documents": [d.data() for d in self.documents],
        }
        if self.all:
            found["all"] = True
        return found


def sse_message(change: BoardChange) -> str:
    """One SSE message. ``json.dumps`` escapes line breaks, so the data is one line."""
    data = json.dumps(change.data(), separators=(",", ":"))
    return f"event: {EVENT_TYPE}\ndata: {data}\n\n"


def reset_message(workspace: str) -> str:
    data = json.dumps({"workspace": workspace}, separators=(",", ":"))
    return f"event: {RESET_EVENT}\ndata: {data}\n\n"


def _portable(value: Any) -> str | None:
    if not isinstance(value, str) or not value or len(value) > _MAX_ID_LENGTH:
        return None
    try:
        return validate_portable_id(value)
    except ValueError:
        return None


def _document(value: Any) -> ChangedDocument | None:
    if not isinstance(value, dict) or not set(value) <= {"collection", "id", "version", "deleted"}:
        return None
    collection, id_ = value.get("collection"), _portable(value.get("id"))
    if not isinstance(collection, str) or not _COLLECTION.match(collection) or id_ is None:
        return None
    deleted = value.get("deleted", False)
    version = value.get("version")
    if deleted is not False and deleted is not True:
        return None
    if version is not None and (
        isinstance(version, bool)
        or not isinstance(version, int)
        or not 1 <= version <= _MAX_VERSION
        or deleted
    ):
        return None
    return ChangedDocument(collection, id_, version, deleted)


def read_change(payload: bytes) -> BoardChange | None:
    """A bus message as a board change, or None when it is not a ``work.changed``
    event of the expected form. The partition decides the project and the workspace
    of a workspace's documents: the payload must say the same."""
    try:
        event = OutboxEvent.from_envelope(payload)
    except Exception:  # noqa: BLE001 - not an outbox envelope
        return None
    if (
        event.namespace != NAMESPACE
        or event.type != EVENT_TYPE
        or event.delivery != "publish"
        or not isinstance(event.partition, str)
        or not isinstance(event.payload, dict)
    ):
        return None
    body = event.payload
    if not set(body) <= {"workspace", "project", "documents", "all"}:
        return None
    workspace = _portable(body.get("workspace"))
    project = body.get("project")
    kind, _, key = event.partition.partition(":")
    if workspace is None:
        return None
    if kind == "project":
        if (
            isinstance(project, bool)
            or not isinstance(project, int)
            or not re.fullmatch(r"[1-9][0-9]{0,18}", key)
            or int(key) != project
        ):
            return None
    elif kind == "workspace":
        if project is not None or key != workspace:
            return None
    else:
        return None
    every = body.get("all", False)
    listed = body.get("documents")
    if every is not False and every is not True:
        return None
    if not isinstance(listed, list) or len(listed) > MAX_DOCUMENTS or (every and listed):
        return None
    read = [_document(d) for d in listed]
    documents = tuple(d for d in read if d is not None)
    if len(documents) != len(read) or not (documents or every):
        return None
    return BoardChange(workspace, project, documents, every)


# -- the hub -----------------------------------------------------------------------


class _Marker:
    def __init__(self, name: str) -> None:
        self.name = name

    def __repr__(self) -> str:
        return self.name


CLOSED = _Marker("CLOSED")
RESET = _Marker("RESET")


class ChangeListener:
    """The changes of one workspace for one stream, on the stream's event loop."""

    def __init__(self, hub: ChangeHub, workspace: str, size: int) -> None:
        self.hub, self.workspace, self._size = hub, workspace, size
        self._loop = asyncio.get_running_loop()
        self._queue: asyncio.Queue[Any] = asyncio.Queue()
        self.closed = False

    def offer(self, item: Any) -> None:
        """From any thread (the bus's)."""
        try:
            self._loop.call_soon_threadsafe(self._put, item)
        except RuntimeError:  # the loop is closed: nobody reads
            pass

    def _put(self, item: Any) -> None:
        if self.closed:
            return
        if item is CLOSED:
            self.closed = True
        elif self._queue.qsize() >= self._size:
            # Too slow: what waits is dropped, and the client reads the board again.
            while not self._queue.empty():
                self._queue.get_nowait()
            item = RESET
        self._queue.put_nowait(item)

    async def next(self, timeout: float) -> Any:
        """The next change, ``RESET`` or ``CLOSED``; None after ``timeout`` seconds."""
        try:
            return await asyncio.wait_for(self._queue.get(), timeout=max(timeout, 0.0))
        except TimeoutError:
            return None

    def close(self) -> None:
        self.hub.remove(self)


class ChangeHub:
    """The bus subscription of one API process, and its open streams."""

    def __init__(
        self,
        *,
        max_streams: int = MAX_OPEN_STREAMS,
        queue_size: int = QUEUE_SIZE,
        keep_alive_seconds: float = KEEP_ALIVE_SECONDS,
        check_seconds: float = CHECK_SECONDS,
        max_stream_seconds: float = MAX_STREAM_SECONDS,
    ) -> None:
        self.max_streams = max_streams
        self.queue_size = queue_size
        self.keep_alive_seconds = keep_alive_seconds
        self.check_seconds = check_seconds
        self.max_stream_seconds = max_stream_seconds
        self._lock = threading.Lock()
        self._listeners: dict[str, set[ChangeListener]] = {}
        self._count = 0
        self._subscribed = False
        self._stopped = False

    @property
    def live(self) -> bool:
        """Subscribed to the bus, and not stopped."""
        return self._subscribed and not self._stopped

    @property
    def open_streams(self) -> int:
        return self._count

    def start(self, bus: Any) -> bool:
        """Subscribe to the work service's change events, once."""
        with self._lock:
            if self._subscribed or self._stopped:
                return self.live
            bus.subscribe(TOPIC, "#", self._heard)
            self._subscribed = True
        logger.info("[work] board changes: subscribed to the bus")
        return True

    def stop(self) -> None:
        """End every stream. The subscription ends at its next message."""
        with self._lock:
            self._stopped = True
            listeners = [listener for group in self._listeners.values() for listener in group]
        for listener in listeners:
            listener.offer(CLOSED)

    def open(self, workspace: str) -> ChangeListener | None:
        """A listener of ``workspace`` on the running loop; None when the process
        has ``max_streams`` open, or the hub is not live."""
        with self._lock:
            if not self.live or self._count >= self.max_streams:
                return None
            listener = ChangeListener(self, workspace, self.queue_size)
            self._listeners.setdefault(workspace, set()).add(listener)
            self._count += 1
            return listener

    def remove(self, listener: ChangeListener) -> None:
        with self._lock:
            group = self._listeners.get(listener.workspace)
            if group is None or listener not in group:
                return
            group.discard(listener)
            if not group:
                del self._listeners[listener.workspace]
            self._count -= 1

    def deliver(self, change: BoardChange) -> int:
        """Give ``change`` to the streams of its workspace; how many."""
        with self._lock:
            listeners = list(self._listeners.get(change.workspace, ()))
        for listener in listeners:
            listener.offer(change)
        return len(listeners)

    def _heard(self, payload: bytes) -> None:
        """The bus's callback, in its thread."""
        if self._stopped:
            raise StopIteration  # the bus adapters end the subscription
        change = read_change(payload)
        if change is None:
            logger.warning("[work] a board change of an unexpected form was dropped")
            return
        self.deliver(change)


HUB = ChangeHub()


def start_on_engine() -> bool:
    """Start ``HUB`` on the bus of this process's engine, when the engine has the work
    service. False with no engine, no work service or no bus: the stream is then a 503."""
    try:
        from naas_abi import ABIModule  # noqa: PLC0415

        services = ABIModule.get_instance().engine.services
        if not services.work_available():
            return False
    except Exception:  # noqa: BLE001 - no engine (a test, standalone Nexus)
        logger.debug("[work] no engine: no board changes", exc_info=True)
        return False
    # A module's engine (``EngineProxy``) has the bus, and no ``bus_available``.
    available = getattr(services, "bus_available", None)
    try:
        bus = None if callable(available) and not available() else services.bus
    except Exception:  # noqa: BLE001 - the engine has no bus
        bus = None
    if bus is None:
        logger.warning("[work] no bus: the board updates on reload only")
        return False
    return HUB.start(bus)


# -- what a stream may send --------------------------------------------------------


def _iam() -> Any:
    from naas_abi.apps.nexus.apps.api.app.services.iam import runtime  # noqa: PLC0415

    return runtime.iam()


class StreamRights:
    """The caller's decisions for one stream, each kept ``check_seconds``.

    ``feature`` checks the feature again (the route's own check). The checks of
    IAM run as the caller (``context``) in a worker thread. A project's name is
    the container IAM registered for it, else the one it gets in the workspace
    (a project just created is registered after its first write); a container
    outside the stream's workspace gives nothing."""

    def __init__(
        self,
        context: CallContext,
        workspace_container: str,
        feature: Callable[[], Awaitable[bool]],
        *,
        check_seconds: float = CHECK_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._context = context
        self._workspace = workspace_container
        self._feature = feature
        self._check_seconds = check_seconds
        self._clock = clock
        self._kept: dict[tuple[str, int], tuple[bool, float]] = {}

    async def still_open(self) -> bool:
        try:
            return await self._feature()
        except Exception:  # noqa: BLE001 - not known: the stream ends, the client connects again
            logger.warning("[work] the feature check of a board stream failed", exc_info=True)
            return False

    def _decide(self, action: str, project_id: int) -> bool:
        with use_call_context(self._context):
            iam = _iam()
            project = iam.container(SERVICE, PROJECT, str(project_id))
            if project is None:
                project = container_name(SERVICE, PROJECT, str(project_id), parent=self._workspace)
            elif not project.startswith(self._workspace + "/"):
                return False
            resource = (
                project
                if action == "ListProjects"
                else resource_name(SERVICE, TASK, NEW_ID, container=project)
            )
            return bool(iam.authorize(f"{SERVICE}:{action}", resource).allowed)

    async def allowed(self, action: str, project_id: int) -> bool:
        key = (action, project_id)
        now = self._clock()
        kept = self._kept.get(key)
        if kept is not None and kept[1] > now:
            return kept[0]
        try:
            found = await run_in_threadpool(self._decide, action, project_id)
        except Exception:  # noqa: BLE001 - not known: this change is not sent, nothing is kept
            logger.warning("[work] a board stream could not check %s", action, exc_info=True)
            return False
        if len(self._kept) > 4 * MAX_DOCUMENTS:
            self._kept.clear()
        self._kept[key] = (found, now + self._check_seconds)
        return found

    async def visible(self, change: BoardChange) -> BoardChange | None:
        """What of ``change`` the caller may hear, or None."""
        if change.project is not None:
            return change if await self.allowed("ListTasks", change.project) else None
        documents = []
        for document in change.documents:
            if document.collection == PROJECTS:
                if not document.id.isdigit() or not await self.allowed(
                    "ListProjects", int(document.id)
                ):
                    continue
            documents.append(document)
        if not documents and not change.all:
            return None
        if len(documents) == len(change.documents):
            return change
        return BoardChange(change.workspace, None, tuple(documents), change.all)


# -- the SSE body ------------------------------------------------------------------


class ChangeStream:
    """The SSE body of one listener. ``release`` gives its place back, once: when
    the body ends, when the client goes away, or when a body that never started
    is collected."""

    def __init__(self, hub: ChangeHub, listener: ChangeListener, rights: StreamRights) -> None:
        self._hub, self._listener, self._rights = hub, listener, rights
        self._lock = threading.Lock()
        self._released = False

    def release(self) -> None:
        with self._lock:
            if self._released:
                return
            self._released = True
        self._listener.close()

    def events(self) -> AsyncIterator[str]:
        body = self._events()
        weakref.finalize(body, self.release)
        return body

    async def _events(self) -> AsyncIterator[str]:
        hub, listener, rights = self._hub, self._listener, self._rights
        try:
            # The headers and a first byte go out at once.
            yield f"retry: {RETRY_MS}\n: open\n\n"
            started = checked = quiet_since = time.monotonic()
            while True:
                now = time.monotonic()
                if now - started >= hub.max_stream_seconds:
                    return
                if now - checked >= hub.check_seconds:
                    if not await rights.still_open():
                        return
                    checked = now
                wait = min(
                    hub.keep_alive_seconds - (now - quiet_since),
                    hub.max_stream_seconds - (now - started),
                    hub.check_seconds - (now - checked),
                )
                item = await listener.next(wait)
                if item is CLOSED:
                    return
                if item is RESET:
                    yield reset_message(listener.workspace)
                    quiet_since = time.monotonic()
                elif isinstance(item, BoardChange):
                    visible = await rights.visible(item)
                    if visible is not None:
                        yield sse_message(visible)
                        quiet_since = time.monotonic()
                elif time.monotonic() - quiet_since >= hub.keep_alive_seconds:
                    yield ": keep-alive\n\n"
                    quiet_since = time.monotonic()
        finally:
            self.release()


__all__ = [
    "HUB",
    "SSE_HEADERS",
    "TOPIC",
    "BoardChange",
    "ChangedDocument",
    "ChangeHub",
    "ChangeListener",
    "ChangeStream",
    "StreamRights",
    "read_change",
    "reset_message",
    "sse_message",
    "start_on_engine",
]
