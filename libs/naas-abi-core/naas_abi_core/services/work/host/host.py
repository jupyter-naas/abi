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

With a `LandingBinding`, each workspace it composes lands its tasks: its adoption adopts the landings
(`LandingService.adopt`), and its open pull requests are read every `refresh_every` seconds, project by project
(`PullRequestService.start`), as the work service's own account (`work`), which may only read the forge
(`builtin.work`). Only here, in the holder of the work lease: a fence cancels the loop, and `stop` ends it first.

The host follows the agent sessions of its runs (`RunEvents`): the `agent_session` service reports a change of a
session's state (`session_reported`, from its bus topic), and the host reads that state and gives it to the stage
engine (`RunService.session_changed`). The sessions it follows are those its workspaces' stage engines started, and
the live ones of their runs at adoption and at each sweep, when it reads each one's state again
(`WorkspaceWork.follow_up`): a report that comes twice gives the same result, and one the bus lost is late, not lost.

The schedules: the tick (`tick`) fires each due schedule of the due index (`DocumentScheduleJobs`), on the host's
loop, whatever thread asks for it: the kernel job `work_schedules` each minute in NATS mode, and this host's own loop
at each multiple of `tick_seconds` on the wall clock (`tick_in_loop`): at the minute's start without the job, `after`
seconds later with it, for a minute whose trigger reached an engine without the work lease (its run ends SKIPPED
there). Only while it serves; else it does nothing. A tick is safe to repeat: the second one of a minute finds nothing
due. After the fires, the tick starts the check of the schedules paused for their owner in a task of its own
(`_owners_back`): it never holds a fire back. Once its adoption ends and it serves, the host puts the due index right
for the whole platform, in its adoption's task (`_sync_jobs`): one read of the index, each workspace's schedules, and
one read of the schedules' numbers; a workspace composed later is put right at its composition.

A host that loses the lease (a refused renewal, or a lease that runs out before its renewal) is fenced at once: it
stops serving, cancels every task on its loop (the calls in flight, the adoption or the sweep, and the domains'
background work) and forgets its compositions. It adopts again when it takes the lease back. `stop` refuses new
calls, waits for the calls in flight and the domains' background work (at most `timeout` seconds), cancels what
still runs, and only then releases the lease: another process takes it at its next renewal, and serves once its own
adoption ends. The lease is renewed while it waits.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import threading
import time
from collections.abc import Awaitable, Callable, Coroutine
from concurrent.futures import CancelledError, Future
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any, TypeVar

from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam.roles import WORK_ACCOUNT
from naas_abi_core.services.object_storage.ObjectStorageService import (
    ObjectStorageService,
)
from naas_abi_core.services.work.board.adapters.secondary.document_task_repository import (
    DocumentTaskRepository,
)
from naas_abi_core.services.work.board.domain.models import Task
from naas_abi_core.services.work.host.composition import (
    ClosingBinding,
    LandingBinding,
    RecipeBinding,
    WorkspaceWork,
    compose,
)
from naas_abi_core.services.work.host.lease import LEASE_SECONDS, WorkLease
from naas_abi_core.services.work.host.organisation import (
    OrganisationBinding,
    OrganisationWork,
    compose_organisation,
)
from naas_abi_core.services.work.host.organisation_adapters import (
    HostProjectPlaces,
    HostWaitFacts,
)
from naas_abi_core.services.work.projects.adapters.secondary.document_project_repository import (
    PROJECTS,
)
from naas_abi_core.services.work.runs.adapters.secondary.call_acting import (
    CallActing,
    Delegation,
)
from naas_abi_core.services.work.runs.adapters.secondary.refusing_runs import (
    RefusingRuns,
)
from naas_abi_core.services.work.runs.domain.models import (
    Asker,
    Recipient,
    SessionFailure,
    SessionStart,
    SessionStarted,
    SessionState,
    SessionUnavailable,
)
from naas_abi_core.services.work.runs.domain.places import EVERY_SECONDS, StartQueue
from naas_abi_core.services.work.runs.ports import (
    BranchHeads,
    Clearance,
    RunAudit,
    Runs,
)
from naas_abi_core.services.work.schedules.adapters.secondary.document_schedule_jobs import (
    SCHEDULE_JOBS,
    DocumentScheduleJobs,
    DueJob,
)
from naas_abi_core.services.work.schedules.adapters.secondary.document_schedule_repository import (
    SCHEDULES,
    file_place,
    paused_for_owner,
    schedule_numbers,
    schedule_project,
)
from naas_abi_core.services.work.schedules.adapters.secondary.iam_owner_access import (
    IAMOwnerAccess,
)
from naas_abi_core.services.work.schedules.domain.models import ScheduleJob
from naas_abi_core.services.work.schedules.ports import OwnerAccess
from naas_abi_core.services.work.store.documents import WorkStore
from naas_abi_core.services.work.waits.adapters.secondary.board_wait_facts import (
    agent_fact,
    works,
)
from naas_abi_core.services.work.waits.adapters.secondary.document_wait_history import (
    DocumentWaitHistory,
)
from naas_abi_core.services.work.waits.domain.models import AgentFact, Route, Wait
from naas_abi_core.services.work.waits.domain.waits import Waits
from naas_abi_core.services.work.WorkPorts import WorkUnavailable, WorkUnknown

log = logging.getLogger(__name__)

T = TypeVar("T")

SWEEP_SECONDS = 300.0
# How long the answer whether the work service takes a request's wait waits for the run starts in flight: a request may
# open before the start that follows its session returns. Under the agent sessions' own limit (`TAKE_SECONDS`, 2 s).
FOLLOW_SECONDS = 1.5
# A request whose wait the host took: the host reads its session again until it sees it wait, at most TAKEN_READS
# times, TAKEN_READ_SECONDS apart (5 s), not only through the bus's report of it, which can be lost or late.
TAKEN_READS = 20
TAKEN_READ_SECONDS = 0.25
# The waits are read this many seconds after a change: it is a read of whole boards, and the change's caller and the
# boards that people have open come first.
WAITS_READ_AFTER = 3.0
CALL_SECONDS = 120.0  # an operation that takes longer is given up on
CANCEL_SECONDS = (
    5.0  # at stop, how long cancelled work has to end before the lease goes
)
TICK_SECONDS = 60.0  # the host's own loop ticks the schedules this often, at the start of each minute
# With the kernel job, the loop's tick comes this long after the minute's start: the job's run of the minute has
# fired the due schedules then, unless its trigger reached another engine, which does not hold the work lease.
TICK_AFTER_JOB_SECONDS = 15.0
TICK_LIMIT = 500  # the most due schedules one tick fires
TICK_CALL_SECONDS = (
    210.0  # a tick that takes longer is given up on (the job's timeout is 4 minutes)
)
TICK_FIRES = 8  # fires of one tick at the same time
# A schedule whose next due time can't be read (a zone the machine's data lost) is looked at again after this.
UNREADABLE_RETRY = timedelta(hours=1)
# A fire that raised is tried again after this, doubled at each failure in a row, at most FAILED_RETRY_MAX: due
# entries that fail each time never take the places of the others in a tick (TICK_LIMIT).
FAILED_RETRY = timedelta(minutes=1)
FAILED_RETRY_MAX = timedelta(hours=1)
# When IAM gives no revision, or a check failed, the schedules paused for their owner are checked again this often.
OWNER_CHECK_SECONDS = 600.0
OWNER_SCAN_SECONDS = 120.0  # a check of the owners that takes longer is given up on, and tried again later
UNAVAILABLE = "The work service is not served by this process now: try again shortly."
NOT_KNOWN_LATE = "The work service did not answer in time: the call may be done. Read what it changes before you try again."
NOT_KNOWN_FENCED = (
    "The work service stopped serving during the call: the call may be done. Read what it changes before you try "
    "again."
)


