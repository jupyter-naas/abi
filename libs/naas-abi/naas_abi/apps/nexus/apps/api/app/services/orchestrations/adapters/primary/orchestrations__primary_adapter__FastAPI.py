"""Orchestrations in a workspace over HTTP: /api/workspaces/{workspace_id}/orchestrations.

The same routes and answers as the platform's ``/api/admin/system/jobs`` (Platform
Settings › Orchestrations), so one page serves both, narrowed to what IAM gives the
caller in the workspace, orchestration by orchestration (``access.py``):

- ``GET ""``: the orchestrations the caller holds the start or the every-run action
  on, each with ``type`` (``job``, ``workflow``, ``pipeline``), ``can_run`` and
  ``can_read_runs``; their recent runs without error or trace unless ``can_read_runs``.
- ``GET /runs``: their runs (``module``, ``job``, ``status``, ``trigger``, ``before``,
  ``limit``), likewise.
- ``GET /failures``: their runs that failed since ``since`` (the workspace's
  notification).
- ``GET /runs/{module_id}/{run_id}``: one run, whole for whoever started it here or
  holds the every-run action, ``restricted`` for the others; 404 when the caller sees
  no orchestration it is of.
- ``POST /{module_id}/{job}/trigger``: start it (the start action), recorded as the
  caller's; audited.
- ``POST /runs/{module_id}/{run_id}/cancel``: the start action, and the run is the
  caller's or they read every run; audited.

Open to the users of the workspace (``nexus:GetWorkspace``); each item is IAM's.
"""

from __future__ import annotations

from collections.abc import Awaitable, Iterable
from typing import Any, TypeVar

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
    get_current_user_required,
    is_platform_admin,
)
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__schemas import (  # noqa: E501
    User,
)
from naas_abi.apps.nexus.apps.api.app.services.auth.credentials import API_KEY
from naas_abi.apps.nexus.apps.api.app.services.iam import authz
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import ModuleScope
from naas_abi.apps.nexus.apps.api.app.services.iam.guards import declares, guard
from naas_abi.apps.nexus.apps.api.app.services.orchestrations.access import (
    NO_ACCESS,
    Access,
    restricted,
    scope_of,
)
from naas_abi.apps.nexus.apps.api.app.services.orchestrations.factory import (
    get_orchestrations_service,
)
from naas_abi.apps.nexus.apps.api.app.services.orchestrations.service import run_key
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.adapters.primary.sysadmin__primary_adapter__jobs import (  # noqa: E501
    PauseRequest,
    TriggerRequest,
    invalid_input,
    job_view,
    run_detail,
    run_summary,
)
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.jobs import (
    InvalidInput,
    JobDefinition,
    JobNotFound,
    JobRun,
    NotScheduled,
    RunNotCancellable,
    RunNotFound,
)
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.port import SourceUnavailable
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.resources import AuditUnavailable
from naas_abi_core.services.iam import module_scopes

T = TypeVar("T")

ACTIONS = (
    *(f"module:{module_scopes.USE_ACTION[t]}" for t in module_scopes.RUNNABLE),
    *(f"module:{module_scopes.ALL_RUNS_ACTION[t]}" for t in module_scopes.RUNNABLE),
)

router = APIRouter(
    dependencies=[
        Depends(get_current_user_required),
        guard("GetWorkspace"),
        *(declares(a) for a in ACTIONS),
    ]
)

# What a reader without the every-run action does not see of a run summary.
_HIDDEN = {"error": "", "trace_id": "", "skip_reason": ""}


def _error(status: int, source: str, reason: str) -> HTTPException:
    return HTTPException(status, detail={"source": source, "reason": reason})


async def _call(call: Awaitable[T]) -> T:
    try:
        return await call
    except (JobNotFound, RunNotFound) as exc:
        raise _error(404, "orchestrations", str(exc)) from exc
    except InvalidInput as exc:
        raise invalid_input(exc, "orchestrations") from exc
    except (RunNotCancellable, NotScheduled) as exc:
        raise _error(409, "orchestrations", str(exc)) from exc
    except AuditUnavailable as exc:
        raise _error(503, "audit", f"No change made: {exc.reason}") from exc
    except SourceUnavailable as exc:
        raise _error(503, exc.source, exc.reason) from exc


