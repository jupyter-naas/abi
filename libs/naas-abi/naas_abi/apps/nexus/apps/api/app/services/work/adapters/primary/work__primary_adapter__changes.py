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
the change to the open streams of its workspace. It watches the thread of its
subscription: when the thread ends (a lost bus), it logs one warning and subscribes
again, after 1 s, then up to 30 s between tries; a try counts when its thread still
runs ``CONFIRM_SECONDS`` later. The open streams stay open meanwhile, and get
``reset`` when the hub subscribes again. A hub that has not started (no bus) or is
stopped opens no stream (the route answers 503). ``stop`` ends every stream; the
subscription ends at its next message. The API stops its hub when uvicorn is told
to exit (``stop_on_exit``), as uvicorn waits for the open responses before the
shutdown of the app.

**A stream** (``ChangeStream``). Each SSE message is::

    event: work.changed
    data: {"workspace": "...", "project": 42, "documents": [{"collection": "task_cards", "id": "7", "version": 3}]}

``project`` is null for the workspace's own documents. A document is named by its
collection and id, with the version the write made, or ``"deleted": true``; a put
that replaced the document whatever its version names no version. With
``"all": true`` and no documents, every document of the project (or workspace)
may have changed. The data holds ids and versions only: the browser reads what
changed through the routes, which check each read.

Delivery is best effort: at most once to a stream, and the relay may publish an
event again. There is no replay and no ``id:``: the outbox ``seq`` has gaps (the
events of both deliveries share it), so a gap tells nothing. After each connect,
the browser reads the board again. It opens the stream first, then reads, so
that it hears every change after its read. ``event: reset`` says the same: this
stream lost changes (its client was too slow, the bus subscription was lost, or
IAM could not decide what it may hear: once at the first failure, and once when a
check succeeds again, for the changes dropped in between), read the board again.

**Who hears what.** The stream opens only when the caller may use the feature
``work`` in a workspace IAM knows (404 otherwise, as the other routes). It sends
only the documents the board reads, each when the caller may list it, as the
routes do:

* of a project (``TASK_COLLECTIONS``): a task's documents, each when the caller
  may list that task (``work:ListTasks`` on its own name); the task is the
  document's id, or its first part (``<task>:...``). A document whose id names no
  task (files, notes, a run of an older server, ...) is not sent;
* of a project, its schedules (``SCHEDULES``, id ``<project>:<schedule>``), each
  when the caller may list that schedule (``work:ListSchedules`` on its own name);
  a schedule document of another project's id is not sent;
* of the workspace: a project when the caller may list it (``work:ListProjects``),
  a workflow when the caller may list it (``work:ListWorkflows``), and the
  workspace's default workflow (``workspace_workflows``) when the caller may list
  its workflows. No route reads the other documents of the workspace partition
  (settings, coordinators, Master sessions): they are not sent;
* ``"all": true`` of a project when the caller may list the project
  (``work:ListProjects`` on its container), whatever tasks it may list: ``all``
  tells only that the project changed. Of the workspace, to each stream (the
  routes check each read).

