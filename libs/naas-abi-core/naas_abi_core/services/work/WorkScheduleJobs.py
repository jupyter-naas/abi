"""The work service's kernel job: the schedules' tick.

Not a module: ``Engine.job_owners`` hosts it under ``WORK_JOBS_OWNER`` in NATS mode, when the engine owns the work
service. Its handler is sync and runs in a worker thread, as the engine.

- ``work_schedules`` runs each minute: it fires the due schedules of the due index (``WorkService.tick_schedules``) on
  the work host's own event loop, which owns the schedules' locks, never on the job host's. Only the engine that holds
  the work lease fires; in another, the run ends SKIPPED. The tasks a fire makes belong to each schedule's owner.
- ``skip_if_running``: a tick still running when the next one is due makes the next one SKIPPED, with
  ``max_concurrency`` 2 so that the skip has a slot. The tick is safe to repeat anyway: one task per due time.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from naas_abi_core.module.jobs import Cron, JobContext, JobsMixin, job

if TYPE_CHECKING:
    from naas_abi_core.services.work.WorkService import WorkService

WORK_JOBS_OWNER = "naas_abi_core.work"
NOT_SERVED = (
    "this engine does not hold the work lease: the one that does fires the schedules"
)
BUSY = "another tick of the schedules still runs"
# A clock this far behind the broker's still names the minute the trigger was due at.
CLOCK_SKEW = timedelta(seconds=5)


def due_minute(now: datetime) -> datetime:
    """The minute a tick was due at: the trigger fires at second 0, so the minute now is in, or the next one on a
    clock a few seconds behind the broker's (`CLOCK_SKEW`). Never a later minute: a run that starts late (a busy host,
    a retry, a run by hand) makes no task before its due time."""
    return (now + CLOCK_SKEW).replace(second=0, microsecond=0)


class WorkScheduleJobs(JobsMixin):
    _sync_jobs = True

    def __init__(self, service: WorkService) -> None:
        self.service = service

    @job(
        "work_schedules",
        triggers=(Cron("0 * * * * *", time_zone="UTC"),),
        timeout=timedelta(minutes=4),
        skip_if_running=True,
        max_concurrency=2,
    )
    def schedules(self, ctx: JobContext) -> dict[str, Any]:
        """Fire the work service's due schedules."""
        ticked = self.service.tick_schedules(due_minute(datetime.now(UTC)))
        if ticked is None:
            ctx.skip(NOT_SERVED)
            return {}
        if ticked.busy:
            ctx.skip(BUSY)
            return {}
        if ticked.fired or ticked.failed or ticked.removed:
            ctx.log(
                f"Fired {ticked.fired} schedules, {ticked.failed} failed, "
                f"{ticked.removed} removed from the due index"
            )
        return {
            "fired": ticked.fired,
            "failed": ticked.failed,
            "removed": ticked.removed,
            "owners_checking": ticked.owners_checking,
        }