def next_tick_in(now: float, every: float, after: float) -> float:
    """Seconds from `now` (a wall-clock timestamp) to the next multiple of `every`, plus `after`: the next tick of
    the host's own loop. Always more than 0."""
    start = (now - after) // every * every + after
    return start + every - now


def failed_retry(failures: int) -> timedelta:
    """How long after a failed fire its schedule is tried again, when it failed `failures` times in a row before:
    FAILED_RETRY, doubled at each failure, at most FAILED_RETRY_MAX."""
    return min(FAILED_RETRY * 2 ** min(failures, 16), FAILED_RETRY_MAX)


@dataclass(frozen=True)
class Ticked:
    """What one tick did: the due entries whose schedule it fired (a fire makes a task only for a due time that
    passed), the fires that raised (tried again later: `failed_retry`), the entries it removed (a schedule gone or
    paused), and whether it started a check of the schedules paused for their owner (`owners_checking`). `busy`:
    another tick still ran, and this one did nothing. `held`: all agents are stopped, or whether they are could not be
    read: no schedule fired, and each one that is due stays so."""

    fired: int = 0
    failed: int = 0
    removed: int = 0
    owners_checking: bool = False
    busy: bool = False
    held: bool = False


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
        tick_seconds: float | None = TICK_SECONDS,
        owners: OwnerAccess | None = None,
        revision: Callable[[], int] | None = None,
        recipes: RecipeBinding | None = None,
        organisations: OrganisationBinding | None = None,
        landing: LandingBinding | None = None,
        heads: BranchHeads | None = None,
        places_every: float = EVERY_SECONDS,
        delegation: Delegation | None = None,
        closing: ClosingBinding | None = None,
        clearance: Clearance | None = None,
    ) -> None:
        """`clearance`: what is asked again right before a start that waited, the fires of a tick and each merge
        (`IAMClearance`); None: nothing more than the act itself asks. `closing`: how the sessions of finished runs close, and who left a workspace. `delegation`: the token of a service account for its person (`CallActing`), for a start that it asked for
        and that waited. `places_every`: how often the starts that wait for a free place are tried with no report of one.
        `landing`: how tasks land (`source_control`); None: no task lands.
        `sessions`: the agent sessions of runs (`RefusingRuns` by default). `heads`: the branches of projects'
        repositories on the forge (`SourceControlBranchHeads`), read for the head of each review round (None: rounds
        record no head). `organisation_of`: a workspace's
        organisation, read in a worker thread (IAM's container of the workspace). `owner`: this process's id in the
        lease. `tick_seconds`: how often its own loop ticks the schedules; None: never (the kernel job does).
        `owners`: whether a schedule's owner works on its project (None: they always do); `revision`: IAM's
        authorization revision, read in a worker thread (None, or one that raises: the owners are checked each
        `OWNER_CHECK_SECONDS`). `recipes`: how workflows' recipes are checked (`RecipeBinding`: on agent profiles
        when given them). `organisations`: what each organisation's coordinators, waits and Masters are bound to
        (`OrganisationBinding`); None: none is composed."""
        self.recipes = recipes or RecipeBinding()
        self._binding = organisations
        self.landing = landing
        self.closing = closing
        self._clearance = clearance
        self._heads = heads
        self._places_every = places_every
        self._acting = CallActing(delegation)
        self._audit: RunAudit | None = None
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
        self._due = DocumentScheduleJobs(store, "", clock)
        self._tick_seconds = tick_seconds
        self._tick_after = 0.0
        self._owners = owners
        self._revision = revision
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._main: Future[None] | None = None
        self._starting = threading.Lock()
        self._sweeps = 0
        self._reset()

    def _reset(self) -> None:
        """The state of one life of the loop; on the loop's thread only, once it runs."""
        self._workspaces: dict[str, WorkspaceWork] = {}
        # The starts of every workspace that wait for a free place, in their order (made again at each adoption).
        self._places = StartQueue(every=self._places_every, opened=False)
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
        # The sessions a start or a resume followed since the last read of their workspace's runs: the start writes the
        # run's session after it returns, so a read meanwhile does not name it yet (`_follow_up` keeps them once).
        self._fresh: set[str] = set()
        self._ticking: asyncio.Lock | None = None  # one tick at a time
        self._looped_tick: asyncio.Task[None] | None = None
        self._next_tick = 0.0
        self._owners_seen: int | None = (
            None  # the IAM revision of the last check of the owners
        )
        self._owners_failed = False  # a check of the last scan failed
        self._next_owner_check = 0.0
        self._owner_scan: asyncio.Task[None] | None = None
        self._side: set[asyncio.Task[None]] = set()  # `_background`'s tasks
        # The run starts and resumes in flight (`_Followed`): each done once it follows its session, or failed.
        self._following_soon: set[asyncio.Future[None]] = set()
        self.owner_scans = 0  # how many checks of the owners ran (tests, logs)
        # The organisations' coordinators, waits routing and Masters (`organisation.py`), by organisation; the
        # organisation of each composed workspace; the platform's waits, once the organisations are adopted.
        self._organisations: dict[str, OrganisationWork] = {}
        self._organisation_of_workspace: dict[str, str] = {}
        # Organisations being composed: each one's composition, awaited by `organisation`.
        self._organising: dict[str, asyncio.Future[OrganisationWork]] = {}
        self._waits: Waits | None = None
        # The last state of each run's agent session it follows, since when, its owner, and whether the work service
        # took the waits of its open requests (`Runs.taken`): the waits' facts.
        self._run_seen: dict[str, tuple[SessionState, datetime, str | None, bool]] = {}
        # The reads of those sessions, numbered as each starts (`_read_run`), and the number of the read that last
        # wrote each session's state: a read older than the last one written changes nothing.
        self._run_reads = 0
        self._run_written: dict[str, int] = {}

    # Life

    def bind_clearance(self, clearance: Clearance | None) -> None:
        """What is asked again before an act that waited, before `start`."""
        self._clearance = clearance

    def bind_access(
        self, owners: OwnerAccess | None, revision: Callable[[], int] | None = None
    ) -> None:
        """The owner check of the schedules (`IAMOwnerAccess`) and IAM's revision, before `start`: the work service
        binds them once it has IAM."""
        self._owners = owners
        self._revision = revision

    def bind_organisations(self, binding: OrganisationBinding | None) -> None:
        """Before `start`: what each organisation's coordinators, waits and Masters are bound to; None: none is
        composed."""
        self._binding = binding

    def bind_audit(self, audit: RunAudit) -> None:
        """Before `start`: the record of each start of a run (`WorkService._audit_run`)."""
        self._audit = audit

    def tick_in_loop(self, seconds: float | None, after: float = 0.0) -> None:
        """Before `start`: the host's own loop ticks the schedules at each multiple of `seconds` on the wall clock,
        `after` seconds later (`TICK_AFTER_JOB_SECONDS` next to the kernel job); None: never."""
        self._tick_seconds = seconds
        self._tick_after = after

    @property
    def store(self) -> WorkStore:
        return self._store

    @property
    def owner(self) -> str:
        return self._lease.owner

    def follows(self, session_id: str) -> contextlib.AbstractContextManager[None]:
        """`Runs.follows`: what the block does, the agent of this session asked for."""
        return self._sessions.follows(session_id)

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
    def sweeps(self) -> int:
        """How many sweeps ended since the host was built: the first one runs once it serves, then each
        `sweep_seconds`."""
        return self._sweeps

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

    def run(
        self, operation: Callable[[], Awaitable[T]], timeout: float | None = None
    ) -> T:
        """Runs `operation` on the host's loop with the caller's `CallContext`, and gives its result (in `timeout`
        seconds, `call_seconds` by default). Raises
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
            return future.result(self._call_seconds if timeout is None else timeout)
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
                    _Followed(
                        self._sessions,
                        self._following,
                        workspace,
                        self._followed,
                        self._follows_soon,
                    ),
                    _HostLabels(self),
                    self._clock,
                    self.recipes,
                    owners=self._owners.in_workspace(workspace)
                    if isinstance(self._owners, IAMOwnerAccess)
                    else self._owners,
                    landing=self.landing,
                    heads=self._heads,
                    places=self._places,
                    acting=self._acting,
                    closing=self.closing,
                    audit=self._audit,
                    clearance=self._clearance,
                )
                work.runs.on_back(partial(self._came_back, workspace))
                await work.adopt()
                self._workspaces[workspace] = work
                self._organisation_of_workspace[workspace] = organisation
                self._watch_board(work)
                if self._closing:
                    # Composed while the host stops (`_close` stopped the workspaces it knew): no refresh, and its
                    # landings that wait for checks stop at their wait.
                    await work.stop_refresh()
                else:
                    # The refresh reads the forge as the work service's account: never as the caller that composed
                    # it. Its start makes its task at once: `_close`, which sets `_closing` first, stops it.
                    with as_service_account(WORK_ACCOUNT):
                        await work.start_refresh()
                    if work.branches is not None:
                        work.branches.start()
                try:
                    await self._follow_up(workspace, work)
                except Exception:
                    log.exception(
                        "work host: the sessions of workspace %s were not read",
                        workspace,
                    )
            if self._ready:
                # Composed after the adoption (its adoption failed then): the platform's sync did not see it.
                self._background(self._sync_workspace(workspace, work))
        if self._binding is not None and self._ready:
            # Outside the composition's lock: an organisation's adoption reads its workspaces.
            with as_service_account("engine"):
                try:
                    await self._organise(organisation)
                except Exception:
                    log.exception(
                        "work host: organisation %s was not composed", organisation
                    )
        return work

    # The organisations

    @property
    def organisations(self) -> dict[str, OrganisationWork]:
        """The organisations composed now, by id: their coordinators, waits routing and Masters."""
        return dict(self._organisations)

    @property
    def waits(self) -> Waits | None:
        """The platform's waits, once the organisations are adopted; None without organisations."""
        return self._waits

    async def organisation(self, organisation: str) -> OrganisationWork:
        """The organisation's coordinators, waits routing and Masters, composed and adopted at its first use; a call
        during its composition waits for it. On the loop. KeyError without organisations (`OrganisationBinding`);
        `WorkUnavailable` when its composition failed, or this host no longer serves it (a fence meanwhile)."""
        if self._binding is None:
            raise KeyError(organisation)
        if (found := self._organisations.get(organisation)) is not None:
            return found
        await self._organise(organisation)
        if (found := self._organisations.get(organisation)) is None:
            raise WorkUnavailable(UNAVAILABLE)
        return found

    async def _organise(self, organisation: str) -> None:
        """Composes the organisation once, attaches its composed workspaces, adopts what a stopped process left of it,
        and starts its loops once the host serves. A workspace composed meanwhile is attached at the end."""
        binding = self._binding
        if binding is None:
            return
        if (found := self._organisations.get(organisation)) is not None:
            for work in self._workspaces_of(organisation):
                found.attach(work)
            return
        if (composing := self._organising.get(organisation)) is not None:
            # Its composition attaches every workspace at its end: this waits for it, its failure is its own.
            with contextlib.suppress(Exception):
                await asyncio.shield(composing)
            return
        composed: asyncio.Future[OrganisationWork] = (
            asyncio.get_running_loop().create_future()
        )
        self._organising[organisation] = composed
        org: OrganisationWork | None = None
        try:
            org = compose_organisation(
                self._store,
                organisation,
                _HostScope(self, organisation),
                binding,
                self._clock,
                working=lambda: self._waits.working_people() if self._waits else (),
                worked=lambda: self._waits.last_worked_people() if self._waits else {},
            )
            for work in self._workspaces_of(organisation):
                org.attach(work)
            await org.adopt()
            org.routing.on_reroute(self._waits_poke)
            # A coordinator's or a Master's session read again changes the waits' facts of it.
            org.coordinators.on_change(self._waits_poke)
            org.master_agent.on_change(self._waits_poke)
            self._organisations[organisation] = org
            for work in self._workspaces_of(organisation):
                org.attach(work)
            composed.set_result(org)
        except BaseException as failed:
            composed.set_exception(
                failed
                if isinstance(failed, Exception)
                else WorkUnavailable(UNAVAILABLE)
            )
            composed.exception()  # retrieved: a failure nobody waited for is not logged twice
            if org is not None and isinstance(failed, Exception):
                # What its adoption started stops: the next use composes it again.
                with contextlib.suppress(Exception):
                    await org.close()
            raise
        finally:
            if self._organising.get(organisation) is composed:
                del self._organising[organisation]
        if self._waits is not None:
            try:
                org.waits_changed(self._waits.open())
                await org.start()
            except Exception:
                log.exception(
                    "work host: organisation %s did not start: tried again at the next sweep",
                    organisation,
                )

    def _workspaces_of(self, organisation: str) -> list[WorkspaceWork]:
        return [
            work
            for workspace, work in list(self._workspaces.items())
            if self._organisation_of_workspace.get(workspace) == organisation
        ]

    def _watch_board(self, work: WorkspaceWork) -> None:
        """A change of the workspace's board, links or runs reads the platform's waits again."""
        if self._binding is None:
            return
        work.board.on_change(self._waits_poke)
        work.order.on_change(self._waits_poke)
        work.runs.on_change(self._waits_poke)

    def _waits_poke(self) -> None:
        if self._waits is not None:
            self._waits.changed()

    async def _start_waits(self) -> None:
        """The platform's waits: their facts from every composed workspace and the organisations' live agents, each
        open wait routed by its workspace's organisation. Started after the organisations' routing."""
        waits = Waits(
            HostWaitFacts(lambda: list(self._workspaces.values()), self._agent_facts),
            DocumentWaitHistory(self._store),
            HostProjectPlaces(
                lambda: list(self._workspaces.values()),
                self._binding.workspace_name if self._binding else (lambda w: w),
            ),
            clock=self._clock,
            on=self._route_wait,
            after=WAITS_READ_AFTER,
        )
        waits.on_change(self._waits_heard)
        waits.on_work(self._work_heard)
        self._waits = waits
        await waits.start()
        waits.changed()

    async def _agent_facts(self) -> list[AgentFact]:
        now = self._clock()
        facts: list[AgentFact] = []
        for session_id, (state, since, owner, taken) in list(self._run_seen.items()):
            if session_id not in self._following:
                del self._run_seen[session_id]
                self._run_written.pop(session_id, None)
                continue
            fact = agent_fact(session_id, state, since, owner=owner, taken=taken)
            if fact is not None:
                facts.append(fact)
        # A session read as gone has a read number and no fact: it goes once the host no longer follows it.
        for session_id in [s for s in self._run_written if s not in self._following]:
            del self._run_written[session_id]
        for org in list(self._organisations.values()):
            facts.extend(org.agent_facts(now))
        return facts

    async def _see_run(self, session_id: str, task_id: int) -> None:
        """The state of a run's agent session now, for the waits: read once per report, as the work service's
        account reads it. It never fails: the waits' facts never stop a run's report or the follow-up."""
        if self._binding is None:
            return
        try:
            await self._read_run(session_id, task_id)
        except Exception:
            log.warning(
                "work host: agent session %s was not read for the waits",
                session_id,
                exc_info=True,
            )

    async def _read_run(self, session_id: str, task_id: int) -> None:
        """Reads the session and records what it read, unless a read that started after this one recorded first: a
        report and a sweep read the same session at the same time, and an older read never writes over a newer
        one (a sweep's read of a request that an answer, reported meanwhile, closed)."""
        self._run_reads += 1
        read = self._run_reads
        state = await self._sessions.state(session_id)
        if state is None:
            if self._run_written.get(session_id, 0) > read:
                return  # a newer read recorded the session while this one read it
            gone = self._run_seen.pop(session_id, None)
            self._run_written[session_id] = read
            if gone is not None and works(gone[0]):
                await self._run_worked(task_id)
            return
        before = self._run_seen.get(session_id)
        owner = (
            before[2]
            if before is not None
            else await self._run_owner(session_id, task_id)
        )
        # Read with each report while it waits: each request that opens and each answer is reported, also on a
        # session that stays waiting (`AgentSessionRunEvents`).
        taken = (
            await self._run_taken(session_id, before)
            if state is SessionState.WAITING
            else False
        )
        if self._run_written.get(session_id, 0) > read:
            return  # a newer read recorded the session while this one read it
        before = self._run_seen.get(session_id)  # as it is now
        since = (
            before[1] if before is not None and before[0] is state else self._clock()
        )
        if before is not None:
            owner = before[2]
        self._run_seen[session_id] = (state, since, owner, taken)
        self._run_written[session_id] = read
        if works(state) or (before is not None and works(before[0])):
            await self._run_worked(task_id)

    async def _run_worked(self, task_id: int) -> None:
        """An agent of the task works, or did until now: said to the waits as it is reported. They read the boards some
        seconds later, and its turn may have ended by then."""
        if self._waits is None:
            return
        task = await self._tasks.get(task_id)
        if task is not None and task.archived_at is None:
            self._waits.worked(task.project_id, task.owner_id)

    async def _run_taken(
        self,
        session_id: str,
        before: tuple[SessionState, datetime, str | None, bool] | None,
    ) -> bool:
        """Whether the work service took the waits of the session's open requests, as the agent session service
        recorded each one. A read that fails keeps the last one read."""
        try:
            return await self._sessions.taken(session_id)
        except Exception:  # noqa: BLE001 - the last one read
            log.warning("work host: the taken requests of %s were not read", session_id)
            return before[3] if before is not None else False

    async def _run_owner(self, session_id: str, task_id: int) -> str | None:
        """Whom a run's agent session belongs to: as the agent session service says, else its task's owner."""
        binding = self._binding
        if binding is not None and binding.task_sessions.owner is not None:
            try:
                if (owner := await binding.task_sessions.owner(session_id)) is not None:
                    return owner
            except Exception:  # noqa: BLE001 - the task's owner then
                log.debug("work host: the owner of %s was not read", session_id)
        card = await self.task(task_id)
        return card.owner_id if card is not None else None

    async def takes_session_wait(self, session_id: str, owner: str | None) -> bool:
        """Whether the work service takes the wait of a request that a run session of `owner`'s opens now: a
        coordinator or a thread of the owner holds it or takes it (`OrganisationWork.takes_wait`). Awaited on any loop
        (the agent sessions' runner, `WaitNotifier.taken`, which gives up after its own limit and records its answer
        with the request): the caller's loop stays free while the host's loop answers. The host keeps nothing of it:
        the waits read the answer the agent sessions recorded (`Runs.taken`). False when this process does not serve,
        and for a session that no run of it follows."""
        loop = self._loop
        if self._binding is None or loop is None or not self.serving:
            return False
        try:
            with as_service_account("engine"):
                if asyncio.get_running_loop() is loop:
                    return await self._takes(session_id, owner)
                future = asyncio.run_coroutine_threadsafe(
                    self._takes(session_id, owner), loop
                )
            return await asyncio.wrap_future(future)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - the session's own item then
            log.warning(
                "work host: whether a coordinator takes the wait of %s was not read",
                session_id,
            )
            return False

    async def _takes(self, session_id: str, owner: str | None) -> bool:
        if not self.serving:
            return False
        followed = self._following.get(session_id)
        if followed is None:
            # Its request may open before the start that follows it returns (a busy loop): wait for the starts in
            # flight, under the agent sessions' own limit. So may that of an agent that comes back after its session
            # ended: its run goes on now.
            soon: set[asyncio.Future[None]] = set(self._following_soon)
            if self._away(session_id):
                soon.add(self._background(self._back_again(session_id)))
            if soon:
                await asyncio.wait(soon, timeout=FOLLOW_SECONDS)
                followed = self._following.get(session_id)
        if followed is None:
            return False
        workspace, task_id = followed
        organisation = self._organisation_of_workspace.get(workspace)
        org = self._organisations.get(organisation) if organisation else None
        if org is None:
            return False
        card = await self.task(task_id)
        takes = card is not None and org.takes_wait(
            session_id, task_id, card.project_id, owner, card.owner_id
        )
        if takes:
            self._background(self._see_taken(session_id), settles=False)
        return takes

    async def _see_taken(self, session_id: str) -> None:
        """The host took the wait of a request that opens now: it reads the session (as a report) until it sees it
        wait with its requests taken, so that its coordinator is woken now, even when the bus's report of the request
        is lost or late (else: at the next sweep). At most `TAKEN_READS` reads; a later report reads it as before."""
        for _ in range(TAKEN_READS):
            await asyncio.sleep(TAKEN_READ_SECONDS)
            if not self.serving or session_id not in self._following:
                return
            with as_service_account("engine"):
                await self._reported(session_id)
            seen = self._run_seen.get(session_id)
            if seen is not None and seen[0] is SessionState.WAITING and seen[3]:
                return

    def _route_wait(self, wait: Wait) -> Route:
        organisation = (
            self._organisation_of_workspace.get(wait.workspace_id)
            if wait.workspace_id is not None
            else None
        )
        org = self._organisations.get(organisation) if organisation else None
        return org.route(wait) if org is not None else Route()

    def _waits_heard(self) -> None:
        waits = self._waits
        if waits is None:
            return
        open_waits = waits.open()
        for org in list(self._organisations.values()):
            org.waits_changed(open_waits)

    def _work_heard(self) -> None:
        for org in list(self._organisations.values()):
            org.quiet.changed()

    async def task(self, task_id: int) -> Task | None:
        """A task's card, from any project: None when there is none."""
        return await self._tasks.get(task_id)

    async def project_workspace(self, project_id: int) -> str | None:
        """The workspace a project's stored document names; None for no project."""
        stored = await self._store.get(PROJECTS, str(project_id))
        return None if stored is None else str(stored.data["workspace"])

    # The schedules

    async def schedule_project(self, schedule_id: int) -> int | None:
        """The project a schedule's stored document names, from any workspace; None for no schedule."""
        return await schedule_project(self._store, schedule_id)

    async def schedule_file_place(self, file_id: int) -> tuple[int, int] | None:
        """The schedule that names a file and its project, from any workspace; None for no file."""
        return await file_place(self._store, file_id)

    def run_tick(self, at: datetime | None = None) -> Ticked:
        """`tick`, from any thread (the kernel job's): it runs on the host's loop, which owns the domains' locks.
        `WorkUnavailable` when this process does not serve now: nothing was fired."""
        return self.run(lambda: self.tick(at), TICK_CALL_SECONDS)

    async def tick(self, at: datetime | None = None, limit: int = TICK_LIMIT) -> Ticked:
        """Fires the due schedules, on the loop: at most `limit` entries of the due index whose next check is not after
        now (or `at`, the time the job was due, when this clock is behind it), oldest first. Each one's
        `Schedules.fire(at=)` runs in its workspace; then its next check is its next due time (`Schedules.next_run`),
        written by CAS, or the entry goes for a schedule gone or paused. A fire that raises keeps its due time (the
        domain records nothing): its entry's next check is the tick's minute plus `failed_retry` (by CAS), so that
        entries that fail each time never fill a tick; one schedule that fails never stops the others. After them, it
        starts the check of the schedules paused for their owner when one is due (`_start_owner_scan`), in a task of
        its own: the tick does not wait for it. One tick at a time: a tick while one runs does nothing (`busy`). While
        all agents are stopped, or that can't be read, it fires nothing (`held`): a schedule that came due meanwhile
        fires once, late, when agents may start again."""
        if self._ticking is None:
            self._ticking = asyncio.Lock()
        if self._ticking.locked():
            return Ticked(busy=True)
        async with self._ticking:
            if (
                self._clearance is not None
                and (await self._clearance.agents()).held is not None
            ):
                return Ticked(held=True)
            now = self._clock()
            due_at = now if at is None else max(now, at)
            entries = await self._due.due(due_at, limit)
            gate = asyncio.Semaphore(TICK_FIRES)

            async def one(entry: DueJob) -> str:
                async with gate:
                    return await self._fire(entry, due_at)

            outcomes = await asyncio.gather(*(one(entry) for entry in entries))
            return Ticked(
                fired=outcomes.count("fired"),
                failed=outcomes.count("failed"),
                removed=outcomes.count("removed"),
                owners_checking=await self._start_owner_scan(),
            )

    async def _fire(self, entry: DueJob, at: datetime) -> str:
        try:
            work = await self.workspace(entry.workspace)
            schedule = await work.schedules.fire(entry.schedule_id, at=at)
            if schedule is None or schedule.paused:
                await self._due.drop(entry)
                return "removed"
            following = work.schedules.next_run(schedule) or (
                self._clock() + UNREADABLE_RETRY
            )
            await self._due.checked(entry, following)
            return "fired"
        except asyncio.CancelledError:
            raise
        except Exception:
            retry = failed_retry(entry.failures)
            log.exception(
                "work: schedule %d did not fire (%d times in a row); it is tried again in %s",
                entry.schedule_id,
                entry.failures + 1,
                retry,
            )
            try:
                # From the minute's start: a retry of 1 minute is the next minute's tick, not the one after it.
                minute = max(at, self._clock()).replace(second=0, microsecond=0)
                await self._due.failed(entry, minute + retry)
            except asyncio.CancelledError:
                raise
            except Exception:  # the store fails too: the entry stays due, and the next tick tries again
                log.exception(
                    "work: the next check of schedule %d was not written",
                    entry.schedule_id,
                )
            return "failed"

    async def _start_owner_scan(self) -> bool:
        """Starts the check of the schedules paused for their owner (`_owners_back`) in a task of its own, when one is
        due and none runs: when IAM's authorization revision moved since the last check; else, when IAM gives none or
        a check of the last scan failed, every `OWNER_CHECK_SECONDS`. Whether it started one."""
        if self._owners is None or (
            self._owner_scan is not None and not self._owner_scan.done()
        ):
            return False
        revision: int | None = None
        if self._revision is not None:
            try:
                revision = await asyncio.to_thread(self._revision)
            except Exception:  # noqa: BLE001 - checked on the clock instead
                revision = None
        on_clock = time.monotonic() >= self._next_owner_check
        moved = revision is not None and revision != self._owners_seen
        if not (moved or ((revision is None or self._owners_failed) and on_clock)):
            return False
        self._owners_seen = revision
        self._next_owner_check = time.monotonic() + OWNER_CHECK_SECONDS
        self._owner_scan = self._background(self._owners_back())
        return True

    async def _owners_back(self) -> None:
        """The schedules paused for their owner (`paused_reason` "owner lost"), each checked again as `sync_jobs` does
        (`Schedules.owner_back`), in `OWNER_SCAN_SECONDS` at most. A check that fails, or a scan that ran out of time,
        has the scan run again on the clock (`OWNER_CHECK_SECONDS`), not at each tick."""
        self.owner_scans += 1
        failed = 0
        checked = 0

        async def scan() -> None:
            nonlocal failed, checked
            for schedule_id, project_id in await paused_for_owner(self._store):
                try:
                    workspace = await self.project_workspace(project_id)
                    if workspace is not None:
                        work = await self.workspace(workspace)
                        await work.schedules.owner_back(schedule_id)
                        checked += 1
                except asyncio.CancelledError:
                    raise
                except Exception:
                    failed += 1
                    log.exception(
                        "work: the owner of schedule %d was not checked", schedule_id
                    )

        try:
            await asyncio.wait_for(scan(), OWNER_SCAN_SECONDS)
        except TimeoutError:
            failed += 1
            log.warning(
                "work: the check of the schedules paused for their owner ran out of time"
            )
        except Exception:
            failed += 1
            log.exception("work: the schedules paused for their owner were not read")
        self._owners_failed = failed > 0
        if checked or failed:
            log.info(
                "work: %d schedules paused for their owner checked, %d not",
                checked,
                failed,
            )

    def _background(
        self, work: Coroutine[object, object, None], settles: bool = True
    ) -> asyncio.Task[None]:
        """Work of the host's own, in a task of its own on the loop: `stop` waits for it as for a call. `settles`:
        `settled` waits for it too."""
        task = asyncio.get_running_loop().create_task(work)
        self._calls.add(task)  # type: ignore[arg-type]
        if settles:
            self._side.add(task)

        def ended(done: asyncio.Task[None]) -> None:
            self._calls.discard(done)  # type: ignore[arg-type]
            self._side.discard(done)

        task.add_done_callback(ended)
        return task

    async def _sync_jobs(self, term: int) -> None:
        """The due index put right for the whole platform, once the host serves (in its adoption's task): one read of
        the index, then each composed workspace's schedules (`Schedules.sync_jobs`, which leaves the other
        workspaces' entries alone), then one read of the numbers of every schedule on the platform: an entry whose
        schedule is gone everywhere goes. A workspace that fails here is put right at its next composition."""
        try:
            registered = await self._due.jobs()
        except Exception:
            log.exception("work host: the due index was not read")
            return
        for workspace, work in list(self._workspaces.items()):
            if not self._holds(term):
                return
            await self._sync_workspace(workspace, work, registered)
        if not self._holds(term):
            return
        try:
            numbers = await schedule_numbers(self._store)
            gone = [j.schedule_id for j in registered if j.schedule_id not in numbers]
            for schedule_id in gone:
                await self._due.remove(schedule_id)
        except Exception:
            log.exception("work host: the entries of schedules gone were not removed")
            return
        if gone:
            log.info("work host: %d schedule jobs of schedules gone removed", len(gone))

    async def _sync_workspace(
        self,
        workspace: str,
        work: WorkspaceWork,
        registered: list[ScheduleJob] | None = None,
    ) -> None:
        """The due index of the workspace's schedules put right (`Schedules.sync_jobs`): its entries only."""
        try:
            changed = await work.schedules.sync_jobs(registered, others=False)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception(
                "work host: the schedules of workspace %s were not synced", workspace
            )
            return
        if changed:
            log.info(
                "work host: %d schedule jobs of workspace %s put right",
                changed,
                workspace,
            )

    async def _loop_tick(self) -> None:
        try:
            await self.tick()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("work host: the schedules' tick failed")

    # The agent sessions of runs (`RunEvents`)

    def session_reported(self, session_id: str) -> None:
        """The `agent_session` service reported a change of a session: a turn started or ended, a request opened or
        was answered, the session stopped or failed. From any thread, at least once, in any order. Only a session of a run it
        follows, while it serves: the stage engine reads its state now, as the engine, and acts on it."""
        loop = self._loop
        if loop is None or not self.serving:
            return
        if (
            session_id not in self._following
            and not any(
                org.knows(session_id) for org in list(self._organisations.values())
            )
            and not self._away(session_id)
        ):
            return
        with as_service_account("engine"):
            loop.call_soon_threadsafe(self._report, session_id)

    def place_free(self) -> None:
        """An agent of any session gave its place back: the starts that wait for one are tried. From any thread."""
        loop = self._loop
        if loop is not None and self.serving:
            loop.call_soon_threadsafe(self._place_free)

    def _place_free(self) -> None:
        self._places.poke()

    def logins_changed(self, person: str) -> None:
        """The person's logins may run more than before (one added, a token replaced, room again): from any thread.
        Their coordinators, threads' agents and coordinators' Masters refused for want of a login may start again."""
        loop = self._loop
        if loop is None or not self.serving:
            return
        with as_service_account("engine"):
            loop.call_soon_threadsafe(self._logins_changed, person)

    def _logins_changed(self, person: str) -> None:
        if not self.serving:
            return
        for org in list(self._organisations.values()):
            try:
                org.logins_changed(person)
            except Exception:
                log.exception("work host: a change of logins was not told")

    def _report(self, session_id: str) -> None:
        """A report, read in the host's background on its loop: `settled` and `stop` wait for it."""
        if self.serving:
            self._background(self._reported(session_id))

    async def _reported(self, session_id: str) -> None:
        if not self.serving:
            return
        for org in list(self._organisations.values()):
            if org.knows(session_id):
                # Its coordinators or Masters read the session, then tell their change: the waits read again then.
                org.reported(session_id)
        found = self._following.get(session_id)
        if found is None:
            await self._back_again(session_id)
            return
        workspace, task_id = found
        await self._see_run(session_id, task_id)
        # After its state is recorded: a read of the waits before it would read the state before the report. One that
        # does not work may wait on a person.
        seen = self._run_seen.get(session_id)
        if self._waits is not None:
            self._waits.changed(soon=seen is not None and not works(seen[0]))
        work = self._workspaces.get(workspace)
        if work is None:
            return
        try:
            await work.runs.report(task_id, session_id)
        except Exception:
            log.exception(
                "work host: the report of agent session %s failed", session_id
            )

    def _away(self, session_id: str) -> bool:
        """Whether it is a run's session that ended by itself, and may go on."""
        return any(
            session_id in work.runs.away for work in list(self._workspaces.values())
        )

    async def _back_again(self, session_id: str) -> None:
        """The report of a run's session that ended by itself: when it runs again, its run goes on, and the host
        follows it again (`_came_back`)."""
        for work in list(self._workspaces.values()):
            task_id = work.runs.away.get(session_id)
            if task_id is None:
                continue
            try:
                await work.runs.report(task_id, session_id)
            except Exception:
                log.exception(
                    "work host: the report of agent session %s failed", session_id
                )

    def _came_back(self, workspace: str, task_id: int, session_id: str) -> None:
        """A run's session goes on after it ended: followed again, and read for the waits."""
        self._following[session_id] = (workspace, task_id)
        self._followed(session_id)

    async def _follow_up(self, workspace: str, work: WorkspaceWork) -> None:
        """Follows the workspace's live sessions, each one's state read again (`WorkspaceWork.follow_up`). It forgets
        only what it followed before the read, and only after a complete read: a session started or resumed during the
        read stays followed, and so do those of a project that could not be read. A session started or resumed since the
        last read (`_fresh`) that no run of its task names yet stays followed too, once: its start writes the run's
        session after it returns, so a read meanwhile does not find it. One that a run names, and no longer as live (it
        ended), is forgotten as before.

        It reads each live session again for the waits too (`_see_run`), also one it read before: a lost report (for
        example the one after the person answers a request) leaves the waits on the old state until the sweep. The
        waits read again when a state differs from the one they had, and when a session is no longer followed (its
        wait closes)."""
        before = {
            session_id: place
            for session_id, place in self._following.items()
            if place[0] == workspace
        }
        live, complete = await work.follow_up()
        changed = False
        for session_id, place in before.items() if complete else ():
            if session_id not in live and self._following.get(session_id) is place:
                if session_id in self._fresh:
                    self._fresh.discard(session_id)
                    if not await _named(work, session_id, place[1]):
                        continue  # its start has not written its run yet: kept, once
                    if self._following.get(session_id) is not place:
                        continue  # started again during the read
                del self._following[session_id]
                changed = True
        for session_id, task_id in live.items():
            self._fresh.discard(session_id)
            self._following[session_id] = (workspace, task_id)
            if self._binding is not None:
                seen = self._run_seen.get(session_id)
                await self._see_run(session_id, task_id)
                # A session read here for the first time may hold a wait (a report of it came before it was
                # followed); one read before may have changed with no report.
                changed = (
                    changed or seen is None or self._run_seen.get(session_id) != seen
                )
        if changed:
            # The waits read the states now, not at the next change.
            self._waits_poke()

    def _follows_soon(self) -> Callable[[], None]:
        """A run start or resume in flight: `_takes` waits for it (at most `FOLLOW_SECONDS`). The callable ends it."""
        soon: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._following_soon.add(soon)

        def done() -> None:
            self._following_soon.discard(soon)
            if not soon.done():
                soon.set_result(None)

        return done

    def _followed(self, session_id: str) -> None:
        """A session the host starts following now: read once, as a report is (`_reported`). Its agent may have asked
        before the start recorded it (a busy loop): that report was dropped, and the agent, waiting on its answer,
        reports nothing more. In the background, as the engine: the start returns first."""
        self._fresh.add(session_id)
        if not self.serving:
            return
        with as_service_account("engine"):
            self._background(self._reported(session_id))

    async def settled(self) -> None:
        """Waits for the work the domains and the host started in the background (tests, `stop`): the check of the
        owners, the sync of a workspace composed late, the read of a session it now follows or that the bus reported
        (each report given before the call). Again until none is left:
        a domain's work can start the host's (a run's start ends, and the host reads its session). Not the reads of a
        session whose request wait it took (`_see_taken`): `stop` waits for them as for a call."""
        while True:
            while self._side:
                await asyncio.wait(list(self._side))
            for work in list(self._workspaces.values()):
                await work.settled()
            if self._waits is not None:
                await self._waits.settled()
            for org in list(self._organisations.values()):
                await org.settled()
            await self._places.settled()
            if not self._side:
                return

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
        if self._closing:
            return
        if self._ready:
            # Next to the sweeps, never behind one.
            self._start_loop_tick()
        if self._job is not None:
            return
        term = self._lease.term
        if not self._ready:
            self._start_job(self._adopt(term))
        elif time.monotonic() >= self._next_sweep:
            self._next_sweep = time.monotonic() + self._sweep_seconds
            self._start_job(self._sweep(term))

    def _start_loop_tick(self) -> None:
        """The schedules' tick of the host's own loop, in a task of its own, counted as a call: at once when it
        begins to serve, then at each multiple of `tick_seconds` on the wall clock, `_tick_after` seconds later. The
        loop looks at it at each renewal of the lease, so it is late by a renewal's interval at most."""
        if (
            self._tick_seconds is None
            or self._looped_tick is not None
            or time.monotonic() < self._next_tick
        ):
            return
        self._next_tick = time.monotonic() + next_tick_in(
            time.time(), self._tick_seconds, self._tick_after
        )
        task = asyncio.get_running_loop().create_task(self._loop_tick())
        self._looped_tick = task
        self._calls.add(task)  # type: ignore[arg-type]

        def ended(done: asyncio.Task[None]) -> None:
            self._calls.discard(done)  # type: ignore[arg-type]
            if self._looped_tick is done:
                self._looped_tick = None

        task.add_done_callback(ended)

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
        self._places.drop()
        self._workspaces = {}
        self._following = {}
        self._fresh = set()
        # The organisations' loops, wakes and starts are cancelled below with every other task: their agent sessions
        # keep running, for the next holder of the lease to adopt.
        self._organisations = {}
        self._organisation_of_workspace = {}
        self._organising = {}
        self._waits = None
        self._run_seen = {}
        self._run_written = {}
        self._composing = None
        self._job = None
        self._looped_tick = None
        self._ticking = None
        self._owners_seen = None
        self._owners_failed = False
        self._next_owner_check = 0.0
        self._owner_scan = None
        self._side = set()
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
        workspace whose adoption fails is adopted again at its first call. The starts that wait for a free place are
        tried once each workspace put its own back in the queue."""
        self._places.drop()
        self._places = StartQueue(every=self._places_every, opened=False)
        self._workspaces = {}
        self._following = {}
        self._fresh = set()
        self._organisations = {}
        self._organisation_of_workspace = {}
        self._waits = None
        await self._store.ensure(SCHEDULES, SCHEDULE_JOBS)
        for workspace in await self._known_workspaces():
            if not self._holds(term):
                return
            try:
                await self.workspace(workspace)
            except Exception:
                log.exception("work host: workspace %s was not adopted", workspace)
                continue
        if self._binding is not None:
            await self._adopt_organisations(term)
        if self._holds(term):
            self._ready = True
            self._places.open()
            log.info("work host %s serves the work service", self.owner)
            # Serving: the calls do not wait for it. A call meanwhile is safe: the tick puts right an entry that a
            # stale read here left (it fires what the stored schedule says, and drops the entry of one gone or paused).
            await self._sync_jobs(term)

    async def _adopt_organisations(self, term: int) -> None:
        """Each organisation of the composed workspaces: composed and adopted (its coordinators and Masters, its
        kept routed waits, those never handed handed), then the platform's waits start, then their loops. It ends
        early when the lease is lost."""
        for organisation in sorted(set(self._organisation_of_workspace.values())):
            if not self._holds(term):
                return
            try:
                await self._organise(organisation)
            except Exception:
                log.exception(
                    "work host: organisation %s was not adopted", organisation
                )
        if not self._holds(term):
            return
        try:
            await self._start_waits()
        except Exception:
            # Without the waits the host still serves: the organisations run, no wait is routed until the next
            # adoption.
            log.exception("work host: the waits did not start")
        await self._start_organisations(term)

    async def _compose_organisations(self, term: int) -> None:
        """Each organisation of the composed workspaces that is neither composed nor being composed (its composition
        failed): composed again, logged when it fails again."""
        for organisation in sorted(set(self._organisation_of_workspace.values())):
            if not self._holds(term):
                return
            if organisation in self._organisations or organisation in self._organising:
                continue
            try:
                await self._organise(organisation)
            except Exception:
                log.exception(
                    "work host: organisation %s was not composed: tried again at the next sweep",
                    organisation,
                )

    async def _start_organisations(self, term: int) -> None:
        """The loops of each organisation not started yet; one that fails is logged and tried again at the next
        sweep, the others start."""
        for organisation, org in list(self._organisations.items()):
            if not self._holds(term) or org.started:
                continue
            try:
                org.waits_changed(self._waits.open() if self._waits else ())
                await org.start()
            except Exception:
                log.exception("work host: organisation %s did not start", organisation)

    async def _known_workspaces(self) -> list[str]:
        await self._store.ensure(PROJECTS)
        return sorted(
            {
                str(stored.data["workspace"])
                for stored in await self._store.all(PROJECTS)
            }
        )

    async def _sweep(self, term: int) -> None:
        """The sweep rules of each workspace, and the composition or the start of an organisation whose composition or
        start failed; it ends early when the lease is lost."""
        try:
            await self._sweep_workspaces(term)
            if self._binding is not None and self._ready:
                await self._compose_organisations(term)
                await self._start_organisations(term)
        finally:
            self._sweeps += 1

    async def _sweep_workspaces(self, term: int) -> None:
        now = self._clock()
        for workspace, work in list(self._workspaces.items()):
            if not self._holds(term):
                return
            try:
                await work.sweep(now)
            except Exception:
                log.exception("work host: the sweep of workspace %s failed", workspace)
            if work.branches is not None:
                work.branches.sweep()
            try:
                await self._follow_up(workspace, work)
            except Exception:
                log.exception(
                    "work host: the sessions of workspace %s were not read", workspace
                )
            try:
                await work.close_finished()
            except Exception:
                log.exception(
                    "work host: the finished sessions of workspace %s were not closed",
                    workspace,
                )

    async def _close(self, timeout: float) -> None:
        """`stop`, on the loop. The keeper renews the lease until the end: the work this host waits for never
        overlaps another host's."""
        self._closer = asyncio.current_task()
        self._closing = True
        self._ready = False  # no new call
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        self._places.drop()  # no new start; the one in progress ends (`settled`)
        for work in list(self._workspaces.values()):
            await work.stop_refresh()
        ongoing = [*self._calls, *([self._job] if self._job is not None else [])]
        if ongoing:
            _, late = await asyncio.wait(ongoing, timeout=timeout)
            if late:
                log.warning("work host: %d calls still ran at stop", len(late))
        try:
            await asyncio.wait_for(self.settled(), max(0.0, deadline - loop.time()))
        except Exception as exc:  # noqa: BLE001 - what still runs is cancelled below
            log.warning("work host: work still ran at stop: %r", exc)
        try:
            await asyncio.wait_for(
                self._close_organisations(), max(0.0, deadline - loop.time())
            )
        except Exception as exc:  # noqa: BLE001 - what still runs is cancelled below
            log.warning("work host: the organisations did not close: %r", exc)
        # What still runs is cancelled, the renewals last, before the lease goes.
        others = [t for t in asyncio.all_tasks() if t is not self._closer]
        for task in others:
            task.cancel()
        stuck = (
            (await asyncio.wait(others, timeout=CANCEL_SECONDS))[1] if others else set()
        )
        self._workspaces = {}
        self._organisations = {}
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

    async def _close_organisations(self) -> None:
        """Their loops stop and their saves end, the waits record their last sign of life: before the lease goes."""
        organisations, self._organisations = list(self._organisations.values()), {}
        for org in organisations:
            await org.close()
        waits, self._waits = self._waits, None
        if waits is not None:
            await waits.stop()