def _via(request: Request) -> str:
    credential = getattr(request.state, "nexus_credential", None)
    return "api_key" if getattr(credential, "kind", None) == API_KEY else "user"


def _scope(d: JobDefinition) -> ModuleScope:
    return scope_of(d.module_id, d.name, d.kind)


async def _access(
    definitions: Iterable[JobDefinition], user: User, workspace_id: str
) -> dict[str, Access]:
    """What the caller holds on each orchestration in the workspace, by key."""
    found = list(definitions)
    runners = await authz.filter_scopes(found, user=user, workspace=workspace_id, scope_of=_scope)
    readers: list[JobDefinition] = []
    for type_name in module_scopes.RUNNABLE:
        of_type = [d for d in found if _scope(d).type == type_name]
        if of_type:
            readers += await authz.filter_scopes(
                of_type,
                user=user,
                workspace=workspace_id,
                scope_of=_scope,
                action=module_scopes.ALL_RUNS_ACTION[type_name],
            )
    run = {d.key for d in runners}
    read = {d.key for d in readers}
    return {d.key: Access(d.key in run, d.key in read) for d in found}


async def _visible(service: Any, user: User, workspace_id: str) -> tuple[Any, dict[str, Access]]:
    overview = await _call(service.overview())
    access = await _access((v.definition for v in overview.jobs), user, workspace_id)
    return overview, {k: a for k, a in access.items() if a.visible}


def _summary(run: JobRun, access: Access) -> dict[str, Any]:
    found = run_summary(run)
    return found if access.can_read_runs else {**found, **_HIDDEN}


@router.get("")
async def overview(
    workspace_id: str,
    user: User = Depends(get_current_user_required),
    service: Any = Depends(get_orchestrations_service),
) -> Any:
    found, visible = await _visible(service, user, workspace_id)
    # A schedule runs for the whole platform: its platform admins alone pause it.
    platform_admin = await is_platform_admin(user.id)
    jobs = []
    for view in found.jobs:
        access = visible.get(view.definition.key)
        if access is None:
            continue
        shown = job_view(view)
        if not access.can_read_runs:
            shown["last_run"] = _summary(view.last_run, access) if view.last_run else None
            shown["recent"] = [_summary(r, access) for r in view.recent]
            shown["last_skipped"] = (
                _summary(view.last_skipped, access) if view.last_skipped else None
            )
        jobs.append(
            {
                **shown,
                "type": _scope(view.definition).type,
                "can_run": access.can_run,
                "can_read_runs": access.can_read_runs,
                "can_pause": platform_admin
                and any(t.kind in ("cron", "every") for t in view.definition.triggers),
            }
        )
    return {
        "project": found.project,
        "jobs": jobs,
        "sources": {
            name: {"available": s.available, "reason": s.reason}
            for name, s in found.sources.items()
        },
    }


@router.get("/settings", dependencies=[guard("ListWorkflowSettings", literal="-")])
async def settings(
    service: Any = Depends(get_orchestrations_service),
) -> Any:
    """Workspace settings › Orchestrations (its admins, as Settings › Workflows): every
    job, workflow and pipeline the jobs catalogs declare, offered here or not; the page
    keeps those of the modules the workspace offers, each enabled in its offer or not.
    The workflows and pipelines an engine module's agents run as tools alone are
    Settings › Workflows' (they have no run here)."""
    found = await _call(service.definitions())
    return {
        "orchestrations": [
            {
                "type": _scope(d).type,
                "module_id": d.module_id,
                "name": d.name,
                "display_name": d.name,
                "description": d.description,
                "triggers": [t.kind for t in d.triggers],
            }
            for d in sorted(found, key=lambda d: (d.module_id, d.name.lower()))
        ]
    }


@router.get("/runs")
async def runs(
    workspace_id: str,
    module: str | None = None,
    job: str | None = None,
    status: str | None = Query(None, description="Comma-separated statuses"),
    trigger: str | None = None,
    before: str | None = None,
    limit: int = Query(50, ge=1, le=200),
    user: User = Depends(get_current_user_required),
    service: Any = Depends(get_orchestrations_service),
) -> Any:
    _, visible = await _visible(service, user, workspace_id)
    keys = set(visible)
    if module and job:
        keys &= {f"{module}/{job}"}
    statuses = [s.strip().upper() for s in status.split(",") if s.strip()] if status else None
    page = await _call(
        service.runs(
            keys,
            module=module or None,
            job=job or None,
            statuses=statuses,
            trigger_kind=trigger or None,
            before=before or None,
            limit=limit,
        )
    )
    return {
        "runs": [_summary(r, visible.get(run_key(r), NO_ACCESS)) for r in page.runs],
        "next": page.next,
    }


