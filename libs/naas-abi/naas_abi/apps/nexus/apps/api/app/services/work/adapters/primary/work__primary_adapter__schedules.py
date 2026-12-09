"""Schedules over HTTP: the schedule routes of ``/api/work``.

A schedule is a template for tasks of a project and the times (a 5-field cron
expression in an IANA zone) to make one from it. These routes call the engine's
``Work`` port (``engine.services.work``) for its schedules' operations
(``WorkPorts.WorkSchedules``): in the process that serves the work service, the
service itself; in a client engine, its NATS client. Both have the same interface.
A ``Work`` without the schedules' operations makes every route here a 404, as a
service that is off.

Paths (under ``/api/work``):

* ``/workspaces/{workspace_id}/schedules`` (list) and
  ``/workspaces/{workspace_id}/schedules/preview`` (the next due times of
  ``cron`` in ``timezone``: a read, so a ``GET`` with query parameters;
  ``ListSchedules`` in the workspace, or in ``project_id`` when it is given, so
  that a person with a role on one project only gets a preview there);
* ``/projects/{project_id}/schedules`` (list, create);
* ``/schedules/{schedule_id}`` (read, change, delete), with ``/pause``,
  ``/resume``, ``/run`` (run now), ``/owner`` (hand over), ``/files`` (add) and
  ``/files/{file_id}`` (read, remove).

The rules of the work routes hold (``work__primary_adapter__FastAPI``): off (404)
unless the engine has the service and the caller may use the feature ``work`` in
the workspace; a route that names a project or a schedule reads it first
(``GetProject``, ``GetSchedule``) and checks the workspace the stored object names.
The service checks every action itself, on the stored schedule's project:
``ListSchedules`` and ``GetSchedule`` read (a Viewer); ``CreateSchedule``,
``UpdateSchedule`` (a change, pause, resume, run now, hand over, a file added or
removed) and ``DeleteSchedule`` are admin. A body never names a workspace or an
owner, and names a project only for a move (``project_id``), where the service also
checks ``CreateSchedule`` on that project. The owner of a new schedule is the caller;
a hand over names the new owner, who must work on the project (``work:CreateTask``).

Errors: those of the work routes, and 409 ``BUSY`` with ``task_id`` for a run now
while the task of the last run is open. A 422 ``INVALID`` of a ``cron``, a
``timezone`` or a ``title`` the schedules domain refuses names its ``field``: the
route reads them with the domain's rules (``NativeCron``) before it calls the
service, which reads them again.

Each schedule in an answer carries the caller's actions on it (``allowed``:
``GetSchedule``, ``UpdateSchedule``, ``DeleteSchedule``), so the page shows only the
controls that work, and its owner's name (``owner_name``, as the notes name people:
``work__primary_adapter__people``) with ``owner_is_you``. A write's answer still
succeeds when IAM fails after the write (``allowed`` is then empty).

Each write records one change in the workspace's activity (``work_schedule``, as
``<project id>/<schedule id>`` of the project it is in after the write). A run now
that the board refuses is recorded too (its last run says why), before its 422.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Protocol, cast

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from fastapi.responses import StreamingResponse
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
    User,
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.core.user_content import user_content_headers
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.adapters.primary.coding_environment__primary_adapter__guard import (  # noqa: E501
    KernelRoute,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.guards import declares
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary import (
    work__primary_adapter__allowed as may,
)
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary.work__primary_adapter__FastAPI import (  # noqa: E501
    ERRORS,
    OCTET_STREAM,
    ProjectId,
    WorkspaceId,
    _call,
    _error,
    _file_body,
    _media_type,
    _not_found,
    _pieces,
    _project,
    _require_feature,
    _service,
    _written_allowed,
)
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary.work__primary_adapter__models import (  # noqa: E501
    CRON,
    MAX_ID,
    SHORT,
    ZONE,
    ErrorResponse,
    HandOverRequest,
    NewScheduleRequest,
    ScheduleChangesRequest,
    ScheduleChoiceModel,
    ScheduleFileResponse,
    ScheduleList,
    SchedulePreviewResponse,
    ScheduleResponse,
)
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary.work__primary_adapter__people import (  # noqa: E501
    PeopleNames,
    get_people_names,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.port import WORK_SCHEDULE
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.recorder import (
    record_activity,
)
from naas_abi_core.engine.call_context import call_subject
from naas_abi_core.services.work.schedules.adapters.secondary.native_cron import NativeCron
from naas_abi_core.services.work.schedules.domain.models import InvalidSchedule
from naas_abi_core.services.work.WorkPorts import (
    NewSchedule,
    Schedule,
    ScheduleChanges,
    ScheduleChoice,
    Work,
    WorkSchedules,
)

# The due times a preview gives, at most (the service's ``MAX_PREVIEW``).
MAX_PREVIEW = 20

router = APIRouter(
    dependencies=[Depends(get_current_user_required)], route_class=KernelRoute, responses=ERRORS
)

ScheduleId = Path(ge=1, le=MAX_ID)
FileId = Path(ge=1, le=MAX_ID)

# The schedules domain's own reading of cron expressions and zones: a 422 names its field.
_CRON = NativeCron()
# A time every zone has, to check a zone alone.
_ANY_TIME = "* * * * *"


class ScheduleWork(Work, WorkSchedules, Protocol):
    """The work service with its schedules' operations."""


