"""The work host: the process that serves the work service.

It runs the domains on an event loop of its own, in a thread of its own: the work service's operations are sync,
and each one runs a coroutine there (`run`), with the caller's `CallContext`. Only while it holds the work lease
(`lease.py`) does it serve; in another process, or before its adoption ends, each operation raises
`WorkUnavailable` (retriable). So the in-process locks of the domains, `CatalogWorkflowSource`'s cache and
`still()` hold: one process writes the boards.

The lease is renewed by a task of its own (`_hold`), which never waits for an adoption or a sweep: those run in a
task of their own (`_job`), and check the lease between two workspaces. Once the host takes the lease, it composes
each workspace that has projects and adopts what a stopped process left (`WorkspaceWork.adopt`: the seed,
`RunService.adopt`, the links); only then does it serve. A workspace it meets later is composed and adopted at its
first call. While it serves, it runs the sweep rules (`WorkspaceWork.sweep`) every `sweep_seconds`.

The host follows the agent sessions of its runs (`RunEvents`): the `agent_session` service reports a change of a
session's state (`session_reported`, from its bus topic), and the host reads that state and gives it to the stage
engine (`RunService.session_changed`). The sessions it follows are those its workspaces' stage engines started, and
the live ones of their runs at adoption and at each sweep, when it reads each one's state again
(`WorkspaceWork.follow_up`): a report that comes twice gives the same result, and one the bus lost is late, not lost.

A host that loses the lease (a refused renewal, or a lease that runs out before its renewal) is fenced at once: it
stops serving, cancels every task on its loop (the calls in flight, the adoption or the sweep, and the domains'
background work) and forgets its compositions. It adopts again when it takes the lease back. `stop` refuses new
calls, waits for the calls in flight and the domains' background work (at most `timeout` seconds), cancels what
still runs, and only then releases the lease: another process takes it at its next renewal, and serves once its own
adoption ends. The lease is renewed while it waits.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import Awaitable, Callable, Coroutine
from concurrent.futures import CancelledError, Future
from concurrent.futures import TimeoutError as FutureTimeout
from datetime import UTC, datetime
from typing import Any, TypeVar

from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.object_storage.ObjectStorageService import (
    ObjectStorageService,
)
from naas_abi_core.services.work.board.adapters.secondary.document_task_repository import (
    DocumentTaskRepository,
)
from naas_abi_core.services.work.board.domain.models import Task
from naas_abi_core.services.work.host.composition import (
    RecipeBinding,
    WorkspaceWork,
    compose,
)
from naas_abi_core.services.work.host.lease import LEASE_SECONDS, WorkLease
from naas_abi_core.services.work.projects.adapters.secondary.document_project_repository import (
    PROJECTS,
)
from naas_abi_core.services.work.runs.adapters.secondary.refusing_runs import (
    RefusingRuns,
)
from naas_abi_core.services.work.runs.domain.models import (
    SessionStart,
    SessionStarted,
    SessionState,
    SessionUnavailable,
)
from naas_abi_core.services.work.runs.ports import Runs
from naas_abi_core.services.work.store.documents import WorkStore
from naas_abi_core.services.work.WorkPorts import WorkUnavailable, WorkUnknown

log = logging.getLogger(__name__)

T = TypeVar("T")

SWEEP_SECONDS = 300.0
CALL_SECONDS = 120.0  # an operation that takes longer is given up on
CANCEL_SECONDS = (
    5.0  # at stop, how long cancelled work has to end before the lease goes
)
UNAVAILABLE = "The work service is not served by this process now: try again shortly."
NOT_KNOWN_LATE = "The work service did not answer in time: the call may be done. Read what it changes before you try again."
NOT_KNOWN_FENCED = (
    "The work service stopped serving during the call: the call may be done. Read what it changes before you try "
    "again."
)


class WorkHost:
    def __init__(
        self,
        store: WorkStore,
        objects: ObjectStorageService,
        *,
        sessions: Runs | None = None,
        organisation_of: Callable[[str], str] = lambda workspace: workspace,
        owner: str | None = None,
        lease_seconds: float = LEASE_SECONDS,
        sweep_seconds: float = SWEEP_SECONDS,
        call_seconds: float = CALL_SECONDS,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        recipes: RecipeBinding | None = None,
    ) -> None:
        """`sessions`: the agent sessions of runs (`RefusingRuns` by default). `organisation_of`: a workspace's
        organisation, read in a worker thread (IAM's container of the workspace). `owner`: this process's id in the
        lease. `recipes`: how workflows' recipes are checked (`RecipeBinding`: on agent profiles when given them)."""
        self.recipes = recipes or RecipeBinding()
        self._store = store
        self._objects = objects
        self._sessions = sessions or RefusingRuns()
        self._organisation_of = organisation_of
        self._clock = clock
        self._lease = WorkLease(store, owner, lease_seconds)
        self._tick = lease_seconds / 6
        self._sweep_seconds = sweep_seconds
        self._call_seconds = call_seconds
        self._tasks = DocumentTaskRepository(store, clock)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._main: Future[None] | None = None
        self._starting = threading.Lock()
        self._reset()

    def _reset(self) -> None:
        """The state of one life of the loop; on the loop's thread only, once it runs."""
        self._workspaces: dict[str, WorkspaceWork] = {}
        self._composing: asyncio.Lock | None = None
        self._ready = False
        self._closing = False
        self._next_sweep = 0.0
        self._keeper: asyncio.Task[None] | None = None  # renews the lease
        self._closer: asyncio.Task[None] | None = None  # `_close`
        self._job: asyncio.Task[None] | None = None  # an adoption or a sweep
        self._calls: set[asyncio.Task[object]] = set()  # the operations in flight
        self._expiry: asyncio.TimerHandle | None = None
        # The agent sessions of runs it follows: (workspace, task) by session id.
        self._following: dict[str, tuple[str, int]] = {}

    # Life

    @property
    def owner(self) -> str:
        return self._lease.owner

    @property
    def runs_sessions(self) -> bool:
        """Whether its runs start agent sessions (not `RefusingRuns`)."""
        return not isinstance(self._sessions, RefusingRuns)

    def session_events(self, session_id: str, after_seq: int = 0) -> Any:
        """The `SessionEventStream` of a run's agent session after `after_seq`, every event of it, read as the work
        service's account (`AgentSessionRuns.events`). `SessionUnavailable` when its runs start no agent session
        here. The caller checks the run, and keeps only the events of its stay (`run_events.RunEventStream`)."""
        events = getattr(self._sessions, "events", None)
        if not callable(events):
            raise SessionUnavailable("The agent sessions of runs are not read here.")
        return events(session_id, after_seq)

    @property
    def serving(self) -> bool:
        """Whether this process serves work calls now: it holds the lease and its adoption ended."""
        return self._ready and self._lease.held

    def start(self) -> None:
        """Starts the loop's thread, which takes the lease once it is free and serves from then on. A host that
        stopped starts again."""
        with self._starting:
            if self._thread is not None:
                return
            self._reset()
            loop = asyncio.new_event_loop()
            thread = threading.Thread(
                target=loop.run_forever, name="work-host", daemon=True
            )
            thread.start()
            self._loop, self._thread = loop, thread
            # The lease, the adoptions and the sweeps run for no user.
            with as_service_account("engine"):
                self._main = asyncio.run_coroutine_threadsafe(self._hold(), loop)

    def stop(self, timeout: float = 30.0) -> None:
        """Refuses new calls, waits for the calls in flight and the domains' background work (at most `timeout`
        seconds), cancels what still runs, then releases the lease."""
        with self._starting:
            loop, thread = self._loop, self._thread
            self._loop = self._thread = self._main = None
        if loop is None or thread is None:
            return
        with as_service_account("engine"):
            closing = asyncio.run_coroutine_threadsafe(self._close(timeout), loop)
        try:
            closing.result(timeout + CANCEL_SECONDS + 5)
        except Exception as exc:  # noqa: BLE001 - it expires anyway
            log.warning("work host: the lease was not released: %r", exc)
        loop.call_soon_threadsafe(loop.stop)
        thread.join(timeout)
        if not thread.is_alive():
            loop.close()

    # Calls

    def run(self, operation: Callable[[], Awaitable[T]]) -> T:
        """Runs `operation` on the host's loop with the caller's `CallContext`, and gives its result. Raises
        `WorkUnavailable` (retriable) when this process does not serve now and the operation did not begin, and
        `WorkUnknown` (not retriable as is) when it began but did not end: no answer in time, or a fence cancelled it.
        It may have written part of its work then."""
        loop = self._loop
        if loop is None or not self.serving:
            raise WorkUnavailable(UNAVAILABLE)
        began = threading.Event()

        async def served() -> T:
            if not self.serving:
                raise WorkUnavailable(UNAVAILABLE)
            call = asyncio.current_task()
            if call is not None:
                self._calls.add(call)
            began.set()
            try:
                return await operation()
            finally:
                self._calls.discard(call)  # type: ignore[arg-type]

        future = asyncio.run_coroutine_threadsafe(served(), loop)
        try:
            return future.result(self._call_seconds)
        except FutureTimeout as late:
            future.cancel()
            raise WorkUnknown(NOT_KNOWN_LATE) from late
        except CancelledError as fenced:
            if began.is_set():
                raise WorkUnknown(NOT_KNOWN_FENCED) from fenced
            raise WorkUnavailable(UNAVAILABLE) from fenced

    async def workspace(self, workspace: str) -> WorkspaceWork:
        """The workspace's domains, composed and adopted at its first use. On the loop."""
        if (found := self._workspaces.get(workspace)) is not None:
            return found
        if self._composing is None:
            self._composing = asyncio.Lock()
        async with self._composing:
            if (found := self._workspaces.get(workspace)) is not None:
                return found
            organisation = await asyncio.to_thread(self._organisation_of, workspace)
            with as_service_account("engine"):
                work = compose(
                    self._store,
                    self._objects,
                    workspace,
                    organisation,
                    _Followed(self._sessions, self._following, workspace),
                    _HostLabels(self),
                    self._clock,
                    self.recipes,
                )
                await work.adopt()
                self._workspaces[workspace] = work
                try:
                    await self._follow_up(workspace, work)
                except Exception:
                    log.exception(
                        "work host: the sessions of workspace %s were not read",
                        workspace,
                    )
            return work

    async def task(self, task_id: int) -> Task | None:
        """A task's card, from any project: None when there is none."""
        return await self._tasks.get(task_id)

    async def project_workspace(self, project_id: int) -> str | None:
        """The workspace a project's stored document names; None for no project."""
        stored = await self._store.get(PROJECTS, str(project_id))
        return None if stored is None else str(stored.data["workspace"])

    # The agent sessions of runs (`RunEvents`)

    def session_reported(self, session_id: str) -> None:
        """The `agent_session` service reported a change of a session's state: a turn started or ended, a request
        opened, the session stopped or failed. From any thread, at least once, in any order. Only a session of a run it
        follows, while it serves: the stage engine reads its state now, as the engine, and acts on it."""
        loop = self._loop
        if loop is None or not self.serving or session_id not in self._following:
            return
        with as_service_account("engine"):
            asyncio.run_coroutine_threadsafe(self._reported(session_id), loop)

    async def _reported(self, session_id: str) -> None:
        found = self._following.get(session_id)
        if found is None or not self.serving:
            return
        workspace, task_id = found
        work = self._workspaces.get(workspace)
        if work is None:
            return
        try:
            await work.runs.report(task_id, session_id)
        except Exception:
            log.exception(
                "work host: the report of agent session %s failed", session_id
            )

    async def _follow_up(self, workspace: str, work: WorkspaceWork) -> None:
        """Follows the workspace's live sessions, each one's state read again (`WorkspaceWork.follow_up`). It forgets
        only what it followed before the read, and only after a complete read: a session started or resumed during the
        read stays followed, and so do those of a project that could not be read."""
        before = {
            session_id: place
            for session_id, place in self._following.items()
            if place[0] == workspace
        }
        live, complete = await work.follow_up()
        for session_id, place in before.items() if complete else ():
            if session_id not in live and self._following.get(session_id) is place:
                del self._following[session_id]
        for session_id, task_id in live.items():
            self._following[session_id] = (workspace, task_id)

    async def settled(self) -> None:
        """Waits for the work the domains started in the background (tests, `stop`)."""
        for work in list(self._workspaces.values()):
            await work.settled()

    def run_settled(self) -> None:
        """`settled`, from another thread (tests)."""
        loop = self._loop
        if loop is not None:
            asyncio.run_coroutine_threadsafe(self.settled(), loop).result(
                self._call_seconds
            )

    # The lease

    async def _hold(self) -> None:
        """Renews the lease, and starts the adoption and the sweeps in a task of their own: a slow one never holds
        a renewal back."""
        self._keeper = asyncio.current_task()
        while True:
            try:
                await self._tick_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("work host: a tick failed")
            await asyncio.sleep(self._tick)

    async def _tick_once(self) -> None:
        if not await self._lease.hold():
            self._fence("the work lease was lost")
            return
        self._watch_expiry()
        if self._closing or self._job is not None:
            return
        term = self._lease.term
        if not self._ready:
            self._start_job(self._adopt(term))
        elif time.monotonic() >= self._next_sweep:
            self._next_sweep = time.monotonic() + self._sweep_seconds
            self._start_job(self._sweep(term))

    def _watch_expiry(self) -> None:
        """Fences the host when its lease runs out before a renewal: a renewal that hangs does not hold it back."""
        if self._expiry is not None:
            self._expiry.cancel()
        self._expiry = asyncio.get_running_loop().call_later(
            self._lease.remaining, self._expired
        )

    def _expired(self) -> None:
        self._expiry = None
        if self._lease.held:  # a timer a little early
            self._watch_expiry()
        else:
            self._fence("the work lease ran out before its renewal")

    def _fence(self, reason: str) -> None:
        """Stops serving at once: every task on the loop but the renewals and the stop is cancelled (the calls in
        flight, the adoption or the sweep, the domains' background work), and the compositions are dropped."""
        busy = self._ready or self._job is not None or bool(self._workspaces)
        if busy or self._calls:
            log.warning("work host %s: %s; it stops serving", self.owner, reason)
        self._ready = False
        self._workspaces = {}
        self._following = {}
        self._composing = None
        self._job = None
        if self._expiry is not None:
            self._expiry.cancel()
            self._expiry = None
        keep = {self._keeper, self._closer, asyncio.current_task()}
        for task in asyncio.all_tasks():
            if task not in keep:
                task.cancel()

    def _start_job(self, job: Coroutine[object, object, None]) -> None:
        task = asyncio.get_running_loop().create_task(job)
        self._job = task

        def ended(done: asyncio.Task[None]) -> None:
            if self._job is done:
                self._job = None
            if not done.cancelled() and done.exception() is not None:
                log.error("work host: %r", done.exception())

        task.add_done_callback(ended)

    def _holds(self, term: int) -> bool:
        """Whether the host still holds the lease it took in `term`, and does not stop."""
        return self._lease.held and self._lease.term == term and not self._closing

    async def _adopt(self, term: int) -> None:
        """Composes and adopts each workspace with projects, then serves. It ends early when the lease is lost. A
        workspace whose adoption fails is adopted again at its first call."""
        self._workspaces = {}
        self._following = {}
        for workspace in await self._known_workspaces():
            if not self._holds(term):
                return
            try:
                await self.workspace(workspace)
            except Exception:
                log.exception("work host: workspace %s was not adopted", workspace)
        if self._holds(term):
            self._ready = True
            log.info("work host %s serves the work service", self.owner)

    async def _known_workspaces(self) -> list[str]:
        await self._store.ensure(PROJECTS)
        return sorted(
            {
                str(stored.data["workspace"])
                for stored in await self._store.all(PROJECTS)
            }
        )

    async def _sweep(self, term: int) -> None:
        """The sweep rules of each workspace; it ends early when the lease is lost."""
        now = self._clock()
        for workspace, work in list(self._workspaces.items()):
            if not self._holds(term):
                return
            try:
                await work.sweep(now)
            except Exception:
                log.exception("work host: the sweep of workspace %s failed", workspace)
            try:
                await self._follow_up(workspace, work)
            except Exception:
                log.exception(
                    "work host: the sessions of workspace %s were not read", workspace
                )

    async def _close(self, timeout: float) -> None:
        """`stop`, on the loop. The keeper renews the lease until the end: the work this host waits for never
        overlaps another host's."""
        self._closer = asyncio.current_task()
        self._closing = True
        self._ready = False  # no new call
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        ongoing = [*self._calls, *([self._job] if self._job is not None else [])]
        if ongoing:
            _, late = await asyncio.wait(ongoing, timeout=timeout)
            if late:
                log.warning("work host: %d calls still ran at stop", len(late))
        try:
            await asyncio.wait_for(self.settled(), max(0.0, deadline - loop.time()))
        except Exception as exc:  # noqa: BLE001 - what still runs is cancelled below
            log.warning("work host: work still ran at stop: %r", exc)
        # What still runs is cancelled, the renewals last, before the lease goes.
        others = [t for t in asyncio.all_tasks() if t is not self._closer]
        for task in others:
            task.cancel()
        stuck = (
            (await asyncio.wait(others, timeout=CANCEL_SECONDS))[1] if others else set()
        )
        self._workspaces = {}
        if self._expiry is not None:
            self._expiry.cancel()
        if stuck:
            log.warning(
                "work host: %d tasks did not end at stop: the lease is kept until it expires",
                len(stuck),
            )
            self._lease.forget()
            return
        await self._lease.release()


class _Followed:
    """The agent sessions of one workspace's stage engine: the host follows each session it starts or resumes."""

    def __init__(
        self, sessions: Runs, following: dict[str, tuple[str, int]], workspace: str
    ) -> None:
        self._sessions = sessions
        self._following = following
        self._workspace = workspace

    async def start(self, spec: SessionStart) -> SessionStarted:
        started = await self._sessions.start(spec)
        if spec.task_id is not None:
            self._following[started.session_id] = (self._workspace, spec.task_id)
        return started

    async def resume(
        self, session_id: str, prompt: str, task_id: int | None = None
    ) -> SessionStarted:
        resumed = await self._sessions.resume(session_id, prompt, task_id=task_id)
        if task_id is not None:
            # A sweep forgets a session once its run ended: the resumed run is followed again.
            self._following[resumed.session_id] = (self._workspace, task_id)
        return resumed

    async def prompt(self, session_id: str, text: str) -> None:
        await self._sessions.prompt(session_id, text)

    async def cancel(self, session_id: str) -> None:
        await self._sessions.cancel(session_id)

    async def stop(self, session_id: str) -> None:
        await self._sessions.stop(session_id)

    async def state(self, session_id: str) -> SessionState | None:
        return await self._sessions.state(session_id)


class _HostLabels:
    """`ProjectLabels` over every workspace the host composed: a link reaches tasks of other workspaces."""

    def __init__(self, host: WorkHost) -> None:
        self._host = host

    async def labels(self) -> dict[int, str]:
        labels: dict[int, str] = {}
        for workspace, work in list(self._host._workspaces.items()):
            for project in await work.projects.projects():
                labels[project.id] = f"{workspace} / {project.name}"
        return labels
