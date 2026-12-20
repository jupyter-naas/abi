"""``SnapshotJobs`` over the platform's jobs admin (``sysadmin``): runs are started
and audited as Platform Settings › Orchestrations starts them."""

from __future__ import annotations

from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.graph.snapshots import (
    JOBS_OWNER,
    RESTORE_JOB,
    SNAPSHOT_JOB,
    SnapshotJobsUnavailable,
    SnapshotRun,
)


class SnapshotJobsAdmin:
    def __init__(self, admin: Any) -> None:
        self.admin = admin

    async def start(self, actor_id: str, job: str, payload: dict[str, Any]) -> str:
        from naas_abi.apps.nexus.apps.api.app.services.sysadmin.jobs import JobNotFound
        from naas_abi.apps.nexus.apps.api.app.services.sysadmin.port import (
            SourceUnavailable,
        )

        try:
            return await self.admin.trigger(actor_id, JOBS_OWNER, job, payload)
        except JobNotFound as exc:
            raise SnapshotJobsUnavailable(
                "The snapshot jobs are not hosted: snapshots need object storage, "
                "services.triple_store.snapshots.enabled and NATS jobs"
            ) from exc
        except SourceUnavailable as exc:
            raise SnapshotJobsUnavailable(str(exc)) from exc

    async def recent(self, limit: int) -> list[SnapshotRun]:
        from naas_abi.apps.nexus.apps.api.app.services.sysadmin.port import (
            SourceUnavailable,
        )

        try:
            page = await self.admin.runs(module=JOBS_OWNER, limit=limit)
        except SourceUnavailable as exc:
            raise SnapshotJobsUnavailable(str(exc)) from exc
        return [
            SnapshotRun(
                run_id=run.run_id,
                job=run.job,
                status=run.status,
                started_at=run.started_at,
                finished_at=run.finished_at,
                error=run.error,
                payload=run.payload,
                result=run.result,
            )
            for run in page.runs
            if run.job in (SNAPSHOT_JOB, RESTORE_JOB)
        ]


def get_snapshot_jobs() -> SnapshotJobsAdmin:
    """FastAPI dependency: the platform's jobs admin, built on first use."""
    from naas_abi.apps.nexus.apps.api.app.services.sysadmin.factory import get_jobs_admin

    return SnapshotJobsAdmin(get_jobs_admin())