def _schedules(service: Work = Depends(_service)) -> ScheduleWork:
    """The engine's work service, if it has the schedules' operations, else 404."""
    if not callable(getattr(service, "list_schedules", None)):
        raise _not_found()
    return cast(ScheduleWork, service)


async def _schedule(service: ScheduleWork, user: User, schedule_id: int) -> Schedule:
    """The stored schedule, if the caller sees it and may use the feature in its
    workspace."""
    schedule = await _call(service.get_schedule, schedule_id)
    await _require_feature(user, schedule.workspace_id)
    return schedule


def _invalid(field: str, message: str) -> Exception:
    return _error(422, "INVALID", message, field=field)


def _check_fields(
    *, title: str | None = None, cron: str | None = None, timezone: str | None = None
) -> None:
    """The fields a request gives that the schedules domain refuses, as a 422 on the
    field, before the service is called (it checks them again)."""
    if title is not None and not title.strip():
        raise _invalid("title", "A schedule's title can't be empty.")
    if timezone is not None:
        try:
            _CRON.check(_ANY_TIME, timezone)
        except InvalidSchedule as exc:
            raise _invalid("timezone", str(exc)) from exc
    if cron is not None:
        try:
            _CRON.check(cron, timezone or "UTC")
        except InvalidSchedule as exc:
            raise _invalid("cron", str(exc)) from exc


def _choice(value: ScheduleChoiceModel | None) -> ScheduleChoice | None:
    return None if value is None else ScheduleChoice(value.provider, value.model, value.effort)


async def _changed(schedule: Schedule, action: str, summary: str = "") -> None:
    """One change in the workspace's activity, named in the project the schedule is in."""
    await record_activity(
        schedule.workspace_id,
        action,
        WORK_SCHEDULE,
        f"{schedule.project_id}/{schedule.id}",
        summary,
        label=schedule.title,
    )


async def _refused_run(service: ScheduleWork, before: Schedule) -> None:
    """The activity of a run now that the board refused: its last run, when the run
    recorded one (a 422 for an owner who no longer works on the project records none)."""
    try:
        after = await _call(service.get_schedule, before.id)
    except HTTPException:
        return  # the refusal goes out as it is
    if after.last_run is not None and after.last_run != before.last_run:
        await _changed(after, "run", f"Ran now: {after.last_run.outcome}")


def _stored(service: ScheduleWork, schedule_id: int):
    return lambda: service.get_schedule(schedule_id)


async def _out(
    user: User, people: PeopleNames, found: Sequence[Schedule], *, written: bool = False
) -> list[ScheduleResponse]:
    """The schedules (of one workspace), each with the caller's actions on it and its
    owner's name. ``written``: the answer of a write (a failure of ``allowed`` gives
    ``[]``, never an error)."""
    if not found:
        return []
    workspace_id = found[0].workspace_id

    def decide() -> Any:
        return may.for_schedules(user, workspace_id, [(s.project_id, s.id) for s in found])

    allowed = await _written_allowed("schedule", found[0].id, decide) if written else await decide()
    names = await people(user, workspace_id, [s.owner_id for s in found])
    me = call_subject()
    return [
        ScheduleResponse.model_validate(s).model_copy(
            update={
                "allowed": allowed.get(s.id, []),
                "owner_name": names.get(s.owner_id) if s.owner_id else None,
                "owner_is_you": s.owner_id is not None and s.owner_id == me,
            }
        )
        for s in found
    ]


async def _one(
    user: User, people: PeopleNames, schedule: Schedule, *, written: bool = False
) -> ScheduleResponse:
    (out,) = await _out(user, people, [schedule], written=written)
    return out


# -- lists, a preview and a create ---------------------------------------------------