**The coordinators panel.** A coordinator's and a Master's documents are each one
person's: the event names that person with the document (``person``), and a stream
sends it only to that person, when they may read it (``work:GetCoordinator`` on the
coordinator, or on their Master, as the routes check). The coordinator is the one of
the document's partition: the project's, the workspace's, or the organisation's.
These are ``COORDINATOR_COLLECTIONS``, ``COORDINATOR_REQUESTS``, ``MASTER_SESSIONS``
and ``MASTER_REQUESTS``. A request (a coordinator's, a Master's) of another person goes
also to a request approver: a caller who holds ``work:ApproveRequest`` on its project
(a project coordinator's request), else on the projects of the workspace (a
workspace coordinator's) or of the organisation (an organisation coordinator's, a
Master's). The routes then list only the requests that name the caller. The
``person`` field is never sent.

An organisation's partition (its coordinators', its Masters' documents) has no
workspace: its event names the organisation, and the hub gives it to the streams of
each workspace of that organisation (``ChangeHub.open``'s ``organisation``). A stream
sends it with its own workspace, ``project`` null, and ``"organisation"``. Its
``"all": true`` (too many documents to name) goes to each such stream: it names no
document, and the routes check each read.

One change makes one ``iam.filter`` for each action, as the caller (with the
caller's context vars), on a pool of ``CHECK_THREADS`` threads that all streams
share. Each decision is kept for
``CHECK_SECONDS`` per stream. Every ``CHECK_SECONDS`` the stream checks the
feature again, and ends when it is refused.

**Limits.** A comment line after ``KEEP_ALIVE_SECONDS`` with no message.
``MAX_OPEN_STREAMS`` streams in each process (a 503 after), ``MAX_USER_STREAMS``
of one user (a 429 after). A stream ends after ``MAX_STREAM_SECONDS`` (the
browser connects again after ``RETRY_MS``, and so proves its session again), at
shutdown, and when the client goes away.
"""

from __future__ import annotations

import asyncio
import contextvars
import functools
import json
import logging
import re
import signal
import threading
import time
import weakref
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from typing import Any

from naas_abi_core.engine.call_context import CallContext, call_subject, use_call_context
from naas_abi_core.services.document.DocumentPort import (
    OutboxEvent,
    outbox_topic,
    validate_portable_id,
)
from naas_abi_core.services.iam.guard import NEW_ID
from naas_abi_core.services.iam.names import (
    ancestors,
    container_name,
    parse_container,
    resource_name,
)
from naas_abi_core.services.work.coordinators.domain.models import valid_person
from naas_abi_core.services.work.iam_catalog import (
    COORDINATOR,
    MASTER,
    PROJECT,
    SCHEDULE,
    SERVICE,
    TASK,
    WORKFLOW,
)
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
# The open streams of one process, at most, and of one user in one process.
MAX_OPEN_STREAMS = 256
MAX_USER_STREAMS = 16
# The changes that wait for one stream, at most; past it, the stream sends ``reset``.
QUEUE_SIZE = 256
# The documents one change names, at most (an outbox payload is at most 64 KB).
MAX_DOCUMENTS = 2000
# The threads that run the checks of IAM for all streams of a process.
CHECK_THREADS = 8
# How often the hub looks at the thread of its subscription, and how long it waits
# before it subscribes again (doubled after each failed try, up to the longest).
WATCH_SECONDS = 1.0
RESUBSCRIBE_SECONDS = 1.0
MAX_RESUBSCRIBE_SECONDS = 30.0
# A try to subscribe succeeds when its thread still runs after this many seconds (a
# NATS adapter's thread connects after ``subscribe`` returns, and gives up in ~2 s).
CONFIRM_SECONDS = 5.0

RESET_EVENT = "reset"
# Headers that stop proxy buffering and caching: the messages must arrive one by one.
SSE_HEADERS = {
    "Cache-Control": "no-cache, no-transform",
    "X-Accel-Buffering": "no",
}
# The documents of a project's partition that the board reads; each names its task in
# its id: the task id, or ``<task>:...``. Each run is named so (``<task>:<id>``, or
# ``<task>:<version>:<op>:run`` when a stage change wrote it), but those that an older
# server started: their id names no task.
TASK_COLLECTIONS = frozenset(
    {
        "task_cards",
        "task_bodies",
        "task_events",
        "task_links",
        "task_landings",
        "pull_requests",
        "run_briefs",
        "runs",
    }
)
# A project's schedules (``/schedules`` routes): id ``<project>:<schedule>``.
SCHEDULES = "schedules"
# The documents of a workspace's partition that the board reads.
WORKFLOWS = "workflows"  # id ``<workspace>:<number>``
WORKSPACE_WORKFLOWS = "workspace_workflows"  # id ``<workspace>``: its default workflow

# A person's coordinators: each document is one person's (the event names them), of the
# coordinator of its partition. The coordinators panel reads them.
COORDINATOR_COLLECTIONS = frozenset(
    {
        "coordinator_configs",
        "coordinator_sessions",
        "coordinator_log",
        "coordinator_log_reads",
        "coordinator_threads",
        "coordinator_proposals",
    }
)
COORDINATOR_REQUESTS = "coordinator_requests"
# A person's Master (id ``person:<org>:<person>``), or a coordinator's (keyed as it is).
MASTER_SESSIONS = "master_sessions"
MASTER_REQUESTS = "master_requests"  # a Master's write requests (organisation partition)
PERSONAL_COLLECTIONS = COORDINATOR_COLLECTIONS | {
    COORDINATOR_REQUESTS,
    MASTER_SESSIONS,
    MASTER_REQUESTS,
}
# The step of an organisation in an IAM container (``nexus:organization/<id>``).
ORGANISATION_STEP = ("nexus", "organization")

_COLLECTION = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_NUMBER = re.compile(r"[1-9][0-9]{0,18}")
_MAX_ID_LENGTH = 200
_MAX_VERSION = 2**63 - 1


# -- a change ----------------------------------------------------------------------


@dataclass(frozen=True)
class ChangedDocument:
    """``person``: whose document it is (a coordinator's, a Master's), never sent."""

    collection: str
    id: str
    version: int | None = None
    deleted: bool = False
    person: str | None = None

    def data(self) -> dict[str, Any]:
        found: dict[str, Any] = {"collection": self.collection, "id": self.id}
        if self.deleted:
            found["deleted"] = True
        elif self.version is not None:
            found["version"] = self.version
        return found


@dataclass(frozen=True)
class BoardChange:
    """One ``work.changed`` event, with only the fields a stream sends. A change of an
    organisation's partition has ``organisation``, and as ``workspace`` the one of the
    stream it goes to (``for_workspace``)."""

    workspace: str
    project: int | None
    documents: tuple[ChangedDocument, ...] = ()
    all: bool = False
    organisation: str | None = None

    def data(self) -> dict[str, Any]:
        found: dict[str, Any] = {
            "workspace": self.workspace,
            "project": self.project,
            "documents": [d.data() for d in self.documents],
        }
        if self.all:
            found["all"] = True
        if self.organisation is not None:
            found["organisation"] = self.organisation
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
    if not isinstance(value, dict) or not set(value) <= {
        "collection",
        "id",
        "version",
        "deleted",
        "person",
    }:
        return None
    collection, id_ = value.get("collection"), _portable(value.get("id"))
    if not isinstance(collection, str) or not _COLLECTION.match(collection) or id_ is None:
        return None
    deleted = value.get("deleted", False)
    version = value.get("version")
    person = value.get("person")
    if person is not None and not valid_person(person):
        return None
    if deleted is not False and deleted is not True:
        return None
    if version is not None and (
        isinstance(version, bool)
        or not isinstance(version, int)
        or not 1 <= version <= _MAX_VERSION
        or deleted
    ):
        return None
    return ChangedDocument(collection, id_, version, deleted, person)


def read_change(payload: bytes) -> BoardChange | None:
    """A bus message as a board change, or None when it is not a ``work.changed``
    event of the expected form. The partition decides the project, the workspace of a
    workspace's documents and the organisation of an organisation's: the payload must
    say the same. An organisation's change names no workspace (``workspace`` is ``""``
    until a stream takes it), and only documents of a person."""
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
    if not set(body) <= {"workspace", "project", "documents", "all", "organisation"}:
        return None
    kind, _, key = event.partition.partition(":")
    if kind == "organisation":
        return _organisation_change(body, key)
    if "organisation" in body:
        return None
    workspace = _portable(body.get("workspace"))
    project = body.get("project")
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
    documents = _documents(body.get("documents"), every)
    if documents is None:
        return None
    return BoardChange(workspace, project, documents, every is True)


def _documents(listed: Any, every: Any) -> tuple[ChangedDocument, ...] | None:
    if every is not False and every is not True:
        return None
    if not isinstance(listed, list) or len(listed) > MAX_DOCUMENTS or (every and listed):
        return None
    read = [_document(d) for d in listed]
    documents = tuple(d for d in read if d is not None)
    if len(documents) != len(read) or not (documents or every):
        return None
    return documents


def _organisation_change(body: dict[str, Any], key: str) -> BoardChange | None:
    """An organisation's change: its documents are each one person's."""
    organisation = _portable(body.get("organisation"))
    if (
        organisation is None
        or organisation != key
        or body.get("workspace") is not None
        or body.get("project") is not None
    ):
        return None
    every = body.get("all", False)
    documents = _documents(body.get("documents"), every)
    if documents is None or any(d.person is None for d in documents):
        return None
    return BoardChange("", None, documents, every is True, organisation)


# -- the hub -----------------------------------------------------------------------


class _Marker:
    def __init__(self, name: str) -> None:
        self.name = name

    def __repr__(self) -> str:
        return self.name


CLOSED = _Marker("CLOSED")
RESET = _Marker("RESET")


class StreamsFull(Exception):
    """No stream opens: the process has ``max_streams`` open, or the user
    ``max_user_streams`` (``user``)."""

    def __init__(self, user: bool) -> None:
        super().__init__("Too many open event streams" + (" of this user" if user else ""))
        self.user = user


class ChangeListener:
    """The changes of one workspace (and of its organisation's partition) for one
    stream, on the stream's event loop."""

    def __init__(
        self,
        hub: ChangeHub,
        workspace: str,
        user: str,
        size: int,
        organisation: str | None = None,
    ) -> None:
        self.hub, self.workspace, self.user, self._size = hub, workspace, user, size
        self.organisation = organisation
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
            # The stream ends at once: what waits is not sent (nor checked).
            self.closed = True
            while not self._queue.empty():
                self._queue.get_nowait()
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
    """The bus subscription of one API process, and its open streams.

    ``start`` subscribes and starts a watcher thread. Each start is a new
    generation: the callback of an older subscription ends it at its next message.
    The watcher looks at the subscription's thread every ``watch_seconds``. When
    the thread has ended (a lost bus), it logs one warning and subscribes again,
    after ``resubscribe_seconds``, doubled after each failed try up to
    ``max_resubscribe_seconds``. A try succeeds when its thread still runs
    ``confirm_seconds`` later (a bus adapter's thread connects after ``subscribe``
    returns, and ends when it cannot). The open streams stay open meanwhile; when a
    try succeeds, each gets ``reset``: the changes in between are lost. ``stop``
    ends the streams and the watcher; a later ``start`` starts the hub again."""

    def __init__(
        self,
        *,
        max_streams: int = MAX_OPEN_STREAMS,
        max_user_streams: int = MAX_USER_STREAMS,
        queue_size: int = QUEUE_SIZE,
        keep_alive_seconds: float = KEEP_ALIVE_SECONDS,
        check_seconds: float = CHECK_SECONDS,
        max_stream_seconds: float = MAX_STREAM_SECONDS,
        watch_seconds: float = WATCH_SECONDS,
        resubscribe_seconds: float = RESUBSCRIBE_SECONDS,
        max_resubscribe_seconds: float = MAX_RESUBSCRIBE_SECONDS,
        confirm_seconds: float = CONFIRM_SECONDS,
    ) -> None:
        self.max_streams = max_streams
        self.max_user_streams = max_user_streams
        self.queue_size = queue_size
        self.keep_alive_seconds = keep_alive_seconds
        self.check_seconds = check_seconds
        self.max_stream_seconds = max_stream_seconds
        self.watch_seconds = watch_seconds
        self.resubscribe_seconds = resubscribe_seconds
        self.max_resubscribe_seconds = max_resubscribe_seconds
        self.confirm_seconds = confirm_seconds
        self._lock = threading.Lock()
        self._listeners: dict[str, set[ChangeListener]] = {}
        self._organisations: dict[str, set[ChangeListener]] = {}
        self._users: dict[str, int] = {}
        self._count = 0
        self._bus: Any = None
        self._generation = 0
        self._thread: Any = None
        self._stopped = False
        self._wake = threading.Event()

    @property
    def live(self) -> bool:
        """Started on a bus, and not stopped: streams open. While the subscription
        is lost, they stay open, and get ``reset`` when the hub subscribes again."""
        return self._bus is not None and not self._stopped

    @property
    def subscribed(self) -> bool:
        """Live, with a subscription whose thread runs."""
        return self.live and self._running()

    def _running(self) -> bool:
        thread = self._thread
        if thread is None:
            return False
        return not isinstance(thread, threading.Thread) or thread.is_alive()

    @property
    def open_streams(self) -> int:
        return self._count

    def start(self, bus: Any) -> bool:
        """Subscribe to the work service's change events, and watch the subscription.
        Once: a hub that runs keeps its subscription; a stopped hub starts again."""
        with self._lock:
            if self._bus is not None and not self._stopped:
                return self.subscribed
            if self._stopped:
                logger.info("[work] board changes: the hub starts again after a stop")
            self._bus = bus
            self._stopped = False
            self._thread = None
            self._generation += 1
            generation = self._generation
            self._wake = wake = threading.Event()
        tried = self._subscribe(generation)
        if tried:
            logger.info("[work] board changes: subscribed to the bus")
        threading.Thread(
            target=self._watch,
            args=(generation, wake, tried),
            name="work-board-changes-watch",
            daemon=True,
        ).start()
        return self.subscribed

    def _current(self, generation: int) -> bool:
        """Under the lock: ``generation`` is the hub's, and it is not stopped."""
        return generation == self._generation and not self._stopped

    def _subscribe(self, generation: int) -> bool:
        """One try; False when the bus refused it or the generation is over."""
        try:
            thread = self._bus.subscribe(TOPIC, "#", functools.partial(self._heard, generation))
        except Exception:  # noqa: BLE001 - the watcher tries again
            logger.debug("[work] board changes: the bus refused the subscription", exc_info=True)
            return False
        with self._lock:
            if not self._current(generation):
                return False  # its callback ends it at its next message
            self._thread = thread
        return True

    def _watch(self, generation: int, wake: threading.Event, tried: bool) -> None:
        """The watcher of one generation, until ``stop`` or the next ``start``."""
        delay = self.resubscribe_seconds
        lost = False  # a loss was logged, and no try has succeeded since
        tried_at: float | None = time.monotonic() if tried else None  # a try to confirm
        while not wake.wait(self.watch_seconds):
            with self._lock:
                if not self._current(generation):
                    return
                running = self._running()
            if running:
                if tried_at is not None and time.monotonic() - tried_at >= self.confirm_seconds:
                    tried_at, delay = None, self.resubscribe_seconds
                    if lost:
                        lost = False
                        self._resubscribed(generation)
                continue
            if tried_at is not None:  # the try did not hold
                tried_at = None
                if lost:
                    delay = min(delay * 2, self.max_resubscribe_seconds)
            if not lost:
                lost = True
                logger.warning(
                    "[work] board changes: the bus subscription ended; the hub subscribes "
                    "again, and the open streams get a reset when it does"
                )
            if wake.wait(delay):
                return
            if self._subscribe(generation):
                tried_at = time.monotonic()
            else:
                delay = min(delay * 2, self.max_resubscribe_seconds)

    def _resubscribed(self, generation: int) -> None:
        with self._lock:
            if not self._current(generation):
                return
            listeners = [listener for group in self._listeners.values() for listener in group]
        logger.info(
            "[work] board changes: subscribed to the bus again; %d open streams get a reset",
            len(listeners),
        )
        for listener in listeners:
            listener.offer(RESET)

    def stop(self) -> None:
        """End every stream and the watcher. The subscription ends at its next message."""
        with self._lock:
            self._stopped = True
            self._wake.set()
            listeners = [listener for group in self._listeners.values() for listener in group]
        for listener in listeners:
            listener.offer(CLOSED)

    def open(
        self, workspace: str, user: str = "", organisation: str | None = None
    ) -> ChangeListener | None:
        """A listener of ``workspace`` on the running loop, and of the partition of its
        ``organisation`` when given; None when the hub is not live. ``StreamsFull`` when
        the process, or ``user``, has its streams open."""
        with self._lock:
            if not self.live:
                return None
            if self._count >= self.max_streams:
                raise StreamsFull(user=False)
            if self._users.get(user, 0) >= self.max_user_streams:
                raise StreamsFull(user=True)
            listener = ChangeListener(self, workspace, user, self.queue_size, organisation)
            self._listeners.setdefault(workspace, set()).add(listener)
            if organisation is not None:
                self._organisations.setdefault(organisation, set()).add(listener)
            self._users[user] = self._users.get(user, 0) + 1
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
            if listener.organisation is not None:
                members = self._organisations.get(listener.organisation, set())
                members.discard(listener)
                if not members:
                    self._organisations.pop(listener.organisation, None)
            left = self._users.get(listener.user, 1) - 1
            if left > 0:
                self._users[listener.user] = left
            else:
                self._users.pop(listener.user, None)
            self._count -= 1

    def deliver(self, change: BoardChange) -> int:
        """Give ``change`` to the streams of its workspace, or of its organisation;
        how many."""
        with self._lock:
            if change.organisation is not None:
                listeners = list(self._organisations.get(change.organisation, ()))
            else:
                listeners = list(self._listeners.get(change.workspace, ()))
        for listener in listeners:
            listener.offer(change)
        return len(listeners)

    def _heard(self, generation: int, payload: bytes) -> None:
        """The bus's callback, in its thread."""
        if self._stopped or generation != self._generation:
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


def stop_on_exit(hub: ChangeHub | None = None) -> bool:
    """Stop ``hub`` (``HUB``) when the server is told to exit (SIGINT, SIGTERM).

    uvicorn waits for the open responses to end before it runs the shutdown of the
    app, and a stream does not end by itself: so the streams must end at the signal.
    Call it in the app's startup, in the main thread: uvicorn binds its handler
    (``Server.handle_exit``) before, and this one calls it after it has stopped the
    hub (on the event loop). Only uvicorn's handler is wrapped. False when there is
    none to wrap: not the main thread, or not served by uvicorn (another server's
    exit then waits for the streams, at most ``MAX_STREAM_SECONDS``)."""
    hub = hub or HUB
    if threading.current_thread() is not threading.main_thread():
        return False
    try:
        loop: asyncio.AbstractEventLoop | None = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    wrapped = False
    for number in (signal.SIGINT, signal.SIGTERM):
        previous = signal.getsignal(number)
        if not _uvicorn_exit(previous):
            continue

        def handler(signum: int, frame: Any, previous: Callable[..., Any] = previous) -> None:
            _stop_soon(hub, loop)
            previous(signum, frame)

        handler.stops_hub = hub  # type: ignore[attr-defined]
        signal.signal(number, handler)
        wrapped = True
    return wrapped


def _uvicorn_exit(handler: Any) -> bool:
    """``handler`` is a uvicorn server's ``handle_exit``."""
    try:
        from uvicorn.server import Server  # noqa: PLC0415
    except ImportError:  # pragma: no cover - Nexus is served by uvicorn
        return False
    return isinstance(getattr(handler, "__self__", None), Server) and (
        getattr(handler, "__name__", None) == "handle_exit"
    )


def _stop_soon(hub: ChangeHub, loop: asyncio.AbstractEventLoop | None) -> None:
    """In a signal handler: the hub's lock may be held by the code it interrupts."""
    if loop is not None and not loop.is_closed():
        try:
            loop.call_soon_threadsafe(hub.stop)
            return
        except RuntimeError:  # the loop closed meanwhile
            pass
    threading.Thread(target=hub.stop, name="work-board-changes-stop", daemon=True).start()


# -- what a stream may send --------------------------------------------------------


def _iam() -> Any:
    from naas_abi.apps.nexus.apps.api.app.services.iam import runtime  # noqa: PLC0415

    return runtime.iam()


# The checks of every stream of the process run on these threads, not on the pool of
# the routes: a burst of changes waits here, and the routes keep their threads.
_CHECKS = ThreadPoolExecutor(max_workers=CHECK_THREADS, thread_name_prefix="work-board-check")


class CheckFailed(Exception):
    """IAM could not decide what a stream may hear. ``first``: the first failure
    since a check succeeded; the stream sends ``reset`` then, and drops the next
    failing changes with no message (each ``reset`` makes the browser read the
    whole board, through the same IAM). When a check succeeds again, the stream
    sends ``reset`` in place of that change: it covers the changes dropped."""

    def __init__(self, message: str, *, first: bool = True) -> None:
        super().__init__(message)
        self.first = first


@dataclass(frozen=True)
class Check:
    """One decision of IAM, on one name: ``ListTasks`` on a task's own name
    (``<project>/work:task/<task>``), ``ListProjects`` on a project's container,
    ``ListWorkflows`` on a workflow's name (``<workspace>/work:workflow/<workflow>``),
    or with no ``workflow`` on ``<workspace>/work:workflow/-``: may the caller list
    some workflow of the workspace. ``ListSchedules`` on a schedule's name
    (``<project>/work:schedule/<schedule>``).

    ``GetCoordinator`` on ``person``'s coordinator of ``place`` (``project``: of
    ``project``; ``workspace``: the stream's; ``organisation``: the stream's
    organisation's), or on their Master (``place`` ``master``). ``ApproveRequest`` on
    ``project``'s container, or with no ``project`` on the projects of ``place``
    (``workspace`` or ``organisation``): may the caller approve a request there."""

    action: str
    project: int | None = None
    task: int | None = None
    workflow: int | None = None
    schedule: int | None = None
    person: str | None = None
    place: str | None = None


def _number(value: str) -> int | None:
    return int(value) if _NUMBER.fullmatch(value) else None


def organisation_of(workspace: str, container: str) -> tuple[str, str]:
    """A workspace's organisation and its IAM container, as the work service names
    them: the organisation its container sits in; the workspace itself for one in no
    organisation."""
    for found in ancestors(container):
        steps = parse_container(found)
        if steps and (steps[-1].service, steps[-1].type) == ORGANISATION_STEP:
            return steps[-1].value, found
    return workspace, container_name(*ORGANISATION_STEP, workspace)


def master_place(document_id: str) -> str | None:
    """Whose Master a ``master_sessions`` document is: ``master`` for a person's own
    (``person:<org>:<person>``), else the kind of the coordinator it is of."""
    kind = document_id.partition(":")[0]
    if kind == "person":
        return "master"
    return kind if kind in ("project", "workspace", "organisation") else None


def task_of(document: ChangedDocument) -> int | None:
    """The task a document of a project's partition names, or None for a document
    the board does not read, or whose id names no task."""
    if document.collection not in TASK_COLLECTIONS:
        return None
    head, colon, _ = document.id.partition(":")
    if document.collection == "runs" and not colon:
        return None
    return _number(head)


def schedule_of(document: ChangedDocument, project: int) -> int | None:
    """The schedule a document of ``project``'s partition names (``schedules``, id
    ``<project>:<schedule>``), or None."""
    if document.collection != SCHEDULES:
        return None
    head, colon, tail = document.id.partition(":")
    if not colon or _number(head) != project:
        return None
    return _number(tail)


class StreamRights:
    """The caller's decisions for one stream, each kept ``check_seconds``.

    ``feature`` checks the feature again (the route's own check). The checks of
    IAM run as the caller (``context``), on the pool of the checks. A project's
    name is the container IAM registered for it, else the one it gets in the
    workspace (a project just created is registered after its first write); a
    container outside the stream's workspace gives nothing. The names are the
    service's: ``<project>/work:task/<id>`` for a task, ``<workspace>/work:workflow/<id>``
    for a workflow, ``-`` for any."""

    def __init__(
        self,
        context: CallContext,
        workspace_container: str,
        feature: Callable[[], Awaitable[bool]],
        *,
        workspace: str | None = None,
        person: str | None = None,
        check_seconds: float = CHECK_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._context = context
        self._workspace = workspace_container
        # The workspace's id and its organisation's (``organisation_of``): the names of
        # the coordinators and Masters. Without the id, the last step of the container.
        steps = parse_container(workspace_container)
        self._workspace_id = workspace or (steps[-1].value if steps else "")
        self.organisation, self._organisation = organisation_of(
            self._workspace_id, workspace_container
        )
        # The caller as the work service names a coordinator's person: the route's
        # ``call_subject()`` (an IAM principal id), else the context's subject.
        self.me = person or call_subject(context)
        self._feature = feature
        self._check_seconds = check_seconds
        self._clock = clock
        self._kept: dict[Check, tuple[bool, float]] = {}
        # The last check failed, and none has succeeded since.
        self.failing = False

    async def still_open(self) -> bool:
        try:
            return await self._feature()
        except Exception:  # noqa: BLE001 - not known: the stream ends, the client connects again
            logger.warning("[work] the feature check of a board stream failed", exc_info=True)
            return False

    def _project(self, iam: Any, project_id: int) -> str | None:
        found = iam.container(SERVICE, PROJECT, str(project_id))
        if found is None:
            return container_name(SERVICE, PROJECT, str(project_id), parent=self._workspace)
        return found if found.startswith(self._workspace + "/") else None

    def _name(self, check: Check, projects: dict[int, str | None]) -> str | None:
        if check.action in ("GetCoordinator", "ApproveRequest"):
            return self._personal_name(check, projects)
        if check.project is None:
            item = NEW_ID if check.workflow is None else str(check.workflow)
            return resource_name(SERVICE, WORKFLOW, item, container=self._workspace)
        project = projects[check.project]
        if project is None or check.action == "ListProjects":
            return project
        if check.schedule is not None:
            return resource_name(SERVICE, SCHEDULE, str(check.schedule), container=project)
        item = NEW_ID if check.task is None else str(check.task)
        return resource_name(SERVICE, TASK, item, container=project)

    def _personal_name(self, check: Check, projects: dict[int, str | None]) -> str | None:
        """The name of a coordinator, of a Master, or where a request approver holds
        ``ApproveRequest``: as the work service names them."""
        project = projects.get(check.project) if check.project is not None else None
        if check.project is not None and project is None:
            return None
        if check.action == "ApproveRequest":
            if project is not None:
                return project
            container = self._workspace if check.place == "workspace" else self._organisation
            return resource_name(SERVICE, PROJECT, NEW_ID, container=container)
        person = check.person or ""
        if check.place == "master":
            return resource_name(SERVICE, MASTER, person, container=self._organisation)
        # The coordinator's name: ``[person, "<kind>:<id>"]``, in its place's container.
        if check.place == "project" and project is not None:
            place, container = f"project:{check.project}", project
        elif check.place == "workspace":
            place, container = f"workspace:{self._workspace_id}", self._workspace
        elif check.place == "organisation":
            place, container = f"organisation:{self.organisation}", self._organisation
        else:
            return None
        return resource_name(
            SERVICE, COORDINATOR, [person, place], kind="path", container=container
        )

    def _decide(self, checks: Iterable[Check]) -> dict[Check, bool]:
        """One ``iam.filter`` for each action, as the caller."""
        found: dict[Check, bool] = {}
        by_action: dict[str, dict[str, list[Check]]] = {}
        with use_call_context(self._context):
            iam = _iam()
            projects: dict[int, str | None] = {}
            for check in checks:
                if check.project is not None and check.project not in projects:
                    projects[check.project] = self._project(iam, check.project)
                name = self._name(check, projects)
                if name is None:
                    found[check] = False
                else:
                    by_action.setdefault(check.action, {}).setdefault(name, []).append(check)
            for action, named in by_action.items():
                allowed = set(iam.filter(f"{SERVICE}:{action}", list(named)).allowed)
                for name, asked in named.items():
                    for check in asked:
                        found[check] = name in allowed
        return found

    async def decisions(self, checks: Iterable[Check]) -> dict[Check, bool]:
        """The decisions of ``checks``: kept ones, and the others from IAM.
        ``CheckFailed`` when IAM could not decide; nothing is then kept."""
        now = self._clock()
        found: dict[Check, bool] = {}
        missing: list[Check] = []
        for check in set(checks):
            kept = self._kept.get(check)
            if kept is not None and kept[1] > now:
                found[check] = kept[0]
            else:
                missing.append(check)
        if missing:
            # The caller's context vars (its trace) go with the check to the pool.
            context = contextvars.copy_context()
            try:
                decided = await asyncio.get_running_loop().run_in_executor(
                    _CHECKS, context.run, self._decide, missing
                )
            except Exception as error:
                first, self.failing = not self.failing, True
                if first:
                    logger.warning(
                        "[work] a board stream could not check its caller", exc_info=True
                    )
                raise CheckFailed(str(error), first=first) from error
            self.failing = False
            if len(self._kept) > 4 * MAX_DOCUMENTS:
                self._kept.clear()
            for check, allowed in decided.items():
                self._kept[check] = (allowed, now + self._check_seconds)
            found.update(decided)
        return found

    def _plan(self, change: BoardChange) -> list[tuple[ChangedDocument | None, Check | None]]:
        """Each document the board reads, with the check that lets it go; ``None``
        as the document for a change of ``all``, ``None`` as the check for one that
        needs none."""
        if change.organisation is not None:
            # An organisation's documents, each one person's: an ``all`` names none.
            if change.all:
                return [(None, None)]
            return [self._personal(d, None, "organisation") for d in change.documents]
        if change.project is not None:
            if change.all:
                # Every document of the project may have changed: it tells only that
                # the project changed, so it goes to whoever may list the project,
                # whatever tasks they may list.
                return [(None, Check("ListProjects", change.project))]
            project_planned: list[tuple[ChangedDocument | None, Check | None]] = []
            for document in change.documents:
                if document.collection in PERSONAL_COLLECTIONS:
                    project_planned.append(self._personal(document, change.project, "project"))
                    continue
                if (task := task_of(document)) is not None:
                    check = Check("ListTasks", change.project, task=task)
                elif (schedule := schedule_of(document, change.project)) is not None:
                    check = Check("ListSchedules", change.project, schedule=schedule)
                else:
                    continue
                project_planned.append((document, check))
            return project_planned
        if change.all:
            # Which of the workspace's documents changed is not known: its streams
            # read the board again, through the routes.
            return [(None, None)]
        planned: list[tuple[ChangedDocument | None, Check | None]] = []
        prefix = change.workspace + ":"
        for document in change.documents:
            if document.collection in PERSONAL_COLLECTIONS:
                planned.append(self._personal(document, None, "workspace"))
            elif document.collection == PROJECTS:
                project = _number(document.id)
                if project is not None:
                    planned.append((document, Check("ListProjects", project)))
            elif document.collection == WORKFLOWS and document.id.startswith(prefix):
                workflow = _number(document.id[len(prefix) :])
                if workflow is not None:
                    planned.append((document, Check("ListWorkflows", workflow=workflow)))
            elif document.collection == WORKSPACE_WORKFLOWS and document.id == change.workspace:
                planned.append((document, Check("ListWorkflows")))
        return planned

    def _personal(
        self, document: ChangedDocument, project: int | None, place: str
    ) -> tuple[ChangedDocument | None, Check | None]:
        """A coordinator's or a Master's document, with the check that lets it go: to its
        person, who may read its coordinator (or their Master); a request of another
        person, to whoever may approve a request where it is. Else nothing (no document
        and no check). ``place``: the kind of the change's partition."""
        never: tuple[ChangedDocument | None, Check | None] = (None, None)
        if document.person is None:
            return never
        if document.collection == MASTER_SESSIONS:
            # A person's Master lives in their organisation's partition, a coordinator's
            # in its coordinator's.
            of = master_place(document.id)
            if of != place and not (of == "master" and place == "organisation"):
                return never
            place = of
        elif document.collection == MASTER_REQUESTS:
            place = "master"
        if document.person == self.me:
            return document, Check("GetCoordinator", project, person=document.person, place=place)
        if document.collection in (COORDINATOR_REQUESTS, MASTER_REQUESTS):
            approver = "workspace" if place == "workspace" else "organisation"
            return document, Check("ApproveRequest", project, place=approver)
        return never

    async def visible(self, change: BoardChange) -> BoardChange | None:
        """What of ``change`` the caller may hear, or None. ``CheckFailed`` when IAM
        could not decide."""
        planned = self._plan(change)
        decided = await self.decisions(check for _, check in planned if check is not None)
        sent = [d for d, check in planned if check is None or decided[check]]
        if change.organisation is not None:
            # Sent as a change of the stream's own workspace.
            change = replace(change, workspace=self._workspace_id)
        if change.all:
            return change if sent else None
        documents = tuple(d for d in sent if d is not None)
        if not documents:
            return None
        return change if documents == change.documents else replace(change, documents=documents)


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
            dropped = False  # changes were dropped on a failed check, with no reset since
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
                message: str | None = None
                if item is RESET:
                    message = reset_message(listener.workspace)
                elif isinstance(item, BoardChange):
                    try:
                        visible = await rights.visible(item)
                    except CheckFailed as failed:
                        # Not known whether the caller may hear it: the client reads
                        # again, once while IAM fails; the changes after are dropped.
                        dropped = True
                        message = reset_message(listener.workspace) if failed.first else None
                    else:
                        if dropped and not rights.failing:
                            # IAM answers again: a reset covers the changes dropped
                            # meanwhile, and this one.
                            dropped = False
                            message = reset_message(listener.workspace)
                        else:
                            message = sse_message(visible) if visible is not None else None
                elif time.monotonic() - quiet_since >= hub.keep_alive_seconds:
                    message = ": keep-alive\n\n"
                if message is not None:
                    yield message
                    quiet_since = time.monotonic()
        finally:
            self.release()


__all__ = [
    "HUB",
    "SSE_HEADERS",
    "COORDINATOR_COLLECTIONS",
    "COORDINATOR_REQUESTS",
    "MASTER_REQUESTS",
    "MASTER_SESSIONS",
    "PERSONAL_COLLECTIONS",
    "SCHEDULES",
    "TASK_COLLECTIONS",
    "TOPIC",
    "BoardChange",
    "ChangedDocument",
    "ChangeHub",
    "ChangeListener",
    "ChangeStream",
    "Check",
    "CheckFailed",
    "StreamRights",
    "StreamsFull",
    "master_place",
    "organisation_of",
    "read_change",
    "reset_message",
    "sse_message",
    "start_on_engine",
    "stop_on_exit",
    "schedule_of",
    "task_of",
]
