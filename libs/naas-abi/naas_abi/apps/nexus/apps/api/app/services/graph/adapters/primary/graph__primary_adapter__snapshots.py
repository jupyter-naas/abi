"""Platform Settings › Knowledge graph › Snapshots: the platform admin's routes.

``/api/graph/admin/snapshots`` (``require_superadmin``: ``nexus:ReadSystem`` to
list, ``nexus:ManageSystem`` to take or restore one):

| Route | Answer |
|---|---|
| ``GET ""`` | ``{supported, available, jobs_available, schedule, time_zone, retention, snapshots, runs}`` |
| ``POST ""`` | 202 ``{run_id, job}``: the snapshot job, started now |
| ``POST "/{snapshot_id}/restore"`` | ``{graph}`` or ``{all: true}``, and ``confirm`` equal to the snapshot id: 202 ``{run_id, job}`` |

Taking and restoring a snapshot run as Orchestrations jobs (core
``TripleStoreSnapshotJobs``), never in the request. What can be checked before
anything changes is checked here: the snapshot exists and is complete (404,
409), it holds the graph (404), ``confirm`` (400), and the triple store can
clear one graph (501: an adapter without named graphs raises
``NotImplementedError``). No snapshot service (snapshots disabled, no object
storage) or no job host: 503.
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import User
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
    require_superadmin,
)
from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.secondary.snapshot_jobs_admin import (  # noqa: E501
    get_snapshot_jobs,
)
from naas_abi.apps.nexus.apps.api.app.services.graph.snapshots import (
    RESTORE_JOB,
    SNAPSHOT_JOB,
    SnapshotJobs,
    SnapshotJobsUnavailable,
)
from naas_abi_core.services.triple_store_snapshot.TripleStoreSnapshotPorts import (
    Exceptions as SnapshotErrors,
)
from naas_abi_core.services.triple_store_snapshot.TripleStoreSnapshotPorts import (
    SnapshotSummary,
)
from pydantic import BaseModel, Field

router = APIRouter(prefix="/admin/snapshots")

RECENT_RUNS = 20


class SnapshotRestoreRequest(BaseModel):
    graph: str | None = Field(default=None, min_length=1, max_length=2048)
    all: bool = False
    confirm: str = Field(default="", max_length=64)


def get_snapshot_service() -> Any:
    """The engine's ``TripleStoreSnapshotService``, or ``None`` when it has none."""
    try:
        from naas_abi import ABIModule

        services = ABIModule.get_instance().engine.services
        if services.triple_store_snapshot_available():
            return services.triple_store_snapshot
    except Exception:  # noqa: BLE001 - not loaded (tests, standalone API)
        pass
    return None


def get_snapshot_settings() -> dict[str, Any]:
    """The schedule and retention of ``services.triple_store.snapshots``, shown read only."""
    try:
        from naas_abi import ABIModule

        settings = ABIModule.get_instance().engine.configuration.services.triple_store.snapshots
        return {
            "schedule": settings.schedule,
            "time_zone": settings.time_zone,
            "retention": settings.retention,
        }
    except Exception:  # noqa: BLE001
        return {"schedule": None, "time_zone": None, "retention": None}


def _service(service: Any) -> Any:
    if service is None:
        raise HTTPException(
            status_code=503,
            detail="Snapshots are off: they need object storage and "
            "services.triple_store.snapshots.enabled",
        )
    return service


def _refusal(exc: Exception) -> HTTPException:
    if isinstance(exc, NotImplementedError):
        return HTTPException(status_code=501, detail=str(exc) or "Not supported by this store")
    if isinstance(
        exc,
        (
            SnapshotErrors.SnapshotNotFound,
            SnapshotErrors.InvalidSnapshotId,
            SnapshotErrors.GraphNotInSnapshot,
        ),
    ):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, SnapshotErrors.SnapshotNotComplete):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, SnapshotJobsUnavailable):
        return HTTPException(status_code=503, detail=str(exc))
    return HTTPException(status_code=500, detail="Snapshot request failed")