@router.get(
    "/workspaces/{workspace_id}/schedules",
    response_model=ScheduleList,
    dependencies=[declares("work:ListSchedules")],
)
async def list_workspace_schedules(
    workspace_id: str = WorkspaceId,
    user: User = Depends(get_current_user_required),
    service: ScheduleWork = Depends(_schedules),
    people: PeopleNames = Depends(get_people_names),
) -> ScheduleList:
    """The schedules of the workspace's projects that the caller may list."""
    await _require_feature(user, workspace_id)
    found = await _call(service.list_schedules, workspace_id)
    return ScheduleList(items=await _out(user, people, found))


@router.get(
    "/workspaces/{workspace_id}/schedules/preview",
    response_model=SchedulePreviewResponse,
    dependencies=[declares("work:ListSchedules")],
)
async def preview_schedule(
    workspace_id: str = WorkspaceId,
    cron: str = Query(min_length=1, max_length=CRON, description="A 5-field cron expression"),
    timezone: str = Query(min_length=1, max_length=ZONE, description="An IANA zone"),
    count: int = Query(default=3, ge=1, le=MAX_PREVIEW),
    project_id: int | None = Query(
        default=None,
        ge=1,
        le=MAX_ID,
        description="A project of the workspace: checked on it, not on the workspace",
    ),
    user: User = Depends(get_current_user_required),
    service: ScheduleWork = Depends(_schedules),
) -> SchedulePreviewResponse:
    """The next ``count`` due times of ``cron`` in ``timezone``, from now; a 422 on
    the field says what is wrong with one. With ``project_id``, ``ListSchedules`` is
    checked on that project (404 for one that is not in the workspace)."""
    await _require_feature(user, workspace_id)
    _check_fields(cron=cron, timezone=timezone)
    due = await _call(
        service.preview_schedule, workspace_id, cron, timezone, count, project_id=project_id
    )
    return SchedulePreviewResponse(due=due)


@router.get(
    "/projects/{project_id}/schedules",
    response_model=ScheduleList,
    dependencies=[declares("work:ListSchedules")],
)
async def list_project_schedules(
    project_id: int = ProjectId,
    user: User = Depends(get_current_user_required),
    service: ScheduleWork = Depends(_schedules),
    people: PeopleNames = Depends(get_people_names),
) -> ScheduleList:
    """The project's schedules that the caller may list."""
    project = await _project(service, user, project_id)
    found = await _call(service.list_schedules, project.workspace_id, project_id)
    return ScheduleList(items=await _out(user, people, found))


@router.post(
    "/projects/{project_id}/schedules",
    status_code=201,
    response_model=ScheduleResponse,
    dependencies=[declares("work:CreateSchedule")],
)
async def create_schedule(
    body: NewScheduleRequest,
    project_id: int = ProjectId,
    user: User = Depends(get_current_user_required),
    service: ScheduleWork = Depends(_schedules),
    people: PeopleNames = Depends(get_people_names),
) -> ScheduleResponse:
    """A schedule of the project, whose owner is the caller: each run's task is
    theirs."""
    await _project(service, user, project_id)
    _check_fields(title=body.title, cron=body.cron, timezone=body.timezone)
    new = NewSchedule(
        title=body.title,
        cron=body.cron,
        timezone=body.timezone,
        description=body.description,
        workflow_id=body.workflow_id,
        stage=body.stage,
        links=tuple(body.links),
        target=body.target,
        lands=body.lands,
        new_branch=body.new_branch,
        new_from=body.new_from,
        choice=_choice(body.choice),
        paused=body.paused,
    )
    created = await _call(service.create_schedule, project_id, new)
    await _changed(created, "created", created.title)
    return await _one(user, people, created, written=True)


# -- a schedule ----------------------------------------------------------------------


@router.get(
    "/schedules/{schedule_id}",
    response_model=ScheduleResponse,
    dependencies=[declares("work:GetSchedule")],
)
async def get_schedule(
    schedule_id: int = ScheduleId,
    user: User = Depends(get_current_user_required),
    service: ScheduleWork = Depends(_schedules),
    people: PeopleNames = Depends(get_people_names),
) -> ScheduleResponse:
    """The schedule, its next run, its last run and its files."""
    return await _one(user, people, await _schedule(service, user, schedule_id))