class _HostScope:
    """`organisation_adapters.Scope` of one organisation over the host: its composed workspaces, and the workspace of
    a task, a project or a run's agent session, in that organisation alone."""

    def __init__(self, host: WorkHost, organisation: str) -> None:
        self._host = host
        self._organisation = organisation

    @property
    def organisation(self) -> str:
        return self._organisation

    async def workspaces(self) -> list[WorkspaceWork]:
        return sorted(
            self._host._workspaces_of(self._organisation), key=lambda w: w.workspace
        )

    def composed(self) -> list[str]:
        return sorted(
            workspace
            for workspace, organisation in list(
                self._host._organisation_of_workspace.items()
            )
            if organisation == self._organisation
        )

    async def _in_organisation(self, workspace: str | None) -> WorkspaceWork | None:
        if workspace is None:
            return None
        host = self._host
        organisation = host._organisation_of_workspace.get(workspace)
        if organisation is None:
            organisation = await asyncio.to_thread(host._organisation_of, workspace)
        if organisation != self._organisation:
            return None
        return await host.workspace(workspace)

    async def of_task(self, task_id: int) -> WorkspaceWork | None:
        card = await self._host.task(task_id)
        if card is None:
            return None
        return await self.of_project(card.project_id)

    async def of_project(self, project_id: int) -> WorkspaceWork | None:
        return await self._in_organisation(
            await self._host.project_workspace(project_id)
        )

    async def of_session(self, session_id: str) -> tuple[WorkspaceWork, int] | None:
        found = self._host._following.get(session_id)
        if found is None:
            return None
        work = await self._in_organisation(found[0])
        return None if work is None else (work, found[1])


