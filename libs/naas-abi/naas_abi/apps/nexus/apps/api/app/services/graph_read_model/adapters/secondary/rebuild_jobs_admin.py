"""``IReadModelJobs`` over the platform's jobs admin (``sysadmin``), as the snapshot jobs
are started (``graph/adapters/secondary/snapshot_jobs_admin.py``): runs are started and
audited as Platform Settings › Orchestrations starts them."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.jobs import (
    JOBS_OWNER,
    REBUILD_JOB,
)
from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.port import (
    IReadModelJobs,
    ReadModelJobsUnavailable,
)


@dataclass(frozen=True)
class RebuildRun:
    run_id: str
    status: str
    started_at: str | None = None
    finished_at: str | None = None
    error: str = ""
    payload: Any = None
    result: Any = None


class ReadModelJobsAdmin(IReadModelJobs):
    def __init__(self, admin: Any) -> None:
        self.admin = admin

    async def start(self, actor_id: str, payload: dict[str, Any]) -> str:
        from naas_abi.apps.nexus.apps.api.app.services.sysadmin.jobs import JobNotFound
        from naas_abi.apps.nexus.apps.api.app.services.sysadmin.port import SourceUnavailable

        try:
            return await self.admin.trigger(actor_id, JOBS_OWNER, REBUILD_JOB, payload)
        except JobNotFound as exc:
            raise ReadModelJobsUnavailable("The rebuild job is not hosted (NATS jobs)") from exc
        except SourceUnavailable as exc:
            raise ReadModelJobsUnavailable(str(exc)) from exc

    async def recent(self, limit: int) -> list[RebuildRun]:
        from naas_abi.apps.nexus.apps.api.app.services.sysadmin.port import SourceUnavailable

        try:
            page = await self.admin.runs(module=JOBS_OWNER, limit=limit)
        except SourceUnavailable as exc:
            raise ReadModelJobsUnavailable(str(exc)) from exc
        return [
            RebuildRun(
                run_id=run.run_id,
                status=run.status,
                started_at=run.started_at,
                finished_at=run.finished_at,
                error=run.error,
                payload=run.payload,
                result=run.result,
            )
            for run in page.runs
            if run.job == REBUILD_JOB
        ]


class NoJobs(IReadModelJobs):
    """No jobs admin in this process (no engine): every call is unavailable."""

    async def start(self, actor_id: str, payload: dict[str, Any]) -> str:
        raise ReadModelJobsUnavailable("No jobs admin in this process")

    async def recent(self, limit: int) -> list[RebuildRun]:
        raise ReadModelJobsUnavailable("No jobs admin in this process")


def get_read_model_jobs() -> IReadModelJobs:
    """FastAPI dependency: the platform's jobs admin, built on first use."""
    try:
        from naas_abi.apps.nexus.apps.api.app.services.sysadmin.factory import get_jobs_admin

        return ReadModelJobsAdmin(get_jobs_admin())
    except Exception:  # noqa: BLE001 - standalone API, tests: Rebuild runs here
        return NoJobs()


__all__ = ["NoJobs", "ReadModelJobsAdmin", "RebuildRun", "get_read_model_jobs"]