@router.patch(
    "/schedules/{schedule_id}",
    response_model=ScheduleResponse,
    dependencies=[declares("work:UpdateSchedule")],
)
async def update_schedule(
    body: ScheduleChangesRequest,
    schedule_id: int = ScheduleId,
    user: User = Depends(get_current_user_required),
    service: ScheduleWork = Depends(_schedules),
    people: PeopleNames = Depends(get_people_names),
) -> ScheduleResponse:
    """Change the fields the body names, empty those ``clear`` names. ``project_id``
    moves it to another project of its workspace (``CreateSchedule`` there too; its
    owner must work on that project)."""
    stored = await _schedule(service, user, schedule_id)
    _check_fields(title=body.title, cron=body.cron, timezone=body.timezone)
    changes = ScheduleChanges(
        title=body.title,
        description=body.description,
        cron=body.cron,
        timezone=body.timezone,
        project_id=body.project_id,
        workflow_id=body.workflow_id,
        stage=body.stage,
        links=None if body.links is None else tuple(body.links),
        target=body.target,
        lands=body.lands,
        new_branch=body.new_branch,
        new_from=body.new_from,
        choice=_choice(body.choice),
        clear=tuple(body.clear),
    )
    updated = await _call(
        service.update_schedule,
        schedule_id,
        changes,
        body.version,
        stored=_stored(service, schedule_id),
    )
    if updated.project_id != stored.project_id:
        summary = "Moved to another project"
    elif body.title is not None and body.title != stored.title:
        summary = f"Renamed to {updated.title}"
    else:
        summary = "Edited"
    await _changed(updated, "updated", summary)
    return await _one(user, people, updated, written=True)


@router.delete(
    "/schedules/{schedule_id}",
    status_code=204,
    dependencies=[declares("work:DeleteSchedule")],
)
async def delete_schedule(
    schedule_id: int = ScheduleId,
    user: User = Depends(get_current_user_required),
    service: ScheduleWork = Depends(_schedules),
) -> Response:
    """The tasks it made stay."""
    stored = await _schedule(service, user, schedule_id)
    await _call(service.delete_schedule, schedule_id, stored=_stored(service, schedule_id))
    await _changed(stored, "deleted")
    return Response(status_code=204)


@router.post(
    "/schedules/{schedule_id}/pause",
    response_model=ScheduleResponse,
    dependencies=[declares("work:UpdateSchedule")],
)
async def pause_schedule(
    schedule_id: int = ScheduleId,
    user: User = Depends(get_current_user_required),
    service: ScheduleWork = Depends(_schedules),
    people: PeopleNames = Depends(get_people_names),
) -> ScheduleResponse:
    """No run until it is resumed."""
    await _schedule(service, user, schedule_id)
    paused = await _call(service.pause_schedule, schedule_id, stored=_stored(service, schedule_id))
    await _changed(paused, "paused")
    return await _one(user, people, paused, written=True)


@router.post(
    "/schedules/{schedule_id}/resume",
    response_model=ScheduleResponse,
    dependencies=[declares("work:UpdateSchedule")],
)
async def resume_schedule(
    schedule_id: int = ScheduleId,
    user: User = Depends(get_current_user_required),
    service: ScheduleWork = Depends(_schedules),
    people: PeopleNames = Depends(get_people_names),
) -> ScheduleResponse:
    """Its next run is its first due time after now. Refused (422) while its owner
    does not work on its project: hand it over first."""
    await _schedule(service, user, schedule_id)
    resumed = await _call(
        service.resume_schedule, schedule_id, stored=_stored(service, schedule_id)
    )
    await _changed(resumed, "resumed")
    return await _one(user, people, resumed, written=True)


@router.post(
    "/schedules/{schedule_id}/run",
    response_model=ScheduleResponse,
    dependencies=[declares("work:UpdateSchedule")],
    responses={409: {"description": "Changed since it was read, or busy", "model": ErrorResponse}},
)
async def run_schedule(
    schedule_id: int = ScheduleId,
    user: User = Depends(get_current_user_required),
    service: ScheduleWork = Depends(_schedules),
    people: PeopleNames = Depends(get_people_names),
) -> ScheduleResponse:
    """Run now: a task for its owner, under the rules of a due run. A 409 ``BUSY``
    (with ``task_id``) while the task of its last run is open; a 422 when the board
    refuses (the reason is its last run, and the run is in the activity)."""
    before = await _schedule(service, user, schedule_id)
    try:
        ran = await _call(service.run_schedule, schedule_id, stored=_stored(service, schedule_id))
    except HTTPException as refused:
        if refused.status_code == 422:
            await _refused_run(service, before)
        raise
    outcome = ran.last_run.outcome if ran.last_run is not None else ""
    await _changed(ran, "run", f"Ran now: {outcome}" if outcome else "Ran now")
    return await _one(user, people, ran, written=True)


