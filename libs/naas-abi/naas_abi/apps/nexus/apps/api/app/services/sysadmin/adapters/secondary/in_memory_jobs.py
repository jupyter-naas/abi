"""In-memory job catalog, run store, control and queue: test doubles for jobs.py."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.sysadmin.jobs import (
    ACTIVE_STATUSES,
    LISTED_STATUSES,
    SKIPPED,
    JobDefinition,
    JobPause,
    JobRecentRuns,
    JobRun,
    ModuleRuns,
    RunNotFound,
    SchemaIssue,
    WorkflowDetail,
)
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.port import SourceUnavailable


def _newest_first(runs: list[JobRun]) -> list[JobRun]:
    return sorted(runs, key=lambda r: r.started_at or "", reverse=True)


class InMemoryJobCatalog:
    def __init__(
        self, jobs: list[JobDefinition], *, source: str = "engine", fail: str = ""
    ) -> None:
        self.jobs = list(jobs)
        self.source = source
        self.fail = fail

    async def list_jobs(self) -> list[JobDefinition]:
        if self.fail:
            raise SourceUnavailable(self.source, self.fail)
        return list(self.jobs)


class InMemoryJobRunStore:
    def __init__(self, runs: list[JobRun] | None = None, *, fail: str = "") -> None:
        self.runs = list(runs or [])
        self.fail = fail

    def _check(self) -> None:
        if self.fail:
            raise SourceUnavailable("runs", self.fail)

    async def list_runs(
        self,
        module_ids: Sequence[str],
        *,
        job: str | None = None,
        statuses: Sequence[str] | None = None,
        trigger_kind: str | None = None,
        before: str | None = None,
        limit: int = 50,
    ) -> list[JobRun]:
        self._check()
        found = [
            r
            for r in self.runs
            if r.module_id in module_ids
            and (job is None or r.job == job)
            and (not statuses or r.status in statuses)
            and (trigger_kind is None or r.trigger.kind == trigger_kind)
            and (before is None or (r.started_at or "") < before)
        ]
        return _newest_first(found)[:limit]

    async def recent(self, module_id: str, job: str, limit: int = 20) -> list[JobRun]:
        return await self.list_runs([module_id], job=job, limit=limit)

    async def running(self, module_id: str) -> list[JobRun]:
        return await self.list_runs([module_id], statuses=list(ACTIVE_STATUSES), limit=1000)

    async def get_run(self, module_id: str, run_id: str) -> JobRun:
        self._check()
        for run in self.runs:
            if run.module_id == module_id and run.run_id == run_id:
                return run
        raise RunNotFound(module_id, run_id)

    async def module_runs(
        self, module_id: str, jobs: Sequence[str], *, recent: int = 20
    ) -> ModuleRuns:
        by_job = {}
        for job in jobs:
            listed = await self.list_runs(
                [module_id], job=job, statuses=list(LISTED_STATUSES), limit=recent
            )
            skipped = await self.list_runs([module_id], job=job, statuses=[SKIPPED], limit=1)
            by_job[job] = JobRecentRuns(tuple(listed), skipped[0] if skipped else None)
        return ModuleRuns(by_job, tuple(await self.running(module_id)))


class InMemoryJobControl:
    def __init__(self, *, fail: str = "", first_sequence: int = 100) -> None:
        self.triggered: list[tuple[str, str, dict[str, Any]]] = []
        self.cancelled: list[tuple[str, str, str]] = []
        # Idempotency keys given to each trigger, in the same order as ``triggered``.
        self.keys: list[str | None] = []
        self.fail = fail
        self._sequence = first_sequence
        self._by_key: dict[tuple[str, str, str], str] = {}

    async def trigger(
        self,
        module_id: str,
        job: str,
        payload: dict[str, Any],
        idempotency_key: str | None = None,
    ) -> str:
        if self.fail:
            raise SourceUnavailable("jobs", self.fail)
        self.triggered.append((module_id, job, payload))
        self.keys.append(idempotency_key)
        if idempotency_key and (module_id, job, idempotency_key) in self._by_key:
            return self._by_key[(module_id, job, idempotency_key)]
        self._sequence += 1
        run_id = f"{job}:{self._sequence}"
        if idempotency_key:
            self._by_key[(module_id, job, idempotency_key)] = run_id
        return run_id

    async def cancel(self, module_id: str, job: str, run_id: str) -> None:
        if self.fail:
            raise SourceUnavailable("jobs", self.fail)
        self.cancelled.append((module_id, job, run_id))


class InMemoryJobQueue:
    def __init__(
        self, depths: dict[tuple[str, str], tuple[int, int]] | None = None, *, fail: str = ""
    ) -> None:
        self.depths = dict(depths or {})
        self.fail = fail

    async def depth(self, module_id: str, job: str) -> tuple[int, int] | None:
        if self.fail:
            raise SourceUnavailable("queue", self.fail)
        return self.depths.get((module_id, job))


class InMemoryStepStore:
    """Steps by (module, run id); ``fired_at`` filtering is the real adapter's."""

    def __init__(
        self, journals: dict[tuple[str, str], WorkflowDetail] | None = None, *, fail: str = ""
    ) -> None:
        self.journals = dict(journals or {})
        self.fail = fail

    async def journal(
        self, module_id: str, run_id: str, fired_at: str | None = None
    ) -> WorkflowDetail:
        if self.fail:
            raise SourceUnavailable("steps", self.fail)
        return self.journals.get((module_id, run_id), WorkflowDetail())


class InMemoryInputValidator:
    """Accepts everything but the payloads it was told to refuse."""

    def __init__(self, refuse: dict[str, list[SchemaIssue]] | None = None) -> None:
        self.refuse = dict(refuse or {})
        self.seen: list[tuple[dict[str, Any], Any]] = []

    def validate(self, schema: dict[str, Any], payload: Any) -> list[SchemaIssue]:
        self.seen.append((schema, payload))
        return list(
            self.refuse.get(str(payload.get("name", "")) if isinstance(payload, dict) else "", [])
        )


class InMemoryJobPauses:
    """Paused schedules, by module: what ``DocumentJobPauses`` keeps in documents."""

    def __init__(
        self,
        paused: dict[str, set[str]] | None = None,
        pauses: dict[tuple[str, str], JobPause] | None = None,
    ) -> None:
        """``pauses``: what a pause says, by (module, job); the others, a person's."""
        self.paused_jobs: dict[str, set[str]] = {k: set(v) for k, v in (paused or {}).items()}
        self.pauses: dict[tuple[str, str], JobPause] = dict(pauses or {})
        for module_id, job in self.pauses:
            self.paused_jobs.setdefault(module_id, set()).add(job)
        self.by: list[tuple[str, str, bool, str]] = []

    async def paused(self, module_id: str) -> dict[str, JobPause]:
        return {
            job: self.pauses.get((module_id, job), JobPause(by="someone"))
            for job in self.paused_jobs.get(module_id, set())
        }

    async def set_paused(self, module_id: str, job: str, paused: bool, *, by: str) -> None:
        jobs = self.paused_jobs.setdefault(module_id, set())
        (jobs.add if paused else jobs.discard)(job)
        if paused:
            self.pauses[(module_id, job)] = JobPause(by=by)
        else:
            self.pauses.pop((module_id, job), None)
        self.by.append((module_id, job, paused, by))
