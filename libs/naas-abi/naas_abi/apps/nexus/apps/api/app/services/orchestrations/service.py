"""Orchestrations in a workspace: the jobs admin's views, narrowed to what a caller sees.

A thin use-case layer over ``sysadmin``'s ``JobsAdminService`` (its catalogs, run
records, steps, control and audit) and ``workflows``' ``RunOwnersPort`` (who started
which run from which workspace). IAM's decisions are the adapter's: this service is
told which orchestrations the caller sees (``keys``) and answers within them.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Collection, Iterable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.sysadmin.jobs import (
    Failures,
    JobRun,
    JobsOverview,
    RunNotFound,
    RunsPage,
    RunView,
    page_cursor,
)
from naas_abi.apps.nexus.apps.api.app.services.workflows.port import RunOwner, RunOwnersPort

# How many pages of the run feed one answer reads at most to fill a page with the runs
# the caller sees (the feed holds every orchestration's runs, the caller sees some).
MAX_PAGES = 5
# A start's record fires a little after it; a run id the stream reuses names an older run.
CLOCK_SKEW = timedelta(seconds=30)
# How long what a caller sees in a workspace (IAM's answer, orchestration by orchestration)
# is reused: the page, the sidebar and the rail's badge ask it again and again; a grant
# changed meanwhile shows within this time.
ACCESS_TTL_SECONDS = 30.0


def run_key(run: JobRun) -> str:
    return f"{run.module_id}/{run.job}"


def owns(owner: RunOwner, run: JobRun) -> bool:
    """Whether ``owner`` names ``run``: the same orchestration, and not an older start
    under a run id the stream reused (its fire comes after the start, give or take)."""
    if owner.workflow != run.job:
        return False
    started = owner.started_at if owner.started_at.tzinfo else owner.started_at.replace(tzinfo=UTC)
    try:
        fired = datetime.fromisoformat(run.fired_at) if run.fired_at else None
    except ValueError:
        fired = None
    if fired is None:
        return True
    fired = fired if fired.tzinfo else fired.replace(tzinfo=UTC)
    return fired >= started - CLOCK_SKEW


class OrchestrationsService:
    def __init__(
        self,
        jobs: Any,
        owners: RunOwnersPort,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        access_ttl: float = ACCESS_TTL_SECONDS,
    ) -> None:
        self._jobs = jobs
        self._owners = owners
        self._clock = clock
        self._access_ttl = access_ttl
        # (user id, workspace id) -> (expiry, what they see there); see ``remembered``.
        self._access: dict[tuple[str, str], tuple[float, Any]] = {}

    def remembered(self, user_id: str, workspace_id: str) -> Any | None:
        """What ``user_id`` was found to see in ``workspace_id`` within the TTL, or None."""
        found = self._access.get((user_id, workspace_id))
        if found is None or found[0] <= time.monotonic():
            return None
        return found[1]

    def remember(self, user_id: str, workspace_id: str, access: Any) -> None:
        if self._access_ttl <= 0:
            return
        now = time.monotonic()
        # Expired entries go as new ones come: the map stays the size of the callers.
        for key in [k for k, (expiry, _) in self._access.items() if expiry <= now]:
            del self._access[key]
        self._access[(user_id, workspace_id)] = (now + self._access_ttl, access)

    async def overview(self) -> JobsOverview:
        """Every orchestration (the caller's are picked by the adapter)."""
        return await self._jobs.overview()

    async def definitions(self) -> list[Any]:
        """Every orchestration the jobs catalogs declare (no runs read): Settings ›
        Orchestrations lists them, offered by the workspace or not."""
        found, _sources = await self._jobs.definitions()
        return list(found)

    async def runs(
        self,
        keys: Collection[str],
        *,
        module: str | None = None,
        job: str | None = None,
        statuses: Sequence[str] | None = None,
        trigger_kind: str | None = None,
        before: str | None = None,
        limit: int = 50,
        include_skipped: bool = False,
    ) -> RunsPage:
        """The runs of the orchestrations ``keys`` names (``<module>/<job>``), newest
        first: up to ``MAX_PAGES`` pages of the feed are read to fill ``limit``; ``next``
        goes on from the last read."""
        if not keys:
            return RunsPage((), None)
        modules = {k.split("/", 1)[0] for k in keys}
        if module is not None and module not in modules:
            return RunsPage((), None)
        if module is None and len(modules) == 1:
            module = next(iter(modules))
        found: list[JobRun] = []
        cursor = before
        for _ in range(MAX_PAGES):
            page = await self._jobs.runs(
                module=module,
                job=job,
                statuses=statuses,
                trigger_kind=trigger_kind,
                before=cursor,
                limit=limit,
                include_skipped=include_skipped,
            )
            found += [r for r in page.runs if run_key(r) in keys]
            cursor = page.next
            if len(found) >= limit or cursor is None:
                break
        if len(found) > limit:
            found = found[:limit]
            # Cut inside a page: go on from the last start kept (a QUEUED run has none).
            cursor = page_cursor(found) or cursor
        return RunsPage(tuple(found), cursor)

    async def failures(self, keys: Collection[str], *, since: str | None = None) -> Failures:
        """The runs of ``keys`` that failed or timed out since ``since``."""
        found = await self._jobs.failures(since=since)
        return Failures(
            found.since, tuple(r for r in found.runs if run_key(r) in keys), more=found.more
        )

    async def run(self, module_id: str, run_id: str) -> RunView:
        return await self._jobs.run(module_id, run_id)

    async def started_by(self, user_id: str, workspace_id: str, run: JobRun) -> bool:
        """Whether ``run`` is one ``user_id`` started from ``workspace_id`` (not an
        older run under a reused id)."""
        owner = await self._owners.get(run.module_id, run.run_id)
        if owner is None or (owner.user_id, owner.workspace_id) != (user_id, workspace_id):
            return False
        return owns(owner, run)

    async def origins(self, runs: Iterable[JobRun]) -> dict[str, str | None]:
        """The workspace each run was started from, by run key; None for a run nobody
        started from a workspace (a schedule's, an event's, a platform admin's)."""
        found = list(runs)
        owners = await self._owners.get_many({(r.module_id, r.run_id) for r in found})
        origin: dict[str, str | None] = {}
        for run in found:
            owner = owners.get((run.module_id, run.run_id))
            origin[run.key] = owner.workspace_id if owner and owns(owner, run) else None
        return origin

    async def trigger(
        self,
        user_id: str,
        workspace_id: str,
        module_id: str,
        job: str,
        payload: dict[str, Any],
        *,
        via: str = "user",
    ) -> str:
        """Start a run (audited by the jobs admin), recorded as the caller's in the
        workspace: theirs to read whole."""
        started_at = self._clock()
        run_id = await self._jobs.trigger(user_id, module_id, job, payload, via=via)
        await self._owners.record(
            RunOwner(module_id, run_id, job, user_id, workspace_id, started_at)
        )
        return run_id

    async def set_paused(
        self, user_id: str, module_id: str, job: str, paused: bool, *, via: str = "user"
    ) -> None:
        await self._jobs.set_paused(user_id, module_id, job, paused, via=via)

    async def cancel(self, user_id: str, module_id: str, run_id: str, *, via: str = "user") -> None:
        await self._jobs.cancel(user_id, module_id, run_id, via=via)

    async def require_run(self, module_id: str, run_id: str, keys: Collection[str]) -> RunView:
        """The run, when it is one of ``keys``' (else ``RunNotFound``: not there)."""
        view = await self._jobs.run(module_id, run_id)
        if run_key(view.run) not in keys:
            raise RunNotFound(module_id, run_id)
        return view