@router.post(
    "/schedules/{schedule_id}/owner",
    response_model=ScheduleResponse,
    dependencies=[declares("work:UpdateSchedule")],
)
async def hand_over_schedule(
    body: HandOverRequest,
    schedule_id: int = ScheduleId,
    user: User = Depends(get_current_user_required),
    service: ScheduleWork = Depends(_schedules),
    people: PeopleNames = Depends(get_people_names),
) -> ScheduleResponse:
    """It, and the tasks its runs make from now on, belong to ``owner_id`` (a
    principal id, as a schedule's ``owner_id`` gives it), who must work on its project
    (422 otherwise)."""
    await _schedule(service, user, schedule_id)
    handed = await _call(
        service.hand_over_schedule,
        schedule_id,
        body.owner_id,
        stored=_stored(service, schedule_id),
    )
    await _changed(handed, "updated", "Handed over")
    return await _one(user, people, handed, written=True)


# -- files ---------------------------------------------------------------------------


@router.post(
    "/schedules/{schedule_id}/files",
    status_code=201,
    response_model=ScheduleFileResponse,
    dependencies=[declares("work:UpdateSchedule")],
    responses={413: {"description": "Over 25 MB", "model": ErrorResponse}},
    openapi_extra={
        "requestBody": {
            "required": True,
            "description": "The file's bytes; its type in Content-Type.",
            "content": {OCTET_STREAM: {"schema": {"type": "string", "format": "binary"}}},
        }
    },
)
async def add_schedule_file(
    request: Request,
    schedule_id: int = ScheduleId,
    name: str = Query(min_length=1, max_length=SHORT, description="The file's name"),
    user: User = Depends(get_current_user_required),
    service: ScheduleWork = Depends(_schedules),
) -> ScheduleFileResponse:
    """A file each run's task gets a copy of: the request's body, up to 25 MB, read as
    it arrives (a larger one is refused before it is all read). A name the schedule
    has already gets a number."""
    stored = await _schedule(service, user, schedule_id)
    # ``UpdateSchedule`` before a byte is read: a caller who may only read the schedule
    # gets a 403, not a 25 MB upload refused at its end. The service and its NATS client
    # both have it; a ``Work`` without it refuses in ``add_schedule_file``.
    check = getattr(service, "check_add_schedule_file", None)
    if check is not None:
        await _call(check, schedule_id)
    data = await _file_body(request)
    added = await _call(
        service.add_schedule_file,
        schedule_id,
        name,
        _media_type(request.headers.get("content-type")),
        data,
        stored=_stored(service, schedule_id),
    )
    await _changed(stored, "updated", f"Added the file {added.name}")
    return ScheduleFileResponse.model_validate(added)


@router.get(
    "/schedules/{schedule_id}/files/{file_id}",
    response_class=StreamingResponse,
    dependencies=[declares("work:GetSchedule")],
    responses={200: {"description": "The file's bytes", "content": {OCTET_STREAM: {}}}},
)
async def read_schedule_file(
    schedule_id: int = ScheduleId,
    file_id: int = FileId,
    user: User = Depends(get_current_user_required),
    service: ScheduleWork = Depends(_schedules),
) -> StreamingResponse:
    """The file's bytes, in pieces. A type a browser could run (markup, SVG, script)
    is a download, and every file is served in a sandbox."""
    await _schedule(service, user, schedule_id)
    content = await _call(service.read_schedule_file, schedule_id, file_id)
    media = _media_type(content.file.content_type)
    headers = user_content_headers(content.file.name, media)
    headers["Content-Length"] = str(len(content.data))
    return StreamingResponse(_pieces(content.data), media_type=media, headers=headers)


@router.delete(
    "/schedules/{schedule_id}/files/{file_id}",
    status_code=204,
    dependencies=[declares("work:UpdateSchedule")],
)
async def remove_schedule_file(
    schedule_id: int = ScheduleId,
    file_id: int = FileId,
    user: User = Depends(get_current_user_required),
    service: ScheduleWork = Depends(_schedules),
) -> Response:
    """The tasks made already keep their copy."""
    stored = await _schedule(service, user, schedule_id)
    removed = await _call(
        service.remove_schedule_file,
        schedule_id,
        file_id,
        stored=_stored(service, schedule_id),
    )
    await _changed(stored, "updated", f"Removed the file {removed.name}")
    return Response(status_code=204)


__all__ = ["router", "MAX_PREVIEW"]
