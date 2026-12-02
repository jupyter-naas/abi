"""The notification service's kernel jobs.

Not a module: ``Engine.job_owners`` hosts them under
``NOTIFICATION_JOBS_OWNER`` in NATS mode, when the engine owns the
notification service. Handlers are sync, run in a worker thread, as the
engine.

- ``notification_email`` runs each minute: it mails the items whose email is
  due and that are still unread (and still open, for a wait).
- ``notification_cleanup`` runs each day: it removes items read or closed and
  older than the retention period (90 days by default).
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from naas_abi_core.module.jobs import Cron, JobContext, JobsMixin, job
from naas_abi_core.services.notification.NotificationService import (
    NotificationService,
)

NOTIFICATION_JOBS_OWNER = "naas_abi_core.notification"


class NotificationJobs(JobsMixin):
    _sync_jobs = True

    def __init__(self, service: NotificationService) -> None:
        self.service = service

    @job(
        "notification_email",
        triggers=(Cron("0 * * * * *", time_zone="UTC"),),
        timeout=timedelta(minutes=5),
    )
    def email(self, ctx: JobContext) -> dict[str, Any]:
        """Mail the notifications still unread after the delay."""
        sent = self.service.send_due_emails()
        if sent:
            ctx.log(f"Sent {sent} notification emails")
        return {"sent": sent}

    @job(
        "notification_cleanup",
        triggers=(Cron("0 40 3 * * *", time_zone="UTC"),),
        timeout=timedelta(hours=1),
    )
    def cleanup(self, ctx: JobContext) -> dict[str, Any]:
        """Remove old notifications that are read or closed."""
        removed = self.service.remove_old()
        ctx.log(f"Removed {removed} old notifications")
        return {"removed": removed}
