"""Use cases over module jobs: the overview, run history, and audited actions.

The overview degrades per source (engine catalog, discovery, run store, queue)
and reports ``sources``. It reads the run store once per module and the queue
once per job, a few at a time, and is computed by one request at a time: callers
that arrive meanwhile, or within ``OVERVIEW_TTL_SECONDS``, share its result.

Triggering and cancelling are audited like data changes (``run_audited``): a
``requested`` record first, nothing happens if it cannot be written, then
``succeeded`` or ``failed``.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, TypeVar

from naas_abi.apps.nexus.apps.api.app.services.sysadmin.jobs import (
    ACTIVE_STATUSES,
    FAILED_STATUSES,
    LISTED_STATUSES,
    Failures,
    InputValidator,
    InvalidInput,
    JobCatalog,
    JobControl,
    JobDefinition,
    JobNotFound,
    JobPause,
    JobPauses,
    JobQueue,
    JobRun,
    JobRunStore,
    JobsOverview,
    JobView,
    ModuleRuns,
    NotScheduled,
    RunNotCancellable,
    RunNotFound,
    RunsPage,
    RunView,
    StepStore,
    TriggerView,
    WorkflowDetail,
    WorkflowNotFound,
    page_cursor,
)
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.jobs_schedule import (
    describe,
    next_cron,
    next_every,
)
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.port import (
    SourceStatus,
    SourceUnavailable,
)
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.resources import (
    AdminAction,
    AdminAuditLog,
)
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.resources_service import (
    run_audited,
)

RECENT_RUNS = 20
# The triggers a pause suspends: the schedules (an event still starts its runs).
SCHEDULED_KINDS = ("cron", "every")


def _scheduled(definition: JobDefinition) -> bool:
    return any(t.kind in SCHEDULED_KINDS for t in definition.triggers)


# A workflow run's result as the Jobs tab shows it: above this many bytes of JSON
# it is cut to a text preview (the run record keeps all of it).
RESULT_PREVIEW_BYTES = 16 * 1024
# How long a job's kind is remembered: an open run is read every second or so, and
# each read would list every catalog again.
KIND_TTL_SECONDS = 30.0
# Failures read for the notification badge, and how far back by default.
MAX_FAILURES = 200
FAILURES_WINDOW = timedelta(days=1)
# How long an overview answers again: pages poll it, and several admins, tabs and
# workspaces read the same one; a start, a cancel or a pause forgets it at once.
OVERVIEW_TTL_SECONDS = 15.0
# Run-store and queue reads one overview has in flight at once.
OVERVIEW_CONCURRENCY = 8

T = TypeVar("T")


def _parse(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _iso(value: datetime | None) -> str | None:
    return value.astimezone(UTC).isoformat() if value else None


async def _bounded(calls: Iterable[Callable[[], Awaitable[T]]], limit: int) -> list[T]:
    """The results of ``calls``, in their order, with at most ``limit`` running at once."""
    gate = asyncio.Semaphore(limit)

    async def one(call: Callable[[], Awaitable[T]]) -> T:
        async with gate:
            return await call()

    return await asyncio.gather(*(one(c) for c in calls))


class JobsAdminService:
    def __init__(
        self,
        *,
        catalogs: Sequence[JobCatalog | SourceUnavailable],
        runs: JobRunStore | SourceUnavailable,
        control: JobControl | SourceUnavailable,
        queue: JobQueue | SourceUnavailable,
        audit: AdminAuditLog,
        project: str,
        trace_ui_url: str | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        steps: StepStore | SourceUnavailable | None = None,
        validator: InputValidator | None = None,
        overview_ttl: float = OVERVIEW_TTL_SECONDS,
        pauses: JobPauses | SourceUnavailable | None = None,
    ) -> None:
        self._catalogs = list(catalogs)
        self._runs = runs
        self._control = control
        self._queue = queue
        self._audit = audit
        self.project = project
        self._trace_ui_url = trace_ui_url.rstrip("/") if trace_ui_url else None
        self._clock = clock
        self._steps = steps
        self._validator = validator
        self._pauses = pauses
        # (module, job) -> (is a workflow, or None: no catalog lists it; expiry)
        self._kinds: dict[tuple[str, str], tuple[bool | None, float]] = {}
        self._overview_ttl = overview_ttl
        # The overview being computed (with the generation it started in), and the
        # last one with when it expires. A trigger or cancel starts a generation.
        self._overview_task: tuple[int, asyncio.Task[JobsOverview]] | None = None
        self._overview_cache: tuple[float, JobsOverview] | None = None
        self._overview_generation = 0

    # --- definitions ---------------------------------------------------------------------

    async def _definitions(self, sources: dict[str, SourceStatus]) -> list[JobDefinition]:
        found: list[JobDefinition] = []
        for catalog in self._catalogs:
            if isinstance(catalog, SourceUnavailable):
                sources[catalog.source] = SourceStatus(False, catalog.reason)
                continue
            try:
                found.extend(await catalog.list_jobs())
                sources[catalog.source] = SourceStatus(True)
            except SourceUnavailable as exc:
                sources[catalog.source] = SourceStatus(False, exc.reason)
        unique = {d.key: d for d in found}
        return sorted(unique.values(), key=lambda d: (d.module_id, d.name))

    async def definitions(self) -> tuple[list[JobDefinition], dict[str, SourceStatus]]:
        """Every job and workflow, and how each source answered."""
        sources: dict[str, SourceStatus] = {}
        return await self._definitions(sources), sources

    async def _find(self, module_id: str, job: str) -> JobDefinition:
        for definition in await self._definitions({}):
            if definition.module_id == module_id and definition.name == job:
                return definition
        raise JobNotFound(module_id, job)

    async def find_workflow(self, module_id: str, name: str) -> JobDefinition:
        """The workflow ``name`` of ``module_id``; WorkflowNotFound for a plain job."""
        try:
            definition = await self._find(module_id, name)
        except JobNotFound:
            raise WorkflowNotFound(module_id, name) from None
        if not definition.is_workflow:
            raise WorkflowNotFound(module_id, name)
        return definition

    # --- overview ------------------------------------------------------------------------

    def _trigger_views(
        self, definition: JobDefinition, recent: Sequence[JobRun], now: datetime
    ) -> tuple[TriggerView, ...]:
        # When the last scheduled tick fired; runs recorded before ``fired_at``
        # existed only have their start, a close enough anchor for an interval.
        last_scheduled = max(
            (
                fired
                for r in recent
                if r.trigger.kind == "schedule"
                and (fired := _parse(r.fired_at) or _parse(r.started_at)) is not None
            ),
            default=None,
        )
        views = []
        for trigger in definition.triggers:
            if trigger.kind == "cron":
                next_at = next_cron(trigger.spec, trigger.time_zone, now)
            elif trigger.kind == "every":
                next_at = next_every(trigger.spec, last_scheduled, now=now)
            else:
                next_at = None
            views.append(TriggerView(trigger, describe(trigger), _iso(next_at)))
        return tuple(views)

    async def overview(self) -> JobsOverview:
        """Every job with its schedule, recent runs and queue. Concurrent callers
        share one computation; its result answers for ``overview_ttl`` seconds."""
        cached = self._overview_cache
        if cached and cached[0] > time.monotonic():
            return cached[1]
        loop = asyncio.get_running_loop()
        generation = self._overview_generation
        current = self._overview_task
        if (
            current is None
            or current[0] != generation
            or current[1].done()
            or current[1].get_loop() is not loop
        ):
            task = loop.create_task(self._compute_overview(generation))
            # Retrieved here so a failure nobody waits for any more is not logged
            # as never retrieved; the callers still waiting get it.
            task.add_done_callback(lambda t: t.cancelled() or t.exception())
            self._overview_task = (generation, task)
        else:
            task = current[1]
        # Shielded: a caller that goes away (a closed tab) does not cancel the
        # computation the others wait for.
        return await asyncio.shield(task)

    def _forget_overview(self) -> None:
        """After a trigger or cancel: the next overview shows it, and one started
        before is neither joined nor kept."""
        self._overview_generation += 1
        self._overview_cache = None

    async def _compute_overview(self, generation: int) -> JobsOverview:
        sources: dict[str, SourceStatus] = {}
        definitions = await self._definitions(sources)
        now = self._clock()

        recent: dict[str, list[JobRun]] = {d.key: [] for d in definitions}
        skipped: dict[str, JobRun | None] = {d.key: None for d in definitions}
        running: dict[str, int] = {d.key: 0 for d in definitions}
        if isinstance(self._runs, SourceUnavailable):
            sources["runs"] = SourceStatus(False, self._runs.reason)
        else:
            store = self._runs
            by_module: dict[str, list[str]] = {}
            for d in definitions:
                by_module.setdefault(d.module_id, []).append(d.name)

            def read(module_id: str, jobs: list[str]) -> Callable[[], Awaitable[ModuleRuns]]:
                return lambda: store.module_runs(module_id, jobs, recent=RECENT_RUNS)

            try:
                found_runs = await _bounded(
                    (read(m, jobs) for m, jobs in by_module.items()), OVERVIEW_CONCURRENCY
                )
                for module_id, module in zip(by_module, found_runs, strict=True):
                    for name, job_runs in module.jobs.items():
                        key = f"{module_id}/{name}"
                        if key in recent:
                            recent[key] = list(job_runs.recent)
                            skipped[key] = job_runs.last_skipped
                    for r in module.running:
                        key = f"{r.module_id}/{r.job}"
                        if key in running:
                            running[key] += 1
                sources["runs"] = SourceStatus(True)
            except SourceUnavailable as exc:
                sources["runs"] = SourceStatus(False, exc.reason)
                recent = {d.key: [] for d in definitions}
                skipped = {d.key: None for d in definitions}
                running = {d.key: 0 for d in definitions}

        depths: dict[str, tuple[int, int] | None] = {d.key: None for d in definitions}
        if isinstance(self._queue, SourceUnavailable):
            sources["queue"] = SourceStatus(False, self._queue.reason)
        else:
            queue = self._queue

            def read_depth(d: JobDefinition) -> Callable[[], Awaitable[tuple[int, int] | None]]:
                return lambda: queue.depth(d.module_id, d.name)

            try:
                found = await _bounded((read_depth(d) for d in definitions), OVERVIEW_CONCURRENCY)
                depths = {d.key: depth for d, depth in zip(definitions, found, strict=True)}
                sources["queue"] = SourceStatus(True)
            except SourceUnavailable as exc:
                sources["queue"] = SourceStatus(False, exc.reason)

        paused = await self._paused_jobs(definitions, sources)
        views = []
        for definition in definitions:
            runs = recent[definition.key]
            triggers = self._trigger_views(definition, runs, now)
            ticks = [t.next_at for t in triggers if t.next_at]
            depth = depths[definition.key]
            views.append(
                JobView(
                    definition=definition,
                    triggers=triggers,
                    next_at=min(ticks) if ticks else None,
                    queued=depth[0] if depth else None,
                    in_flight=depth[1] if depth else None,
                    running=running[definition.key],
                    last_run=runs[0] if runs else None,
                    recent=tuple(runs),
                    last_skipped=skipped[definition.key],
                    paused=definition.key in paused,
                    pause=paused.get(definition.key),
                )
            )
        overview = JobsOverview(self.project, tuple(views), sources)
        if self._overview_ttl > 0 and generation == self._overview_generation:
            self._overview_cache = (time.monotonic() + self._overview_ttl, overview)
        return overview

    async def _paused_jobs(
        self, definitions: Sequence[JobDefinition], sources: dict[str, SourceStatus]
    ) -> dict[str, JobPause]:
        """The pauses of the jobs whose schedules are paused, by key (none when unknown)."""
        if self._pauses is None:
            return {}
        if isinstance(self._pauses, SourceUnavailable):
            sources["pauses"] = SourceStatus(False, self._pauses.reason)
            return {}
        store = self._pauses
        modules = sorted({d.module_id for d in definitions if _scheduled(d)})

        def read(module_id: str) -> Callable[[], Awaitable[dict[str, JobPause]]]:
            return lambda: store.paused(module_id)

        try:
            found = await _bounded((read(m) for m in modules), OVERVIEW_CONCURRENCY)
        except SourceUnavailable as exc:
            sources["pauses"] = SourceStatus(False, exc.reason)
            return {}
        sources["pauses"] = SourceStatus(True)
        return {
            f"{m}/{job}": pause
            for m, jobs in zip(modules, found, strict=True)
            for job, pause in jobs.items()
        }

    async def set_paused(
        self,
        actor_id: str,
        module_id: str,
        job: str,
        paused: bool,
        *,
        via: Literal["user", "api_key"] = "user",
    ) -> None:
        """Pause or resume a job's schedules (audited first). A paused schedule's ticks
        are recorded SKIPPED by its hosts, never run; a manual trigger still runs.
        ``NotScheduled`` for a job with no Cron or Every trigger."""
        definition = await self._find(module_id, job)
        if not _scheduled(definition):
            raise NotScheduled(module_id, job)
        if self._pauses is None:
            raise SourceUnavailable("pauses", "Pausing schedules is not configured")
        if isinstance(self._pauses, SourceUnavailable):
            raise self._pauses
        store = self._pauses
        action = AdminAction(
            actor_id, "jobs", "pause" if paused else "resume", f"{module_id}/{job}", via=via
        )
        try:
            await run_audited(
                self._audit, action, lambda: store.set_paused(module_id, job, paused, by=actor_id)
            )
        finally:
            self._forget_overview()

    # --- runs ----------------------------------------------------------------------------

    def _store(self) -> JobRunStore:
        if isinstance(self._runs, SourceUnavailable):
            raise self._runs
        return self._runs

    async def runs(
        self,
        *,
        module: str | None = None,
        job: str | None = None,
        statuses: Sequence[str] | None = None,
        trigger_kind: str | None = None,
        before: str | None = None,
        limit: int = 50,
        include_skipped: bool = False,
    ) -> RunsPage:
        """Runs, newest first. Without ``statuses``, runs that had nothing to do
        (SKIPPED) are left out unless ``include_skipped``."""
        store = self._store()
        if not statuses and not include_skipped:
            statuses = list(LISTED_STATUSES)
        if module:
            module_ids = [module]
        else:
            module_ids = sorted({d.module_id for d in await self._definitions({})})
        found = await store.list_runs(
            module_ids,
            job=job,
            statuses=statuses,
            trigger_kind=trigger_kind,
            before=before,
            limit=limit,
        )
        next_cursor = page_cursor(found) if len(found) == limit and found else None
        return RunsPage(tuple(found), next_cursor)

    async def failures(self, *, since: str | None = None) -> Failures:
        """Runs that failed or timed out since ``since`` (default: the last day),
        newest first: what the Jobs tab's notification counts."""
        start = _parse(since) or self._clock() - FAILURES_WINDOW
        store = self._store()
        module_ids = sorted({d.module_id for d in await self._definitions({})})
        found = await store.list_runs(
            module_ids, statuses=list(FAILED_STATUSES), limit=MAX_FAILURES
        )
        recent = tuple(r for r in found if (_parse(r.started_at) or start) >= start)
        capped = len(found) == MAX_FAILURES and len(recent) == len(found)
        return Failures(_iso(start) or "", recent, more=capped)

    async def journal(self, run: JobRun) -> WorkflowDetail:
        """The steps of ``run``'s journal; none when the journal cannot be read
        (the run's own record still answers)."""
        if self._steps is None or isinstance(self._steps, SourceUnavailable):
            return WorkflowDetail()
        try:
            return await self._steps.journal(run.module_id, run.run_id, run.fired_at)
        except SourceUnavailable:
            return WorkflowDetail()

    async def is_workflow_run(self, run: JobRun) -> bool:
        """Whether ``run`` is a workflow's: by its job's definition, else (the module
        is not registered right now) by having a journal."""
        key = (run.module_id, run.job)
        known = self._kinds.get(key)
        if known and known[1] > time.monotonic():
            if known[0] is not None:
                return known[0]
        else:
            for definition in await self._definitions({}):
                if definition.module_id == run.module_id and definition.name == run.job:
                    self._kinds[key] = (
                        definition.is_workflow,
                        time.monotonic() + KIND_TTL_SECONDS,
                    )
                    return definition.is_workflow
        # No catalog lists the job: following such a run does not list them all again
        # on every poll. Its journal decides; a workflow run with no step yet reads as
        # a plain job's until it has one, so only a journal with steps is kept.
        if (await self.journal(run)).steps:
            self._kinds[key] = (True, time.monotonic() + KIND_TTL_SECONDS)
            return True
        self._kinds[key] = (None, time.monotonic() + KIND_TTL_SECONDS)
        return False

    async def run(self, module_id: str, run_id: str, *, preview: bool = True) -> RunView:
        """One run with its trace link and, for a workflow, its steps. With
        ``preview`` a workflow's result over ``RESULT_PREVIEW_BYTES`` is cut."""
        found = await self._store().get_run(module_id, run_id)
        trace_url = (
            f"{self._trace_ui_url}/trace/{found.trace_id}"
            if self._trace_ui_url and found.trace_id
            else None
        )
        if not await self.is_workflow_run(found):
            return RunView(found, trace_url)
        if preview:
            found = replace(found, result=preview_result(found.result))
        return RunView(found, trace_url, await self.journal(found))

    # --- actions (audited) ----------------------------------------------------------------

    def _controller(self) -> JobControl:
        if isinstance(self._control, SourceUnavailable):
            raise self._control
        return self._control

    async def trigger(
        self,
        actor_id: str,
        module_id: str,
        job: str,
        payload: dict[str, Any],
        *,
        via: str = "user",
        idempotency_key: str | None = None,
        workflow_only: bool = False,
    ) -> str:
        """Start a run. ``actor_id`` is the user; ``via`` how they signed in. A
        workflow's payload is checked against its input schema first (InvalidInput,
        nothing audited, nothing sent); ``workflow_only`` refuses a plain job."""
        definition = (
            await self.find_workflow(module_id, job)
            if workflow_only
            else await self._find(module_id, job)
        )
        if definition.is_workflow and definition.input_schema and self._validator:
            # Off the event loop: a schema's pattern can take long to check.
            issues = await asyncio.to_thread(
                self._validator.validate, definition.input_schema, payload
            )
            if issues:
                raise InvalidInput(issues)
        control = self._controller()
        action = AdminAction(actor_id, "jobs", "trigger", f"{module_id}/{job}", via=via)
        try:
            return await run_audited(
                self._audit,
                action,
                lambda: control.trigger(module_id, job, payload, idempotency_key),
            )
        finally:
            self._forget_overview()

    async def cancel(
        self,
        actor_id: str,
        module_id: str,
        run_id: str,
        *,
        via: str = "user",
        workflow_only: bool = False,
    ) -> None:
        found = await self._store().get_run(module_id, run_id)
        if workflow_only and not await self.is_workflow_run(found):
            raise RunNotFound(module_id, run_id)
        if found.status not in ACTIVE_STATUSES:
            raise RunNotCancellable(run_id, found.status)
        control = self._controller()
        action = AdminAction(actor_id, "jobs", "cancel", f"{module_id}/{run_id}", via=via)
        try:
            await run_audited(
                self._audit, action, lambda: control.cancel(module_id, found.job, run_id)
            )
        finally:
            self._forget_overview()


def preview_result(result: Any) -> Any:
    """``result``, or for a large one ``{"truncated": true, "bytes", "preview"}``."""
    if result is None:
        return None
    try:
        text = json.dumps(result, default=str, ensure_ascii=False)
    except (TypeError, ValueError):
        text = str(result)
    encoded = text.encode()
    if len(encoded) <= RESULT_PREVIEW_BYTES:
        return result
    # Cut the bytes the limit counts, not characters; a split character is dropped.
    preview = encoded[:RESULT_PREVIEW_BYTES].decode(errors="ignore")
    return {"truncated": True, "bytes": len(encoded), "preview": preview}
