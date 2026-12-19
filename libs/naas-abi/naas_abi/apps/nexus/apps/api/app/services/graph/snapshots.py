"""Triple store snapshots in Platform Settings › Knowledge graph: the port the
routes start runs through.

Taking a snapshot and restoring one take as long as the data, so a route never
runs them: it starts the kernel's Orchestrations jobs (core
``TripleStoreSnapshotJobs``) and answers with the run id. ``SnapshotJobs`` is
what the routes need of the jobs; the adapter over the platform's jobs admin is
``adapters/secondary/snapshot_jobs_admin.py``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from naas_abi_core.services.triple_store_snapshot.TripleStoreSnapshotJobs import (
    RESTORE_JOB,
    SNAPSHOT_JOB,
)
from naas_abi_core.services.triple_store_snapshot.TripleStoreSnapshotJobs import (
    TRIPLE_STORE_SNAPSHOT_JOBS_OWNER as JOBS_OWNER,
)

__all__ = [
    "JOBS_OWNER",
    "RESTORE_JOB",
    "SNAPSHOT_JOB",
    "SnapshotJobs",
    "SnapshotJobsUnavailable",
    "SnapshotRun",
]


class SnapshotJobsUnavailable(Exception):
    """The jobs cannot be started or read (NATS mode off, no job host, the
    snapshot jobs not hosted)."""


@dataclass(frozen=True)
class SnapshotRun:
    run_id: str
    job: str
    status: str
    started_at: str | None = None
    finished_at: str | None = None
    error: str = ""
    payload: Any = None
    result: Any = None


class SnapshotJobs(Protocol):
    async def start(self, actor_id: str, job: str, payload: dict[str, Any]) -> str:
        """Start ``job`` as ``actor_id``; the run id. ``SnapshotJobsUnavailable``."""
        ...

    async def recent(self, limit: int) -> list[SnapshotRun]:
        """The latest runs of both jobs, newest first. ``SnapshotJobsUnavailable``."""
        ...
