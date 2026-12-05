"""The work host: the process that serves the work service.

It runs the domains on an event loop of its own, in a thread of its own: the work service's operations are sync,
and each one runs a coroutine there (`run`), with the caller's `CallContext`. Only while it holds the work lease
(`lease.py`) does it serve; in another process, or before its adoption ends, each operation raises
`WorkUnavailable` (retriable). So the in-process locks of the domains, `CatalogWorkflowSource`'s cache and
`still()` hold: one process writes the boards.

Once it takes the lease, it composes each workspace that has projects and adopts what a stopped process left
(`WorkspaceWork.adopt`: the seed, `RunService.adopt`, the links); only then does it serve. A workspace it meets later
is composed and adopted at its first call. While it serves, it renews the lease and runs the sweep rules
(`WorkspaceWork.sweep`) every `sweep_seconds`. A process that loses its lease stops serving and forgets its
compositions: it adopts again when it takes the lease back. `stop` releases the lease: another process takes it at
its next renewal, and serves once its own adoption ends.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import Awaitable, Callable
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from datetime import UTC, datetime
from typing import TypeVar

from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.object_storage.ObjectStorageService import (
    ObjectStorageService,
)
from naas_abi_core.services.work.board.adapters.secondary.document_task_repository import (
    DocumentTaskRepository,
)
from naas_abi_core.services.work.board.domain.models import Task
from naas_abi_core.services.work.host.composition import WorkspaceWork, compose
from naas_abi_core.services.work.host.lease import LEASE_SECONDS, WorkLease
from naas_abi_core.services.work.projects.adapters.secondary.document_project_repository import (
    PROJECTS,
)
from naas_abi_core.services.work.runs.adapters.secondary.refusing_runs import (
    RefusingRuns,
)
from naas_abi_core.services.work.runs.ports import Runs
from naas_abi_core.services.work.store.documents import WorkStore
from naas_abi_core.services.work.WorkPorts import WorkUnavailable

log = logging.getLogger(__name__)

T = TypeVar("T")

SWEEP_SECONDS = 300.0
CALL_SECONDS = 120.0  # an operation that takes longer is given up on
UNAVAILABLE = "The work service is not served by this process now: try again shortly."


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
    ) -> None:
        """`sessions`: the agent sessions of runs (`RefusingRuns` by default). `organisation_of`: a workspace's
        organisation, read in a worker thread (IAM's container of the workspace). `owner`: this process's id in the
        lease."""
        self._store = store
        self._objects = objects
        self._sessions = sessions or RefusingRuns()
        self._organisation_of = organisation_of
        self._clock = clock
        self._lease = WorkLease(store, owner, lease_seconds, clock)
        self._tick = lease_seconds / 6
        self._sweep_seconds = sweep_seconds
        self._call_seconds = call_seconds
        self._tasks = DocumentTaskRepository(store, clock)
        self._workspaces: dict[str, WorkspaceWork] = {}  # on the loop's thread only
        self._composing: asyncio.Lock | None = None
        self._ready = False
        self._next_sweep = 0.0
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._main: Future[None] | None = None
        self._starting = threading.Lock()

    # Life

    @property
    def owner(self) -> str:
        return self._lease.owner

    @property
    def serving(self) -> bool:
        """Whether this process serves work calls now: it holds the lease and its adoption ended."""
        return self._ready and self._lease.held

    def start(self) -> None:
        """Starts the loop's thread, which takes the lease once it is free and serves from then on."""
        with self._starting:
            if self._thread is not None:
                return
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
        """Stops serving, waits for the work in flight (at most `timeout` seconds), then releases the lease."""
        with self._starting:
            loop, thread, main = self._loop, self._thread, self._main
            self._loop = self._thread = self._main = None
        if loop is None or thread is None:
            return
        if main is not None:
            loop.call_soon_threadsafe(main.cancel)
        with as_service_account("engine"):
            closing = asyncio.run_coroutine_threadsafe(self._close(timeout), loop)
        try:
            closing.result(timeout + 5)
        except Exception as exc:  # noqa: BLE001 - it expires anyway
            log.warning("work host: the lease was not released: %r", exc)
        loop.call_soon_threadsafe(loop.stop)
        thread.join(timeout)
        if not thread.is_alive():
            loop.close()

    # Calls

    def run(self, operation: Callable[[], Awaitable[T]]) -> T:
        """Runs `operation` on the host's loop with the caller's `CallContext`, and gives its result. Raises
        `WorkUnavailable` when this process does not serve now."""
        loop = self._loop
        if loop is None or not self.serving:
            raise WorkUnavailable(UNAVAILABLE)

        async def served() -> T:
            if not self.serving:
                raise WorkUnavailable(UNAVAILABLE)
            return await operation()

        future = asyncio.run_coroutine_threadsafe(served(), loop)
        try:
            return future.result(self._call_seconds)
        except FutureTimeout as late:
            future.cancel()
            raise WorkUnavailable(
                "The work service did not answer in time: try again."
            ) from late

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
                    self._sessions,
                    _HostLabels(self),
                    self._clock,
                )
                await work.adopt()
            self._workspaces[workspace] = work
            return work

    async def task(self, task_id: int) -> Task | None:
        """A task's card, from any project: None when there is none."""
        return await self._tasks.get(task_id)

    async def project_workspace(self, project_id: int) -> str | None:
        """The workspace a project's stored document names; None for no project."""
        stored = await self._store.get(PROJECTS, str(project_id))
        return None if stored is None else str(stored.data["workspace"])

    async def settled(self) -> None:
        """Waits for the work the domains started in the background (tests)."""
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
        while True:
            try:
                await self._tick_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("work host: a tick failed")
            await asyncio.sleep(self._tick)

    async def _tick_once(self) -> None:
        held = await self._lease.hold()
        if held and not self._ready:
            await self._adopt()
        elif not held and self._ready:
            log.warning(
                "work host: the work lease was lost; this process stops serving"
            )
            self._ready = False
            self._workspaces = {}
        if self._ready and time.monotonic() >= self._next_sweep:
            self._next_sweep = time.monotonic() + self._sweep_seconds
            await self._sweep()

    async def _adopt(self) -> None:
        """Composes and adopts each workspace with projects, then serves. A workspace whose adoption fails is
        adopted again at its first call."""
        self._workspaces = {}
        for workspace in await self._known_workspaces():
            try:
                await self.workspace(workspace)
            except Exception:
                log.exception("work host: workspace %s was not adopted", workspace)
        self._ready = self._lease.held
        if self._ready:
            log.info("work host %s serves the work service", self.owner)

    async def _known_workspaces(self) -> list[str]:
        await self._store.ensure(PROJECTS)
        return sorted(
            {
                str(stored.data["workspace"])
                for stored in await self._store.all(PROJECTS)
            }
        )

    async def _sweep(self) -> None:
        now = self._clock()
        for workspace, work in list(self._workspaces.items()):
            try:
                await work.sweep(now)
            except Exception:
                log.exception("work host: the sweep of workspace %s failed", workspace)

    async def _close(self, timeout: float) -> None:
        self._ready = False
        try:
            await asyncio.wait_for(self.settled(), timeout)
        except Exception as exc:  # noqa: BLE001 - the lease goes all the same
            log.warning("work host: work still ran at stop: %r", exc)
        self._workspaces = {}
        await self._lease.release()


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
