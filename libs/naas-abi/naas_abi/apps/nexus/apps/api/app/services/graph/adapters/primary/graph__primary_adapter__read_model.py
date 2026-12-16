"""The graph read model's routes (#1737), mounted under ``/api/graph``.

| Route | Answer |
|---|---|
| ``GET /terms/search`` | ``{query, results}`` as ``/search``: classes and individuals from the term index, in the graphs the caller reads in the workspace (``graph_uri`` narrows them, ``class_uri`` filters by class). With ``kind`` and no ``q``: those terms A-Z (``offset``, ``limit``), the index only. A graph not indexed yet: the store is searched, as ``/search`` does. |
| ``GET /admin/read-model`` | Platform administrators: ``{kind, jobs_available, job, schedule, status, runs}`` |
| ``POST /admin/read-model/rebuild`` | Platform administrators: ``{full}`` → 202 ``{run_id, job, inline}``: the reconciliation job started, or run in this process when no jobs host runs it (``run_id`` null). 409 when one already runs here. |

The routes call the domain services (``GraphService.search_terms``, the read model's
``status`` and ``rebuild``), never the tables.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
    User,
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
    require_superadmin,
)
from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.primary.graph__primary_adapter__dependencies import (  # noqa: E501
    get_graph_service,
    graph_section_service,
)
from naas_abi.apps.nexus.apps.api.app.services.graph.graph__schema import (
    GraphAccessError,
    GraphQuerySpecError,
)
from naas_abi.apps.nexus.apps.api.app.services.graph.service import GraphService
from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.adapters.secondary.rebuild_jobs_admin import (  # noqa: E501
    get_read_model_jobs,
)
from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.factory import (
    configured_kind,
    get_graph_read_model,
)
from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.jobs import (
    REBUILD_EVERY,
    REBUILD_JOB,
    rebuild_inline,
)
from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.port import (
    IReadModelJobs,
    ReadModelJobsUnavailable,
)
from naas_abi.apps.nexus.apps.api.app.services.graph_read_model.service import (
    GraphReadModelService,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.guards import declares
from pydantic import BaseModel

router = APIRouter()

RECENT_RUNS = 10
READ = [declares("UseFeature"), declares("triple_store:Query")]


class RebuildRequest(BaseModel):
    full: bool = False


@router.get("/terms/search", dependencies=READ)
async def search_terms(
    workspace_id: str = Query(..., description="Workspace ID"),
    q: str = Query(default="", max_length=500),
    class_uri: list[str] = Query(default=[]),
    graph_uri: list[str] = Query(default=[]),
    limit: int = Query(default=30, ge=1, le=100),
    kind: list[str] = Query(default=[], description="class | individual: only those"),
    offset: int = Query(default=0, ge=0, le=100_000),
    current_user: User = Depends(get_current_user_required),
    graph_service: GraphService = Depends(get_graph_service),
) -> dict[str, Any]:
    scoped = await graph_section_service(graph_service, current_user.id, workspace_id)
    try:
        hits = await scoped.search_terms(
            workspace_id, graph_uri, class_uri, q, limit, kinds=kind, offset=offset
        )
    except GraphAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except GraphQuerySpecError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if hits is not None:
        return {"query": q, "results": hits, "source": "index"}
    if not q.strip():
        # A listing needs the index: the store is only searched for a text.
        return {"query": q, "results": [], "source": "unindexed"}
    # Not indexed yet: the store, as /search reads it (it scopes the service itself).
    from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.primary.graph__primary_adapter__FastAPI import (  # noqa: E501
        graph_search,
    )

    found = await graph_search(
        workspace_id=workspace_id,
        q=q,
        class_uri=class_uri,
        graph_uri=graph_uri,
        limit=limit,
        current_user=current_user,
        graph_service=graph_service,
    )
    return {**found.model_dump(), "source": "store"}


@router.get("/admin/read-model")
async def read_model_status(
    _admin: User = Depends(require_superadmin),
    service: GraphReadModelService = Depends(get_graph_read_model),
    jobs: IReadModelJobs = Depends(get_read_model_jobs),
) -> dict[str, Any]:
    try:
        runs = await jobs.recent(RECENT_RUNS)
        jobs_available = True
    except ReadModelJobsUnavailable:
        runs, jobs_available = [], False
    try:
        status = await service.status()
    except Exception as exc:  # noqa: BLE001 - the tables are out: say so
        raise HTTPException(status_code=503, detail="The read model is unavailable") from exc
    return {
        "kind": configured_kind(),
        "jobs_available": jobs_available,
        "job": REBUILD_JOB,
        "schedule": f"every {REBUILD_EVERY}",
        "status": status,
        "runs": [
            {
                "run_id": run.run_id,
                "status": run.status,
                "started_at": run.started_at,
                "finished_at": run.finished_at,
                "error": run.error,
                "full": bool((run.payload or {}).get("full"))
                if isinstance(run.payload, dict)
                else False,
            }
            for run in runs
        ],
    }


@router.post("/admin/read-model/rebuild", status_code=202)
async def rebuild_read_model(
    body: RebuildRequest,
    admin: User = Depends(require_superadmin),
    service: GraphReadModelService = Depends(get_graph_read_model),
    jobs: IReadModelJobs = Depends(get_read_model_jobs),
) -> dict[str, Any]:
    payload = {"full": body.full}
    try:
        run_id = await jobs.start(admin.id, payload)
        return {"run_id": run_id, "job": REBUILD_JOB, "inline": False}
    except ReadModelJobsUnavailable:
        pass
    if not rebuild_inline(service, body.full):
        raise HTTPException(status_code=409, detail="A rebuild is already running")
    return {"run_id": None, "job": REBUILD_JOB, "inline": True}


__all__ = ["router"]