@router.get("/failures")
async def failures(
    workspace_id: str,
    since: str | None = Query(None, description="ISO time; default: the last day"),
    user: User = Depends(get_current_user_required),
    service: Any = Depends(get_orchestrations_service),
) -> Any:
    """The runs of the caller's orchestrations that failed since ``since``."""
    _, visible = await _visible(service, user, workspace_id)
    found = await _call(service.failures(set(visible), since=since or None))
    return {
        "since": found.since,
        "count": found.count,
        "more": found.more,
        "runs": [_summary(r, visible.get(run_key(r), NO_ACCESS)) for r in found.runs],
    }


@router.get("/runs/{module_id}/{run_id}")
async def run(
    workspace_id: str,
    module_id: str,
    run_id: str,
    user: User = Depends(get_current_user_required),
    service: Any = Depends(get_orchestrations_service),
) -> Any:
    _, visible = await _visible(service, user, workspace_id)
    view = await _call(service.require_run(module_id, run_id, set(visible)))
    access = visible[run_key(view.run)]
    detail = run_detail(view)
    if access.can_read_runs or await service.started_by(user.id, workspace_id, view.run):
        return detail
    return restricted(detail)


@router.post("/runs/{module_id}/{run_id}/cancel", status_code=202)
async def cancel(
    workspace_id: str,
    module_id: str,
    run_id: str,
    request: Request,
    user: User = Depends(get_current_user_required),
    service: Any = Depends(get_orchestrations_service),
) -> Any:
    _, visible = await _visible(service, user, workspace_id)
    view = await _call(service.require_run(module_id, run_id, set(visible)))
    access = visible[run_key(view.run)]
    mine = await service.started_by(user.id, workspace_id, view.run)
    if not access.can_run or not (access.can_read_runs or mine):
        raise _error(403, "orchestrations", "You may not cancel this run here")
    await _call(service.cancel(user.id, module_id, run_id, via=_via(request)))
    return {"ok": True}


@router.post("/{module_id}/{job}/pause")
async def pause(
    workspace_id: str,
    module_id: str,
    job: str,
    body: PauseRequest,
    request: Request,
    user: User = Depends(get_current_user_required),
    service: Any = Depends(get_orchestrations_service),
) -> Any:
    """Pause (or resume) an automation's schedules, for the whole platform: its
    platform admins alone (``nexus:ManageSystem``), from a workspace where they see it.
    Audited by the jobs admin."""
    if not await is_platform_admin(user.id):
        raise _error(403, "orchestrations", "Only a platform admin pauses a schedule")
    _, visible = await _visible(service, user, workspace_id)
    if f"{module_id}/{job}" not in visible:
        raise _error(404, "orchestrations", f"No orchestration {module_id}/{job}")
    await _call(service.set_paused(user.id, module_id, job, body.paused, via=_via(request)))
    return {"paused": body.paused}


@router.post("/{module_id}/{job}/trigger", status_code=202)
async def trigger(
    workspace_id: str,
    module_id: str,
    job: str,
    request: Request,
    body: TriggerRequest = Body(default_factory=TriggerRequest),
    user: User = Depends(get_current_user_required),
    service: Any = Depends(get_orchestrations_service),
) -> Any:
    found = await _call(service.overview())
    definition = next(
        (
            v.definition
            for v in found.jobs
            if (v.definition.module_id, v.definition.name) == (module_id, job)
        ),
        None,
    )
    if definition is None:
        raise _error(404, "orchestrations", f"No orchestration {module_id}/{job}")
    await authz.require_scope(_scope(definition), user=user, workspace=workspace_id)
    run_id = await _call(
        service.trigger(user.id, workspace_id, module_id, job, body.payload, via=_via(request))
    )
    return {"run_id": run_id, "key": f"{module_id}/{run_id}"}
