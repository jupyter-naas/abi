"""The agent session service's kernel jobs.

Not a module: ``Engine.job_owners`` hosts them under
``AGENT_SESSION_JOBS_OWNER`` in NATS mode, when the engine owns the agent
session service and its sandbox policies have a writer. The handler is sync,
runs in a worker thread, as the engine.

- ``sandbox_policy_reconcile`` runs every ``reconcile_seconds`` (engine
  configuration ``services.agent_session.sandbox_policy``): it writes the
  composed policy of each live sandbox whose policy hash is not the composed
  one (a save whose write failed, a sandbox that was down).
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, Any

from naas_abi_core.module.jobs import Every, JobContext, JobDescriptor, JobsMixin

if TYPE_CHECKING:
    from naas_abi_core.services.agent_session.AgentSessionService import (
        AgentSessionService,
    )

AGENT_SESSION_JOBS_OWNER = "naas_abi_core.agent_session"
RECONCILE_JOB = "sandbox_policy_reconcile"


class AgentSessionJobs(JobsMixin):
    _sync_jobs = True

    def __init__(self, service: AgentSessionService, reconcile_seconds: int) -> None:
        self.service = service
        self.declare_job(
            JobDescriptor(
                name=RECONCILE_JOB,
                description=(
                    "Write the sandbox policy of each live sandbox whose policy "
                    "is not the composed one."
                ),
                triggers=(Every(timedelta(seconds=reconcile_seconds)),),
                timeout=timedelta(minutes=10),
            ),
            self.reconcile,
        )

    def reconcile(self, ctx: JobContext) -> dict[str, Any]:
        counts = self.service.reconcile_sandbox_policies()
        if counts["repaired"] or counts["failed"]:
            ctx.log(
                f"Sandbox policies: {counts['repaired']} repaired, "
                f"{counts['failed']} failed, of {counts['checked']}"
            )
        return counts
