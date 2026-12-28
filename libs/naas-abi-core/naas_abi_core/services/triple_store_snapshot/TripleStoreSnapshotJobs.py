"""Triple store snapshots as engine jobs: a primary adapter of the snapshot service.

Not a module: ``Engine.job_owners`` hosts these jobs under
``TRIPLE_STORE_SNAPSHOT_JOBS_OWNER`` in NATS mode, when the engine has a snapshot
service (``services.triple_store.snapshots.enabled`` with object storage loaded).
Handlers are sync and run in a worker thread, as the engine (kernel owners).

- ``triple_store_snapshot`` runs on the configured schedule (daily by default),
  or when a platform admin asks (Platform Settings › Knowledge graph, Snapshot
  now; or Orchestrations, Run now). It takes a snapshot, then keeps the
  ``retention`` newest complete ones.
- ``triple_store_restore`` has no trigger. Payload:
  ``{"snapshot_id": ..., "graph": <iri>}`` or ``{"snapshot_id": ..., "all": true}``,
  and ``"confirm"`` equal to ``snapshot_id`` (the Nexus route checks it first; the
  job checks again, since Run now sends any payload).
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from naas_abi_core.module.jobs import Cron, JobContext, JobDescriptor, JobsMixin
from naas_abi_core.services.triple_store_snapshot.TripleStoreSnapshotService import (
    TripleStoreSnapshotService,
)

TRIPLE_STORE_SNAPSHOT_JOBS_OWNER = "naas_abi_core.triple_store_snapshots"
SNAPSHOT_JOB = "triple_store_snapshot"
RESTORE_JOB = "triple_store_restore"
DEFAULT_SCHEDULE = "0 0 1 * * *"  # every day at 01:00
DEFAULT_RETENTION = 7
JOB_TIMEOUT = timedelta(hours=6)


class InvalidRestoreRequest(ValueError):
    """A restore payload that names no snapshot, both or neither of a graph and
    ``all``, or whose ``confirm`` is not the snapshot id."""


def restore_target(payload: dict[str, Any]) -> tuple[str, str | None]:
    """``(snapshot_id, graph or None for all)`` of a restore payload."""
    snapshot_id = payload.get("snapshot_id")
    if not isinstance(snapshot_id, str) or not snapshot_id:
        raise InvalidRestoreRequest("snapshot_id is required")
    if payload.get("confirm") != snapshot_id:
        raise InvalidRestoreRequest("confirm must be the snapshot id")
    graph = payload.get("graph")
    everything = payload.get("all") is True
    if everything == bool(graph):
        raise InvalidRestoreRequest("Name one graph, or all: true")
    if graph is not None and not isinstance(graph, str):
        raise InvalidRestoreRequest("graph must be an IRI")
    return snapshot_id, None if everything else graph


class TripleStoreSnapshotJobs(JobsMixin):
    _sync_jobs = True

    def __init__(
        self,
        service: TripleStoreSnapshotService,
        *,
        schedule: str | None = DEFAULT_SCHEDULE,
        time_zone: str = "UTC",
        retention: int = DEFAULT_RETENTION,
    ) -> None:
        self.service = service
        self.retention = retention
        triggers = (Cron(schedule, time_zone=time_zone),) if schedule else ()
        self.declare_job(
            JobDescriptor(
                name=SNAPSHOT_JOB,
                description="Snapshot every named graph to object storage, then apply retention",
                triggers=triggers,
                timeout=JOB_TIMEOUT,
                # A backup keeps trying: a failing one must stay loud, not paused.
                auto_pause=False,
            ),
            self.snapshot,
        )
        self.declare_job(
            JobDescriptor(
                name=RESTORE_JOB,
                description="Restore one graph, or every graph, from a snapshot",
                timeout=JOB_TIMEOUT,
            ),
            self.restore,
        )

    def snapshot(self, ctx: JobContext) -> dict[str, Any]:
        manifest = self.service.take_snapshot(
            progress=ctx.log, cancelled=ctx.cancelled.is_set
        )
        ctx.log(
            f"Snapshot {manifest.id}: {len(manifest.graphs)} graphs, "
            f"{manifest.triple_count} triples, {manifest.size_bytes} bytes"
        )
        deleted = self.service.apply_retention(self.retention)
        if deleted:
            ctx.log(f"Retention (keep {self.retention}): deleted {', '.join(deleted)}")
        return {
            "snapshot_id": manifest.id,
            "graph_count": len(manifest.graphs),
            "triple_count": manifest.triple_count,
            "size_bytes": manifest.size_bytes,
            "deleted": deleted,
        }

    def restore(self, ctx: JobContext) -> dict[str, Any]:
        snapshot_id, graph = restore_target(ctx.payload)
        result = self.service.restore(
            snapshot_id, graph, progress=ctx.log, cancelled=ctx.cancelled.is_set
        )
        return result.to_dict()