async def _named(work: WorkspaceWork, session_id: str, task_id: int) -> bool:
    """Whether a run of the task names the session: once its start wrote the run."""
    return any(
        run.session_id == session_id for run in await work.runs.sessions(task_id)
    )


class _Followed:
    """The agent sessions of one workspace's stage engine: the host follows each session it starts or resumes."""

    def __init__(
        self,
        sessions: Runs,
        following: dict[str, tuple[str, int]],
        workspace: str,
        followed: Callable[[str], None] = lambda session_id: None,
        soon: Callable[[], Callable[[], None]] = lambda: lambda: None,
    ) -> None:
        """`followed(session_id)`: told each time a session is recorded as followed, so that the host reads it once
        (a report that came before is not lost). `soon()`: a start or a resume of a run begins; the callable it
        gives ends it, once its session is followed or it failed."""
        self._sessions = sessions
        self._following = following
        self._workspace = workspace
        self._followed = followed
        self._soon = soon

    async def start(self, spec: SessionStart) -> SessionStarted:
        done = self._soon() if spec.task_id is not None else (lambda: None)
        try:
            started = await self._sessions.start(spec)
            if spec.task_id is not None:
                self._following[started.session_id] = (self._workspace, spec.task_id)
                self._followed(started.session_id)
            return started
        finally:
            done()

    async def recipient(self, spec: SessionStart) -> Recipient:
        return await self._sessions.recipient(spec)

    async def asker(self, workspace_id: str, project_id: int) -> Asker | None:
        return await self._sessions.asker(workspace_id, project_id)

    def follows(self, session_id: str) -> contextlib.AbstractContextManager[None]:
        return self._sessions.follows(session_id)

    async def resume(
        self,
        session_id: str,
        prompt: str,
        task_id: int | None = None,
        effort: str | None = None,
        asker: Asker | None = None,
        ask_right: bool = False,
    ) -> SessionStarted:
        done = self._soon() if task_id is not None else (lambda: None)
        try:
            resumed = await self._sessions.resume(
                session_id,
                prompt,
                task_id=task_id,
                effort=effort,
                asker=asker,
                ask_right=ask_right,
            )
            if task_id is not None:
                # A sweep forgets a session once its run ended: the resumed run is followed again.
                self._following[resumed.session_id] = (self._workspace, task_id)
                self._followed(resumed.session_id)
            return resumed
        finally:
            done()

    async def prompt(self, session_id: str, text: str) -> None:
        await self._sessions.prompt(session_id, text)

    async def cancel(self, session_id: str) -> None:
        await self._sessions.cancel(session_id)

    async def stop(self, session_id: str) -> None:
        await self._sessions.stop(session_id)

    async def close(self, session_id: str) -> bool:
        return await self._sessions.close(session_id)

    async def state(self, session_id: str) -> SessionState | None:
        return await self._sessions.state(session_id)

    async def taken(self, session_id: str) -> bool:
        return await self._sessions.taken(session_id)

    async def failure(self, session_id: str) -> SessionFailure | None:
        return await self._sessions.failure(session_id)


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