def _summary(snapshot: SnapshotSummary) -> dict[str, Any]:
    return {
        "id": snapshot.id,
        "status": snapshot.status,
        "created_at": snapshot.created_at,
        "finished_at": snapshot.finished_at,
        "graph_count": snapshot.graph_count,
        "triple_count": snapshot.triple_count,
        "size_bytes": snapshot.size_bytes,
        "error": snapshot.error,
        "graphs": [
            {"iri": g.iri, "triples": g.triples, "size_bytes": g.size_bytes}
            for g in snapshot.graphs
        ],
    }


@router.get("")
async def list_snapshots(
    _admin: User = Depends(require_superadmin),
    service: Any = Depends(get_snapshot_service),
    jobs: SnapshotJobs = Depends(get_snapshot_jobs),
    settings: dict[str, Any] = Depends(get_snapshot_settings),
) -> dict[str, Any]:
    if service is None:
        return {
            "available": False,
            "supported": False,
            "jobs_available": False,
            **settings,
            "snapshots": [],
            "runs": [],
        }
    snapshots = await asyncio.to_thread(service.list_snapshots)
    try:
        runs = await jobs.recent(RECENT_RUNS)
        jobs_available = True
    except SnapshotJobsUnavailable:
        runs, jobs_available = [], False
    return {
        "available": True,
        "supported": service.supported(),
        "jobs_available": jobs_available,
        **settings,
        "snapshots": [_summary(s) for s in snapshots],
        "runs": [
            {
                "run_id": run.run_id,
                "job": run.job,
                "status": run.status,
                "started_at": run.started_at,
                "finished_at": run.finished_at,
                "error": run.error,
                "snapshot_id": (run.payload or {}).get("snapshot_id")
                if isinstance(run.payload, dict)
                else None,
                "graph": (run.payload or {}).get("graph")
                if isinstance(run.payload, dict)
                else None,
            }
            for run in runs
        ],
    }


@router.post("", status_code=202)
async def take_snapshot(
    admin: User = Depends(require_superadmin),
    service: Any = Depends(get_snapshot_service),
    jobs: SnapshotJobs = Depends(get_snapshot_jobs),
) -> dict[str, str]:
    service = _service(service)
    try:
        service.require_supported()
        run_id = await jobs.start(admin.id, SNAPSHOT_JOB, {})
    except (NotImplementedError, SnapshotJobsUnavailable) as exc:
        raise _refusal(exc) from exc
    return {"run_id": run_id, "job": SNAPSHOT_JOB}


@router.post("/{snapshot_id}/restore", status_code=202)
async def restore_snapshot(
    snapshot_id: str,
    body: SnapshotRestoreRequest,
    admin: User = Depends(require_superadmin),
    service: Any = Depends(get_snapshot_service),
    jobs: SnapshotJobs = Depends(get_snapshot_jobs),
) -> dict[str, str]:
    if body.all == (body.graph is not None):
        raise HTTPException(status_code=422, detail="Name one graph, or all: true")
    if body.confirm != snapshot_id:
        raise HTTPException(status_code=400, detail="Type the snapshot id to confirm")
    service = _service(service)
    try:
        await asyncio.to_thread(service.plan_restore, snapshot_id, body.graph)
        payload: dict[str, Any] = {"snapshot_id": snapshot_id, "confirm": body.confirm}
        payload.update({"all": True} if body.all else {"graph": body.graph})
        run_id = await jobs.start(admin.id, RESTORE_JOB, payload)
    except (
        NotImplementedError,
        SnapshotErrors.SnapshotNotFound,
        SnapshotErrors.InvalidSnapshotId,
        SnapshotErrors.GraphNotInSnapshot,
        SnapshotErrors.SnapshotNotComplete,
        SnapshotJobsUnavailable,
    ) as exc:
        raise _refusal(exc) from exc
    return {"run_id": run_id, "job": RESTORE_JOB}
