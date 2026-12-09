"""The work service's kernel job: the schedules' tick.

Not a module: ``Engine.job_owners`` hosts it under ``WORK_JOBS_OWNER`` in NATS mode, when the engine owns the work
service. Its handler is sync and runs in a worker thread, as the engine.

- ``work_schedules`` runs each minute: it fires the due schedules of the due index (``WorkService.tick_schedules``) on
  the work host's own event loop, which owns the schedules' locks, never on the job host's. Only the engine that holds
  the work lease fires; in another, the run ends SKIPPED. The tasks a fire makes belong to each schedule's owner.
- A run is due at the minute its trigger was stored in (``JobContext.fired_at``, the broker's clock): a run that
  starts late, a retry, or a clock behind the broker's names that minute, and a run is never due before it fired.
- ``skip_if_running``: a tick still running when the next one is due makes the next one SKIPPED, with
  ``max_concurrency`` 2 so that the skip has a slot. The tick is safe to repeat anyway: one task per due time.
"""

from __future__ import annotations

import logging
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

log = logging.getLogger(__name__)


def due_minute(fired: datetime) -> datetime:
    """The minute a tick was due at: the minute its trigger was stored in (the trigger fires at second 0). Never a
    later minute, so a run makes no task before its due time: a trigger stored at 08:59:59.9 names 08:59."""
    return fired.astimezone(UTC).replace(second=0, microsecond=0)


def fired_at(ctx: JobContext) -> datetime:
    """When the run's trigger was stored, on the broker's clock (`JobContext.fired_at`); this clock's now when the job
    host does not say (an older SDK, a run without a stream timestamp): a minute that has begun here."""
    stamp = getattr(ctx, "fired_at", "")  # an SDK older than the field
    if stamp:
        try:
            fired = datetime.fromisoformat(stamp)
        except ValueError:
            log.warning("work_schedules: unreadable fired_at %r", stamp)
        else:
            return fired if fired.tzinfo is not None else fired.replace(tzinfo=UTC)
    return datetime.now(UTC)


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
        ticked = self.service.tick_schedules(due_minute(fired_at(ctx)))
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
