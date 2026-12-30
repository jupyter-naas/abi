"""The agent session service's kernel jobs.

Not a module: ``Engine.job_owners`` hosts them under
``AGENT_SESSION_JOBS_OWNER`` in NATS mode, when the engine owns the agent
session service and its sandbox policies have a writer. The handler is sync,
runs in a worker thread, as the engine.

- ``sandbox_policy_reconcile`` runs every ``reconcile_seconds`` (engine
  configuration ``services.agent_session.sandbox_policy``): it writes the
  composed policy of each live sandbox whose policy hash is not the composed
  one (a save whose write failed, a sandbox that was down).

Without NATS there is no job host: the process that serves the agent
sessions runs the same reconcile on a thread of its own
(``InProcessReconcile``, started and stopped with the runner).
"""

from __future__ import annotations

import threading
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from naas_abi_core import logger
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.module.jobs import Every, JobContext, JobDescriptor, JobsMixin

if TYPE_CHECKING:
    from naas_abi_core.services.agent_session.AgentSessionService import (
        AgentSessionService,
    )

AGENT_SESSION_JOBS_OWNER = "naas_abi_core.agent_session"
RECONCILE_JOB = "sandbox_policy_reconcile"


def reconcile_summary(counts: dict[str, int]) -> str:
    """What a reconcile run did, for the log; "" when it changed nothing and
    nothing failed."""
    backend_failed = counts["backend_failed"]
    if not (counts["repaired"] or counts["failed"] or backend_failed):
        return ""
    text = (
        f"{counts['repaired']} repaired, {counts['failed']} failed, "
        f"of {counts['checked']}"
    )
    if backend_failed:
        text += f"; {backend_failed} parts of the sandbox backend not put right"
    return text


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
        summary = reconcile_summary(counts)
        if summary:
            ctx.log(f"Sandbox policies: {summary}")
        return counts


class InProcessReconcile:
    """The reconcile without a job host (an engine without NATS): a daemon
    thread that runs ``reconcile_sandbox_policies`` every ``seconds``, as the
    engine, from ``start`` (the runner's start) to ``stop`` (its stop). A run
    that fails is logged; the next one tries again."""

    def __init__(self, service: AgentSessionService, seconds: float) -> None:
        self.service = service
        self.seconds = seconds
        self.runs = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, name="agent-session-policy-reconcile", daemon=True
        )
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        thread, self._thread = self._thread, None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)

    def _loop(self) -> None:
        while not self._stop.wait(self.seconds):
            try:
                with as_service_account("engine"):
                    counts = self.service.reconcile_sandbox_policies()
                summary = reconcile_summary(counts)
                if summary:
                    logger.info(f"agent_session: sandbox policies: {summary}")
            except Exception as exc:  # noqa: BLE001 - the next run tries again
                logger.warning(
                    f"agent_session: the sandbox policy reconcile failed "
                    f"({type(exc).__name__})"
                )
            self.runs += 1
