"""Work over HTTP: ``/api/work``.

The routes of the core ``work`` service (``naas_abi_core.services.work``), for the
board: projects, the board, a task with its notes, files, links, history and runs
(move, archive, approve, start and stop a run), and workflows. They call the
engine's ``Work`` port (``engine.services.work``): in the process that serves the
work service, the service itself; in a client engine, its NATS client. Both have
the same interface, so the routes do not know which one they call.

Paths (under ``/api/work``):

* ``/workspaces/{workspace_id}/projects`` (list, create), ``/projects/{project_id}``
  (read, change, delete) and ``/projects/{project_id}/tasks`` (create a task);
* ``/workspaces/{workspace_id}/board`` (``project_id``, ``stage``, ``archived``,
  ``task_id``);
* ``/tasks/{task_id}`` (read, change, delete), with ``/notes``, ``/files`` (and
  ``/files/{file_id}``), ``/links`` (and ``/links/{other_id}``), ``/history``,
  ``/runs`` (and ``/runs/{run_id}/stop``, ``/runs/{run_id}/events``), ``/move``,
  ``/archive``, ``/unarchive`` and ``/approve``; its landing: ``/landing`` (read),
  ``/land`` (land, retry, or reopen and retry), ``/landing/discard`` and
  ``/pull-request`` (open it again), each a write of ``LandTask``. A move into the
  column that lands, or an approval into it, needs ``LandTask`` too. The right to merge
  into the project's repository (``source_control:Merge``) is the right to land there: a
  403 names it, and ``ApproveStage`` is needed only for a task with no repository or with
  its landing off. Each forge call is the caller's;
* ``/tasks/{task_id}/changes``, ``/tasks/{task_id}/rounds`` and
  ``/tasks/{task_id}/send-back``: a task's changes on the forge and its review
  rounds, ``work__primary_adapter__review``, which ``handlers`` joins to this router;
* ``/workspaces/{workspace_id}/changes``: the board's changes, and the caller's
  coordinators' and Master's, live, as Server-Sent Events
  (``work__primary_adapter__changes``);
* ``/workspaces/{workspace_id}/workflows`` (list, create) and
  ``/workspaces/{workspace_id}/workflows/{workflow_id}`` (read, replace, delete),
  with ``/default``. A workflow's id counts per workspace, so its path names the
  workspace too;
* the schedules (``/workspaces/{workspace_id}/schedules``, ``/projects/{project_id}/schedules``
  and ``/schedules/{schedule_id}``...): ``work__primary_adapter__schedules``, which
  ``handlers`` joins to this router.

Off unless both are true; else every route is a 404, as for an id that does not
exist:

* the engine has the service (``services.work`` is configured);
* the caller may use the feature ``work`` in the workspace (IAM's
  ``nexus:UseFeature``). A route that names a workspace checks it first; a route
  that names a project or a task reads it first (``GetProject``, ``GetTask``) and
  checks the workspace the stored object names.

The service checks every action itself (``work:<Action>``, as ``api`` for the
signed-in user) on the stored resource: a body never names a workspace, a project
or an owner, and a request model refuses a field it does not name (422). An id the
caller may not see (another workspace's) is a 404, a refused action a 403.

Errors: 404 ``Not found``; 403 for a refused action; 409 ``CONFLICT`` with the
stored ``version`` (and a task's ``edits``) for a resource changed since it was
read; 409 ``BUSY`` with ``task_id`` for a schedule's run now while the task of its
last run is open; 422 ``INVALID`` for a request the work rules refuse (and FastAPI's
own 422 for a body of the wrong shape); 413 ``TOO_LARGE`` for a file over 25 MB; 503
``UNAVAILABLE`` with ``Retry-After`` when this process cannot reach the service
now (retriable: nothing was done); 504 ``UNKNOWN`` when the call began and its
result is not known (read the resource before a retry).

Each read of a project, a task or a workflow gives the caller's ``work:`` actions on it
(``allowed``, ``work__primary_adapter__allowed``): the pages hide the writes it does
not name. The board gives them by project; a write's answer gives a task's as null
(keep the ones read last).

The notes and the history name each person (``by_name``) as Nexus names them now, for
the people of the task's workspace; anyone else has a null name
(``work__primary_adapter__people``).

Each write records one change in the workspace's activity (``work_project``,
``work_task`` as ``<project id>/<task id>``, ``work_workflow``); recording never
fails a write.

A run's events (``/runs/{run_id}/events``) are its agent session's while the run had
it (its current stay: ``naas_abi_core.services.work.host.run_events``), as SSE (the
format of ``/api/agent-sessions/{session_id}/stream``). Whoever may read the task
(``GetTask``) reads them: ``Work.run_events`` reads them as the work service's
account (``work``), which may read the sessions under a project. Only the session's
owner prompts it or answers its requests, through the agent session routes; what the
owner does with it after the run ended is not the run's. Every API process serves
them: the one that serves the work service reads them itself, a client engine through
the work service's NATS client (a ``run_events`` stream from the serving engine, which
keeps only the events of the stay).

The service is synchronous: each call runs in a worker thread
(``run_in_threadpool``).
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import AsyncIterator, Callable, Iterable
from typing import Annotated, Any, TypeVar

from fastapi import (
    APIRouter,
    Body,
    Depends,
    Header,
    HTTPException,
    Path,
    Query,
    Request,
    Response,
)
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
    User,
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.core.user_content import user_content_headers
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.adapters.primary import (
    agent_sessions__primary_adapter__streaming as sse,
)
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.adapters.primary.agent_sessions__primary_adapter__FastAPI import (  # noqa: E501
    get_agent_session_service,
)
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.adapters.primary.coding_environment__primary_adapter__guard import (  # noqa: E501
    KernelRoute,
)
from naas_abi.apps.nexus.apps.api.app.services.iam import authz
from naas_abi.apps.nexus.apps.api.app.services.iam.guards import declares
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary import (
    work__primary_adapter__allowed as may,
)
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary import (
    work__primary_adapter__changes as changes,
)
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary.work__primary_adapter__models import (  # noqa: E501
    MAX_ID,
    SHORT,
    ApproveRequest,
    BoardResponse,
    ErrorResponse,
    EventList,
    EventResponse,
    FileList,
    FileResponse,
    KeptSandboxResponse,
    LandingResponse,
    LandRequest,
    LinkList,
    LinkRequest,
    LinkResponse,
    MoveRequest,
    NewProjectRequest,
    NewTaskRequest,
    NewWorkflowRequest,
    NoteList,
    NoteRequest,
    NoteResponse,
    ProjectChangesRequest,
    ProjectList,
    ProjectResponse,
    RecipeOption,
    RunList,
    RunRequest,
    RunResponse,
    SandboxList,
    TakeOverResponse,
    TaskChangesRequest,
    TaskDetailResponse,
    TaskLandingResponse,
    TaskResponse,
    TaskStateResponse,
    WorkflowChangesRequest,
    WorkflowLimits,
    WorkflowList,
    WorkflowOptionsResponse,
    WorkflowResponse,
)
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary.work__primary_adapter__people import (  # noqa: E501
    PeopleNames,
    get_people_names,
    named,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.port import (
    WORK_PROJECT,
    WORK_TASK,
    WORK_WORKFLOW,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.recorder import (
    record_activity,
    settings_summary,
)
from naas_abi_core.engine.call_context import call_subject, current_call_context, inside
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.work.board.domain.files import MAX_FILE_SIZE
from naas_abi_core.services.work.host.composition import profile_names
from naas_abi_core.services.work.sizes import human_size
from naas_abi_core.services.work.workflows.adapters.secondary.agent_session_profiles import (
    choice_of,
)
from naas_abi_core.services.work.workflows.domain.models import Limits
from naas_abi_core.services.work.workflows.domain.recipes import (
    ProfileNames,
    recipe_options,
)
from naas_abi_core.services.work.WorkPorts import (
    MAX_BOARD_TASK_IDS,
    Board,
    NewProject,
    NewTask,
    Project,
    ProjectChanges,
    Task,
    TaskChanges,
    TaskDetail,
    Work,
    WorkBusy,
    WorkConflict,
    Workflow,
    WorkInvalid,
    WorkNotFound,
    WorkRefused,
    WorkUnavailable,
    WorkUnknown,
)
from pydantic import Field

FEATURE = "work"
AGENT_SESSION = "agent_session"
T = TypeVar("T")
logger = logging.getLogger(__name__)

# A file's bytes go back in pieces of this size.
CHUNK = 64 * 1024
# How long a client waits before it calls again after a 503.
RETRY_AFTER_SECONDS = 1
# A file's type as a client sends it: ``type/subtype``, its parameters left out.
_MEDIA_TYPE = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9!#$&^_.+-]{0,126}/[A-Za-z0-9][A-Za-z0-9!#$&^_.+-]{0,126}$"
)
OCTET_STREAM = "application/octet-stream"

# What every 404 says: an id that does not exist, one the caller may not see, a
# feature that is not offered and a service that is off look the same.
NOT_FOUND = "Not found"

ERRORS: dict[int | str, dict[str, Any]] = {
    403: {"description": "The caller may not do this", "model": ErrorResponse},
    404: {"description": "No such resource, or the caller may not see it", "model": ErrorResponse},
    409: {"description": "Changed since it was read", "model": ErrorResponse},
    422: {"description": "The request is refused", "model": ErrorResponse},
    503: {"description": "Unavailable now: retry after Retry-After", "model": ErrorResponse},
    504: {"description": "The result is not known", "model": ErrorResponse},
}

router = APIRouter(
    dependencies=[Depends(get_current_user_required)], route_class=KernelRoute, responses=ERRORS
)

TaskId = Path(ge=1, le=MAX_ID)
ProjectId = Path(ge=1, le=MAX_ID)
WorkflowId = Path(ge=1, le=MAX_ID)
WorkspaceId = Path(min_length=1, max_length=SHORT)


def _not_found() -> HTTPException:
    return HTTPException(status_code=404, detail=NOT_FOUND)


def _error(status: int, code: str, message: str, **extra: Any) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message, **extra})


# -- the service -------------------------------------------------------------------


def get_work_service(request: Request) -> Work | None:
    """The engine's ``work`` service (or its NATS client), or None when it is not
    configured."""
    service = getattr(request.app.state, "work", None)
    if service is not None:
        return service
    try:
        from naas_abi import ABIModule  # noqa: PLC0415

        services = ABIModule.get_instance().engine.services
        service = services.work if services.work_available() else None
    except Exception:
        return None
    if service is not None:
        request.app.state.work = service
    return service


def _service(service: Work | None = Depends(get_work_service)) -> Work:
    if service is None:
        raise _not_found()
    return service


async def _call(
    fn: Callable[..., T],
    *args: Any,
    stored: Callable[[], Any] | None = None,
    edits: bool = False,
    **kwargs: Any,
) -> T:
    """A call of the service in a worker thread, its errors as HTTP. ``stored``
    reads the resource again after a conflict, for its stored version (and a task's
    edit counts, with ``edits``)."""
    try:
        return await run_in_threadpool(fn, *args, **kwargs)
    except WorkNotFound as exc:
        raise _not_found() from exc
    except WorkRefused as exc:
        # A refusal whose reason the work service wrote for the caller: the right it lacks.
        raise _error(403, "REFUSED", str(exc)) from exc
    except PermissionDeniedError as exc:
        raise HTTPException(
            status_code=403, detail="You do not have permission to do this"
        ) from exc
    except WorkInvalid as exc:
        element = {"element": exc.element} if exc.element else {}
        raise _error(422, "INVALID", str(exc), **element) from exc
    except WorkConflict as exc:
        raise await _conflict(exc, stored, edits=edits) from exc
    except WorkBusy as exc:
        extra = {} if exc.task_id is None else {"task_id": exc.task_id}
        raise _error(409, "BUSY", str(exc), **extra) from exc
    except WorkUnavailable as exc:
        raise HTTPException(
            status_code=503,
            detail={"code": "UNAVAILABLE", "message": str(exc)},
            headers={"Retry-After": str(RETRY_AFTER_SECONDS)},
        ) from exc
    except WorkUnknown as exc:
        raise _error(504, "UNKNOWN", str(exc)) from exc


async def _conflict(
    exc: WorkConflict, stored: Callable[[], Any] | None, edits: bool = False
) -> HTTPException:
    """A 409 with the version of the stored resource: the one the service gives with
    the conflict, else read again (``stored``) when the caller may read it. ``edits``:
    read the task again for its edit counts too."""
    extra: dict[str, Any] = {}
    if exc.version is not None:
        extra["version"] = exc.version
    if stored is not None and (edits or exc.version is None):
        try:
            found = await run_in_threadpool(stored)
        except Exception:  # noqa: BLE001 - gone, or not readable: nothing more to give
            found = None
        if found is not None:
            extra.setdefault("version", found.version)
            if edits:
                extra["edits"] = dict(found.edits)
    return _error(409, "CONFLICT", str(exc), **extra)


async def _require_feature(user: User, workspace_id: str) -> None:
    """The caller may use ``work`` in ``workspace_id``, or 404."""
    if not await authz.AUTHZ.allowed("UseFeature", user=user, workspace=workspace_id, id=FEATURE):
        raise _not_found()


async def _project(service: Work, user: User, project_id: int) -> Project:
    """The stored project, if the caller sees it and may use the feature in its
    workspace."""
    project = await _call(service.get_project, project_id)
    await _require_feature(user, project.workspace_id)
    return project


async def _task(service: Work, user: User, task_id: int) -> TaskDetail:
    """The stored task with its page, if the caller sees it and may use the feature in
    its workspace."""
    detail = await _call(service.get_task, task_id)
    await _require_feature(user, detail.task.workspace_id)
    return detail


async def _card(service: Work, user: User, task_id: int) -> Task:
    """The stored task alone, under the same checks: what a change needs before it."""
    detail = await _call(service.get_task, task_id, card_only=True)
    await _require_feature(user, detail.task.workspace_id)
    return detail.task


def _stored_task(service: Work, task_id: int) -> Callable[[], Task]:
    return lambda: service.get_task(task_id, card_only=True).task


async def _task_changed(task: Task, action: str, summary: str = "", *, once: bool = False) -> None:
    await record_activity(
        task.workspace_id,
        action,
        WORK_TASK,
        f"{task.project_id}/{task.id}",
        summary,
        label=task.title,
        once=once,
    )


async def _written_allowed(kind: str, ident: int, decide: Any) -> dict[int, list[str]]:
    """``allowed`` for the answer of a write that is already committed: a failure of IAM
    here must not turn that write into a 5xx (the client would make it again). It is
    logged and gives ``[]``: the page reads the list again after a write."""
    try:
        return await decide()
    except Exception:  # noqa: BLE001 - the write is done; only the hint is lost
        logger.warning(
            "work: no allowed for the answer of a write on %s %s", kind, ident, exc_info=True
        )
        return {}


async def _project_out(user: User, project: Project, *, written: bool = False) -> ProjectResponse:
    """The project, with the caller's actions on it. ``written``: the answer of a write
    (a failure of ``allowed`` gives ``[]``, never an error)."""

    def decide() -> Any:
        return may.for_projects(user, project.workspace_id, [project.id])

    allowed = await _written_allowed("project", project.id, decide) if written else await decide()
    return ProjectResponse.model_validate(project).model_copy(
        update={"allowed": allowed.get(project.id, [])}
    )


async def _workflow_out(
    user: User, workflow: Workflow, *, written: bool = False
) -> WorkflowResponse:
    """The workflow, with the caller's actions on it. ``written``: as ``_project_out``."""

    def decide() -> Any:
        return may.for_workflows(user, workflow.workspace_id, [workflow.id])

    allowed = await _written_allowed("workflow", workflow.id, decide) if written else await decide()
    return WorkflowResponse.model_validate(workflow).model_copy(
        update={"allowed": allowed.get(workflow.id, [])}
    )


async def _repositories(service: Work, workspace_id: str) -> dict[int, str | None]:
    """The repository of each project the caller lists: where its tasks land."""
    return _repository_of(await _call(service.list_projects, workspace_id))


def _repository_of(projects: Iterable[Project]) -> dict[int, str | None]:
    return {project.id: project.repository for project in projects}


async def _tasks_out(
    user: User, workspace_id: str, tasks: Any, service: Work
) -> list[TaskResponse]:
    """The tasks, each with the caller's actions on it (one IAM filter per action)."""
    found = list(tasks)
    allowed = await may.for_tasks(
        user,
        workspace_id,
        [(t.project_id, t.id) for t in found],
        await _repositories(service, workspace_id),
    )
    return [
        TaskResponse.model_validate(t).model_copy(update={"allowed": allowed.get(t.id, [])})
        for t in found
    ]


def _media_type(value: str | None) -> str:
    base = (value or "").split(";", 1)[0].strip().lower()
    return base if _MEDIA_TYPE.match(base) else OCTET_STREAM


async def _file_body(request: Request) -> bytes:
    """The request's body, refused (413) past ``MAX_FILE_SIZE`` before it is all read."""
    too_large = _error(413, "TOO_LARGE", f"A file is at most {human_size(MAX_FILE_SIZE)}.")
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > MAX_FILE_SIZE:
        raise too_large
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_FILE_SIZE:
            raise too_large
        chunks.append(chunk)
    return b"".join(chunks)


async def _pieces(data: bytes) -> AsyncIterator[bytes]:
    for start in range(0, len(data), CHUNK):
        yield data[start : start + CHUNK]


# -- projects ----------------------------------------------------------------------


@router.get(
    "/workspaces/{workspace_id}/projects",
    response_model=ProjectList,
    dependencies=[declares("work:ListProjects")],
)
async def list_projects(
    workspace_id: str = WorkspaceId,
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
) -> ProjectList:
    """The workspace's projects the caller may list."""
    await _require_feature(user, workspace_id)
    found = await _call(service.list_projects, workspace_id)
    allowed = await may.for_projects(user, workspace_id, [p.id for p in found])
    return ProjectList(
        items=[
            ProjectResponse.model_validate(p).model_copy(update={"allowed": allowed.get(p.id, [])})
            for p in found
        ],
        allowed=await may.for_new_project(user, workspace_id),
    )


@router.post(
    "/workspaces/{workspace_id}/projects",
    status_code=201,
    response_model=ProjectResponse,
    dependencies=[declares("work:CreateProject")],
)
async def create_project(
    body: NewProjectRequest,
    workspace_id: str = WorkspaceId,
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
) -> ProjectResponse:
    await _require_feature(user, workspace_id)
    created = await _call(service.create_project, workspace_id, NewProject(**body.model_dump()))
    await record_activity(
        workspace_id, "created", WORK_PROJECT, str(created.id), created.name, label=created.name
    )
    return await _project_out(user, created, written=True)


@router.get(
    "/projects/{project_id}",
    response_model=ProjectResponse,
    dependencies=[declares("work:GetProject")],
)
async def get_project(
    project_id: int = ProjectId,
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
) -> ProjectResponse:
    return await _project_out(user, await _project(service, user, project_id))


@router.patch(
    "/projects/{project_id}",
    response_model=ProjectResponse,
    dependencies=[declares("work:UpdateProject")],
)
async def update_project(
    body: ProjectChangesRequest,
    project_id: int = ProjectId,
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
) -> ProjectResponse:
    """Change the fields the body names."""
    await _project(service, user, project_id)
    updated = await _call(
        service.update_project,
        project_id,
        ProjectChanges(**body.model_dump()),
        stored=lambda: service.get_project(project_id),
    )
    await record_activity(
        updated.workspace_id,
        "updated",
        WORK_PROJECT,
        str(updated.id),
        _project_summary(body),
        label=updated.name,
    )
    return await _project_out(user, updated, written=True)


def _project_summary(body: ProjectChangesRequest) -> str:
    """What a project change did, as its activity's summary: a rename, each field that
    decides where and how its tasks land, and that the texts of its agents changed (never
    the texts)."""
    said = [settings_summary(title=body.name)] if body.name is not None else []
    if body.repository is not None:
        repository = body.repository.strip()
        said.append(
            f"Set its repository to {repository}" if repository else "Cleared its repository"
        )
    if body.default_branch is not None:
        branch = body.default_branch.strip()
        said.append(
            f"Set its default branch to {branch}" if branch else "Cleared its default branch"
        )
    if body.pull_requests is not None:
        said.append(f"Turned pull requests {'on' if body.pull_requests else 'off'}")
    for name, text in (("instructions", body.instructions), ("setup command", body.setup)):
        if text is not None:
            said.append(f"{'Changed' if text.strip() else 'Cleared'} its {name}")
    return "; ".join(said) or settings_summary()


@router.delete(
    "/projects/{project_id}", status_code=204, dependencies=[declares("work:DeleteProject")]
)
async def delete_project(
    project_id: int = ProjectId,
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
) -> Response:
    """Delete a project with no tasks (archived ones included)."""
    project = await _project(service, user, project_id)
    await _call(service.delete_project, project_id)
    await record_activity(
        project.workspace_id, "deleted", WORK_PROJECT, str(project.id), label=project.name
    )
    return Response(status_code=204)


@router.post(
    "/projects/{project_id}/tasks",
    status_code=201,
    response_model=TaskResponse,
    dependencies=[declares("work:CreateTask")],
)
async def create_task(
    body: NewTaskRequest,
    project_id: int = ProjectId,
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
) -> TaskResponse:
    """A task in the project; a repeat of an ``idempotency_key`` gives back its task.

    The ``Work`` port does not say whether the task is new. A keyed create records
    "created" only for a task with no change in the activity yet, so a retry (after a
    504) records nothing again."""
    await _project(service, user, project_id)
    fields = body.model_dump()
    fields["links"] = tuple(fields["links"])
    created = await _call(service.create_task, project_id, NewTask(**fields))
    await _task_changed(created, "created", created.title, once=body.idempotency_key is not None)
    return TaskResponse.model_validate(created)


# -- the board ---------------------------------------------------------------------


@router.get(
    "/workspaces/{workspace_id}/board",
    response_model=BoardResponse,
    dependencies=[declares("work:ListTasks")],
)
async def board(
    workspace_id: str = WorkspaceId,
    project_id: int | None = Query(default=None, ge=1, le=MAX_ID),
    stage: str | None = Query(default=None, min_length=1, max_length=SHORT),
    archived: bool = False,
    task_id: list[Annotated[int, Field(ge=1, le=MAX_ID)]] = Query(
        default=[],
        max_length=MAX_BOARD_TASK_IDS,
        description="Only these tasks, read with their parents and subtasks: not the whole projects",
    ),
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
) -> BoardResponse:
    """The tasks the caller may see: of one project, in one stage, archived ones, or only
    the tasks named (``task_id``, repeated), as the live board reads them after a change."""
    await _require_feature(user, workspace_id)

    def read() -> tuple[Board, dict[int, str | None]]:
        # In one worker thread, one after the other: after a change each open board
        # reads at the same moment, and all calls share 40 worker threads.
        return (
            service.board(workspace_id, project_id, stage, archived, tuple(task_id)),
            _repository_of(service.list_projects(workspace_id)),
        )

    found, repositories = await _call(read)
    projects = {t.project_id for t in found.tasks}
    if project_id is not None:
        projects.add(project_id)
    return BoardResponse(
        tasks=[TaskResponse.model_validate(t) for t in found.tasks],
        allowed=await may.for_project_tasks(user, workspace_id, sorted(projects), repositories),
        states=[TaskStateResponse.model_validate(s) for s in found.states],
        you=call_subject(),
    )


# -- live changes ------------------------------------------------------------------


def get_change_hub(request: Request) -> changes.ChangeHub | None:
    """The hub of this process (``app.state.work_changes`` in tests), or None when it
    is not live (no bus, or stopped)."""
    hub = getattr(request.app.state, "work_changes", None) or changes.HUB
    return hub if hub.live else None


def _unavailable() -> HTTPException:
    return HTTPException(
        status_code=503,
        detail={"code": "UNAVAILABLE", "message": "Live board changes are off here"},
    )


@router.get(
    "/workspaces/{workspace_id}/changes",
    response_class=StreamingResponse,
    dependencies=[declares("work:ListTasks"), Depends(_service)],
    responses={
        200: {
            "description": "The board's changes, as Server-Sent Events",
            "content": {"text/event-stream": {"schema": {"type": "string"}}},
        }
    },
)
async def board_changes(
    workspace_id: str = WorkspaceId,
    user: User = Depends(get_current_user_required),
    hub: changes.ChangeHub | None = Depends(get_change_hub),
) -> StreamingResponse:
    """The changes of the workspace's board that the caller may hear, made through any
    API process, as Server-Sent Events (``work__primary_adapter__changes``). No replay:
    after each connect, read the board again."""
    await _require_feature(user, workspace_id)
    container = await authz.AUTHZ.container_of(workspace_id)
    if container is None:
        raise _not_found()
    if hub is None:
        raise _unavailable()
    # The organisation's partition too: the caller's organisation coordinators and Master.
    organisation, _ = changes.organisation_of(workspace_id, container)
    try:
        listener = hub.open(workspace_id, str(user.id), organisation=organisation)
    except changes.StreamsFull as full:
        raise HTTPException(
            status_code=429 if full.user else 503,
            detail={"code": "CAPACITY", "message": str(full)},
        ) from full
    if listener is None:
        raise _unavailable()

    async def feature() -> bool:
        return await authz.AUTHZ.allowed(
            "UseFeature", user=user, workspace=workspace_id, id=FEATURE
        )

    # The checks run in the call's own context, as the work service checks each read of
    # the routes: its subject is the IAM principal that a coordinator's key names.
    rights = changes.StreamRights(
        current_call_context(),
        container,
        feature,
        workspace=workspace_id,
        person=call_subject(),
        check_seconds=hub.check_seconds,
    )
    body = changes.ChangeStream(hub, listener, rights)
    return StreamingResponse(
        body.events(), media_type="text/event-stream", headers=changes.SSE_HEADERS
    )


# -- a task ------------------------------------------------------------------------


@router.get(
    "/tasks/{task_id}", response_model=TaskDetailResponse, dependencies=[declares("work:GetTask")]
)
async def get_task(
    task_id: int = TaskId,
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
    people: PeopleNames = Depends(get_people_names),
) -> TaskDetailResponse:
    """The task panel: the task, its notes, files, links, history and runs; each person
    of the notes and the history named (``work__primary_adapter__people``)."""
    detail = await _task(service, user, task_id)
    found = TaskDetailResponse.model_validate(detail)
    workspace_id = detail.task.workspace_id
    (task,) = await _tasks_out(user, workspace_id, [detail.task], service)
    ids = [n.by_id for n in found.notes] + [e.by_id for e in found.history]
    names = await people(user, workspace_id, ids)
    return found.model_copy(
        update={
            "task": task,
            "notes": named(found.notes, names),
            "history": named(found.history, names),
            "you": call_subject(),
        }
    )


@router.patch(
    "/tasks/{task_id}", response_model=TaskResponse, dependencies=[declares("work:UpdateTask")]
)
async def update_task(
    body: TaskChangesRequest,
    task_id: int = TaskId,
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
) -> TaskResponse:
    """Change the fields the body names."""
    await _card(service, user, task_id)
    fields = body.model_dump()
    if fields["links"] is not None:
        fields["links"] = tuple(fields["links"])
    updated = await _call(
        service.update_task,
        task_id,
        TaskChanges(**fields),
        stored=_stored_task(service, task_id),
        edits=True,
    )
    await _task_changed(updated, "updated", "Edited")
    return TaskResponse.model_validate(updated)


@router.delete("/tasks/{task_id}", status_code=204, dependencies=[declares("work:DeleteTask")])
async def delete_task(
    task_id: int = TaskId,
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
) -> Response:
    stored = await _card(service, user, task_id)
    await _call(service.delete_task, task_id, stored=_stored_task(service, task_id))
    await _task_changed(stored, "deleted")
    return Response(status_code=204)


@router.post(
    "/tasks/{task_id}/move", response_model=TaskResponse, dependencies=[declares("work:MoveTask")]
)
async def move_task(
    body: MoveRequest,
    task_id: int = TaskId,
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
) -> TaskResponse:
    """To ``stage``, in front of ``before``. A move that approves a stage (over an
    edge that waits for you, after the work started) needs ``ApproveStage`` too. A move that
    lands the task needs the right to merge into its repository instead: it is the approval."""
    await _card(service, user, task_id)
    moved = await _call(
        service.move_task, task_id, body.stage, body.before, stored=_stored_task(service, task_id)
    )
    await _task_changed(moved, "updated", f"Moved to {moved.stage}")
    return TaskResponse.model_validate(moved)


@router.post(
    "/tasks/{task_id}/approve",
    response_model=TaskResponse,
    dependencies=[declares("work:ApproveStage")],
)
async def approve_stage(
    task_id: int = TaskId,
    body: ApproveRequest | None = Body(default=None),
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
) -> TaskResponse:
    """Over the edge of the task's column that waits for you: to ``stage``, or the
    only one. An approval that lands the task needs ``MoveTask`` and the right to merge into
    its repository, not ``ApproveStage``."""
    await _card(service, user, task_id)
    stage = body.stage if body is not None else None
    moved = await _call(
        service.approve_stage, task_id, stage, stored=_stored_task(service, task_id)
    )
    await _task_changed(moved, "updated", f"Approved, moved to {moved.stage}")
    return TaskResponse.model_validate(moved)


@router.post(
    "/tasks/{task_id}/archive",
    response_model=TaskResponse,
    dependencies=[declares("work:ArchiveTask")],
)
async def archive_task(
    task_id: int = TaskId,
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
) -> TaskResponse:
    await _card(service, user, task_id)
    done = await _call(service.archive_task, task_id, stored=_stored_task(service, task_id))
    await _task_changed(done, "updated", settings_summary(archived=True))
    return TaskResponse.model_validate(done)


@router.post(
    "/tasks/{task_id}/unarchive",
    response_model=TaskResponse,
    dependencies=[declares("work:ArchiveTask")],
)
async def unarchive_task(
    task_id: int = TaskId,
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
) -> TaskResponse:
    await _card(service, user, task_id)
    done = await _call(service.unarchive_task, task_id, stored=_stored_task(service, task_id))
    await _task_changed(done, "updated", settings_summary(archived=False))
    return TaskResponse.model_validate(done)


# notes


@router.get(
    "/tasks/{task_id}/notes", response_model=NoteList, dependencies=[declares("work:GetTask")]
)
async def list_notes(
    task_id: int = TaskId,
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
    people: PeopleNames = Depends(get_people_names),
) -> NoteList:
    detail = await _task(service, user, task_id)
    notes = [NoteResponse.model_validate(n) for n in detail.notes]
    names = await people(user, detail.task.workspace_id, [n.by_id for n in notes])
    return NoteList(items=named(notes, names))


@router.post(
    "/tasks/{task_id}/notes",
    status_code=201,
    response_model=NoteResponse,
    dependencies=[declares("work:AddNote")],
)
async def add_note(
    body: NoteRequest,
    task_id: int = TaskId,
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
    people: PeopleNames = Depends(get_people_names),
) -> NoteResponse:
    stored = await _card(service, user, task_id)
    note = await _call(service.add_note, task_id, body.body)
    await _task_changed(stored, "updated", "Added a note")
    found = NoteResponse.model_validate(note)
    names = await people(user, stored.workspace_id, [found.by_id])
    (found,) = named([found], names)
    return found


# files


@router.get(
    "/tasks/{task_id}/files", response_model=FileList, dependencies=[declares("work:GetTask")]
)
async def list_files(
    task_id: int = TaskId,
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
) -> FileList:
    detail = await _task(service, user, task_id)
    return FileList(items=[FileResponse.model_validate(f) for f in detail.files])


@router.post(
    "/tasks/{task_id}/files",
    status_code=201,
    response_model=FileResponse,
    dependencies=[declares("work:AddFile")],
    responses={413: {"description": "Over 25 MB", "model": ErrorResponse}},
    openapi_extra={
        "requestBody": {
            "required": True,
            "description": "The file's bytes; its type in Content-Type.",
            "content": {
                "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}
            },
        }
    },
)
async def add_file(
    request: Request,
    task_id: int = TaskId,
    name: str = Query(min_length=1, max_length=SHORT, description="The file's name"),
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
) -> FileResponse:
    """Add a file to the task: the request's body, up to 25 MB, read as it arrives (a
    larger one is refused before it is all read). A name the task has already gets
    a number."""
    stored = await _card(service, user, task_id)
    # ``AddFile`` before a byte is read: a caller who may only read the task gets a 403,
    # not a 25 MB upload refused at its end. A ``Work`` without this check (the NATS
    # client) refuses in ``add_file``.
    check = getattr(service, "check_add_file", None)
    if check is not None:
        await _call(check, task_id)
    data = await _file_body(request)
    added = await _call(
        service.add_file, task_id, name, _media_type(request.headers.get("content-type")), data
    )
    await _task_changed(stored, "updated", f"Added the file {added.name}")
    return FileResponse.model_validate(added)


@router.get(
    "/tasks/{task_id}/files/{file_id}",
    response_class=StreamingResponse,
    dependencies=[declares("work:GetTask")],
    responses={200: {"description": "The file's bytes", "content": {OCTET_STREAM: {}}}},
)
async def read_file(
    task_id: int = TaskId,
    file_id: int = Path(ge=1, le=MAX_ID),
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
) -> StreamingResponse:
    """The file's bytes, in pieces. A type a browser could run (markup, SVG, script)
    is a download, and every file is served in a sandbox."""
    await _card(service, user, task_id)
    content = await _call(service.read_file, task_id, file_id)
    media = _media_type(content.file.content_type)
    headers = user_content_headers(content.file.name, media)
    headers["Content-Length"] = str(len(content.data))
    return StreamingResponse(_pieces(content.data), media_type=media, headers=headers)


@router.delete(
    "/tasks/{task_id}/files/{file_id}",
    response_model=FileResponse,
    dependencies=[declares("work:AddFile")],
)
async def remove_file(
    task_id: int = TaskId,
    file_id: int = Path(ge=1, le=MAX_ID),
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
) -> FileResponse:
    """Remove a file of the task (``AddFile``): the answer is the file removed. A file
    of another task is not found."""
    stored = await _card(service, user, task_id)
    removed = await _call(service.remove_file, task_id, file_id)
    await _task_changed(stored, "updated", f"Removed the file {removed.name}")
    return FileResponse.model_validate(removed)


# links


@router.get(
    "/tasks/{task_id}/links", response_model=LinkList, dependencies=[declares("work:GetTask")]
)
async def list_links(
    task_id: int = TaskId,
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
) -> LinkList:
    """The tasks it comes after; one the caller may not see has no title."""
    detail = await _task(service, user, task_id)
    return LinkList(items=[LinkResponse.model_validate(link) for link in detail.links])


@router.post(
    "/tasks/{task_id}/links",
    status_code=201,
    response_model=LinkResponse,
    dependencies=[declares("work:LinkTasks")],
)
async def link_tasks(
    body: LinkRequest,
    task_id: int = TaskId,
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
) -> LinkResponse:
    """The task comes after ``other_id``, which the caller must see."""
    stored = await _card(service, user, task_id)
    link = await _call(service.link_tasks, task_id, body.other_id, body.kind)
    await _task_changed(stored, "updated", f"Linked after #{body.other_id}")
    return LinkResponse.model_validate(link)


@router.delete(
    "/tasks/{task_id}/links/{other_id}",
    status_code=204,
    dependencies=[declares("work:LinkTasks")],
)
async def unlink_tasks(
    task_id: int = TaskId,
    other_id: int = Path(ge=1, le=MAX_ID),
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
) -> Response:
    stored = await _card(service, user, task_id)
    await _call(service.unlink_tasks, task_id, other_id)
    await _task_changed(stored, "updated", f"Removed the link to #{other_id}")
    return Response(status_code=204)


# history


@router.get(
    "/tasks/{task_id}/history", response_model=EventList, dependencies=[declares("work:GetTask")]
)
async def history(
    task_id: int = TaskId,
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
    people: PeopleNames = Depends(get_people_names),
) -> EventList:
    detail = await _task(service, user, task_id)
    events = [EventResponse.model_validate(e) for e in detail.history]
    names = await people(user, detail.task.workspace_id, [e.by_id for e in events])
    return EventList(items=named(events, names))


# runs


@router.get(
    "/tasks/{task_id}/runs", response_model=RunList, dependencies=[declares("work:GetTask")]
)
async def list_runs(
    task_id: int = TaskId,
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
) -> RunList:
    """The agent sessions of the task's stages."""
    detail = await _task(service, user, task_id)
    return RunList(items=[RunResponse.model_validate(r) for r in detail.runs])


@router.post(
    "/tasks/{task_id}/runs",
    status_code=201,
    response_model=RunResponse,
    dependencies=[declares("work:StartRun")],
)
async def start_run(
    body: RunRequest,
    task_id: int = TaskId,
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
) -> RunResponse:
    """Start ``agent`` on the task. An agent of a later column moves the task there:
    a move that approves a stage needs ``ApproveStage`` too."""
    stored = await _card(service, user, task_id)
    run = await _call(service.start_run, task_id, body.agent, stored=_stored_task(service, task_id))
    await _task_changed(stored, "run", f"Started {run.agent}")
    return RunResponse.model_validate(run)


@router.post(
    "/tasks/{task_id}/runs/{run_id}/stop",
    response_model=RunResponse,
    dependencies=[declares("work:StopRun")],
)
async def stop_run(
    task_id: int = TaskId,
    run_id: str = Path(min_length=1, max_length=SHORT),
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
) -> RunResponse:
    stored = await _card(service, user, task_id)
    run = await _call(service.stop_run, task_id, run_id)
    await _task_changed(stored, "updated", f"Stopped the run of {run.agent}")
    return RunResponse.model_validate(run)


# landing


@router.get(
    "/tasks/{task_id}/landing",
    response_model=TaskLandingResponse,
    dependencies=[declares("work:GetTask")],
)
async def get_landing(
    task_id: int = TaskId,
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
) -> TaskLandingResponse:
    """The task's landing and its pull request (each null when it has none). The change
    stream sends ``task_landings`` and ``pull_requests`` when they change."""
    await _card(service, user, task_id)
    return TaskLandingResponse.model_validate(await _call(service.get_landing, task_id))


@router.post(
    "/tasks/{task_id}/land",
    response_model=LandingResponse,
    dependencies=[declares("work:LandTask")],
)
async def land_task(
    body: LandRequest | None = None,
    task_id: int = TaskId,
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
) -> LandingResponse:
    """Land the task now, or retry its landing. It needs ``source_control:Merge`` on
    the project's repository: each forge call is the caller's. It goes on in the
    background: read ``/landing``. ``reopen``: Reopen and retry."""
    reopen = body.reopen if body is not None else False
    stored = await _card(service, user, task_id)
    landing = await _call(service.land_task, task_id, reopen)
    await _task_changed(
        stored, "run", "Reopened its pull request and landed it" if reopen else "Landed it"
    )
    return LandingResponse.model_validate(landing)


@router.post(
    "/tasks/{task_id}/landing/discard",
    response_model=LandingResponse,
    dependencies=[declares("work:LandTask")],
)
async def discard_landing(
    task_id: int = TaskId,
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
) -> LandingResponse:
    """Throw away the work of a task whose landing is off: its branch, and its pull
    request is closed."""
    stored = await _card(service, user, task_id)
    landing = await _call(service.discard_landing, task_id)
    await _task_changed(stored, "updated", "Discarded its work")
    return LandingResponse.model_validate(landing)


@router.post(
    "/tasks/{task_id}/pull-request",
    response_model=TaskLandingResponse,
    dependencies=[declares("work:LandTask")],
)
async def open_pull_request(
    task_id: int = TaskId,
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
) -> TaskLandingResponse:
    """Open, or update, the task's pull request again, as the caller."""
    stored = await _card(service, user, task_id)
    landing = await _call(service.open_pull_request, task_id)
    await _task_changed(stored, "updated", "Opened its pull request again")
    return TaskLandingResponse.model_validate(landing)


@router.post(
    "/tasks/{task_id}/sandboxes/check",
    response_model=SandboxList,
    dependencies=[declares("work:ArchiveTask")],
)
async def check_sandboxes(
    task_id: int = TaskId,
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
) -> SandboxList:
    """Look into each sandbox of the task's runs now: what goes with the task when it is
    archived or deleted. A POST: a sandbox that is stopped starts for it."""
    await _card(service, user, task_id)
    found = await _call(service.check_sandboxes, task_id)
    return SandboxList(items=[KeptSandboxResponse.model_validate(kept) for kept in found])


@router.post(
    "/tasks/{task_id}/take-over",
    response_model=TakeOverResponse,
    dependencies=[declares("work:TakeOverWork")],
)
async def take_over_work(
    task_id: int = TaskId,
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
) -> TakeOverResponse:
    """Take over the work of a person who left the workspace: from their sandbox to the
    task's branch, as the caller, or to the task's files. It goes on in the background when
    it takes long: read the task's ``kept``."""
    stored = await _card(service, user, task_id)
    taken = await _call(service.take_over_work, task_id)
    await _task_changed(stored, "updated", "Took over its work")
    return TakeOverResponse.model_validate(taken)


@router.get(
    "/tasks/{task_id}/runs/{run_id}/events",
    response_class=StreamingResponse,
    responses={
        200: {
            "description": "The run's events, as Server-Sent Events",
            "content": {"text/event-stream": {"schema": {"type": "string"}}},
        }
    },
    dependencies=[declares("work:GetTask")],
)
async def run_events(
    task_id: int = TaskId,
    run_id: str = Path(min_length=1, max_length=SHORT),
    after_seq: int | None = Query(default=None, ge=0, le=sse.MAX_SEQ),
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID", max_length=32),
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
) -> StreamingResponse:
    """The events of the run's agent session while the run had it (its current stay,
    ``naas_abi_core.services.work.host.run_events``), after ``Last-Event-ID`` (else
    ``after_seq``, else 0) as SSE: the stored ones, then the live ones. A run with no
    session yet is a 404. ``Work.run_events`` reads them: the service in the process
    that serves it, else its NATS client, from the serving engine. When the stream ends
    (the run is not live and the turn that ran at its end ended, or it is gone), it
    sends ``event: end``: a client stops there, and opens it again when the run is live
    again. A stream whose read fails gets no ``end``: the client connects again."""
    detail = await _task(service, user, task_id)
    run = next((r for r in detail.runs if r.id == run_id), None)
    if run is None or run.session_id is None:
        raise _not_found()
    start = sse.start_seq(last_event_id, after_seq)
    if not sse.OPEN_STREAMS.take(sse.MAX_OPEN_STREAMS):
        raise HTTPException(
            status_code=503,
            detail={"code": "CAPACITY", "message": "Too many open event streams"},
        )
    try:
        stream = await _call(service.run_events, task_id, run_id, start)
    except BaseException:
        sse.OPEN_STREAMS.give_back()
        raise
    return StreamingResponse(
        sse.SseBody(stream, last=_run_end(run_id)).events(),
        media_type="text/event-stream",
        headers=sse.SSE_HEADERS,
    )


def _run_end(run_id: str) -> str:
    """The last message of a run's stream that ended: the run is not live (or is gone),
    so a client does not connect again. It has no ``id``: a client's ``Last-Event-ID``
    stays the last event's."""
    data = json.dumps({"run_id": run_id}, separators=(",", ":"))
    return f"event: end\ndata: {data}\n\n"


# -- workflows ---------------------------------------------------------------------


def get_profile_names(request: Request) -> ProfileNames:
    """The engine's map from agent providers to ``agent_session`` profiles
    (``services.work.profiles``), which the work service checks recipes with."""
    names = getattr(request.app.state, "work_profile_names", None)
    if names is not None:
        return names
    profiles: dict[str, str] = {}
    try:
        from naas_abi import ABIModule  # noqa: PLC0415

        configured = ABIModule.get_instance().engine.configuration.services.work
        if configured is not None:
            profiles = dict(configured.profiles)
    except Exception:  # noqa: BLE001 - no engine here: the providers name themselves
        return profile_names()
    names = profile_names(profiles)
    request.app.state.work_profile_names = names
    return names


async def _usable_profiles(
    sessions: Any, user: User, workspace_id: str, names: ProfileNames
) -> list[RecipeOption]:
    """The profiles the caller may use in the workspace, read from the ``agent_session``
    service as the caller (``ListProfiles``, ``UseProfile``, the workspace's offer of
    each model), in the workspace's container. None for a caller who may not use agent
    sessions there."""
    if sessions is None or not await authz.AUTHZ.allowed(
        "UseFeature", user=user, workspace=workspace_id, id=AGENT_SESSION
    ):
        return []
    container = await authz.AUTHZ.container_of(workspace_id)
    if container is None:
        raise _not_found()

    def read() -> Any:
        with inside(container):
            return sessions.list_profiles(workspace_id=workspace_id)

    try:
        views = await run_in_threadpool(read)
    except PermissionDeniedError:
        return []
    except Exception as exc:  # noqa: BLE001 - no telling which profiles: retry
        logger.warning("work: the agent profiles of %s were not read", workspace_id, exc_info=True)
        raise HTTPException(
            status_code=503,
            detail={"code": "UNAVAILABLE", "message": "The agent profiles cannot be read now."},
            headers={"Retry-After": str(RETRY_AFTER_SECONDS)},
        ) from exc
    return [
        RecipeOption(id=o.id, name=o.name, models=list(o.models), efforts=list(o.efforts))
        for o in recipe_options([choice_of(view) for view in views], names)
    ]


@router.get(
    "/workspaces/{workspace_id}/workflow-options",
    response_model=WorkflowOptionsResponse,
    dependencies=[declares("agent_session:ListProfiles")],
)
async def workflow_options(
    workspace_id: str = WorkspaceId,
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
    sessions: Any = Depends(get_agent_session_service),
    names: ProfileNames = Depends(get_profile_names),
) -> WorkflowOptionsResponse:
    """What the workflow editor offers: the limits of a workflow, and the agent profiles
    the caller may use for a recipe, with the models of each that the workspace offers
    and the efforts its program takes. A save checks them again (422 with the agent)."""
    await _require_feature(user, workspace_id)
    limits = Limits()
    return WorkflowOptionsResponse(
        limits=WorkflowLimits(columns=limits.columns, agents_per_column=limits.agents_per_column),
        profiles=await _usable_profiles(sessions, user, workspace_id, names),
        providers=dict(names.profiles),
    )


@router.get(
    "/workspaces/{workspace_id}/workflows",
    response_model=WorkflowList,
    dependencies=[declares("work:ListWorkflows")],
)
async def list_workflows(
    workspace_id: str = WorkspaceId,
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
) -> WorkflowList:
    await _require_feature(user, workspace_id)
    found = await _call(service.list_workflows, workspace_id)
    allowed = await may.for_workflows(user, workspace_id, [w.id for w in found])
    return WorkflowList(
        items=[
            WorkflowResponse.model_validate(w).model_copy(update={"allowed": allowed.get(w.id, [])})
            for w in found
        ],
        allowed=await may.for_new_workflow(user, workspace_id),
    )


@router.post(
    "/workspaces/{workspace_id}/workflows",
    status_code=201,
    response_model=WorkflowResponse,
    dependencies=[declares("work:CreateWorkflow")],
)
async def create_workflow(
    body: NewWorkflowRequest,
    workspace_id: str = WorkspaceId,
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
) -> WorkflowResponse:
    """A new workflow of the workspace, a copy of ``copy_of`` when given."""
    await _require_feature(user, workspace_id)
    created = await _call(service.create_workflow, workspace_id, body.name, body.copy_of)
    await record_activity(
        workspace_id, "created", WORK_WORKFLOW, str(created.id), created.name, label=created.name
    )
    return await _workflow_out(user, created, written=True)


@router.get(
    "/workspaces/{workspace_id}/workflows/{workflow_id}",
    response_model=WorkflowResponse,
    dependencies=[declares("work:GetWorkflow")],
)
async def get_workflow(
    workspace_id: str = WorkspaceId,
    workflow_id: int = WorkflowId,
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
) -> WorkflowResponse:
    await _require_feature(user, workspace_id)
    return await _workflow_out(user, await _call(service.get_workflow, workspace_id, workflow_id))


@router.put(
    "/workspaces/{workspace_id}/workflows/{workflow_id}",
    response_model=WorkflowResponse,
    dependencies=[declares("work:UpdateWorkflow")],
)
async def update_workflow(
    body: WorkflowChangesRequest,
    workspace_id: str = WorkspaceId,
    workflow_id: int = WorkflowId,
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
) -> WorkflowResponse:
    """Replace the workflow with ``definition``, if it is still at ``version``."""
    await _require_feature(user, workspace_id)
    updated = await _call(
        service.update_workflow,
        workspace_id,
        workflow_id,
        body.definition,
        body.version,
        stored=lambda: service.get_workflow(workspace_id, workflow_id),
    )
    await record_activity(
        workspace_id, "updated", WORK_WORKFLOW, str(workflow_id), "Edited", label=updated.name
    )
    return await _workflow_out(user, updated, written=True)


@router.post(
    "/workspaces/{workspace_id}/workflows/{workflow_id}/default",
    response_model=WorkflowResponse,
    dependencies=[declares("work:UpdateWorkflow")],
)
async def set_default_workflow(
    workspace_id: str = WorkspaceId,
    workflow_id: int = WorkflowId,
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
) -> WorkflowResponse:
    """Make it the workflow of the workspace's new projects."""
    await _require_feature(user, workspace_id)
    chosen = await _call(
        service.set_default_workflow,
        workspace_id,
        workflow_id,
        stored=lambda: service.get_workflow(workspace_id, workflow_id),
    )
    await record_activity(
        workspace_id,
        "updated",
        WORK_WORKFLOW,
        str(workflow_id),
        "Made the default",
        label=chosen.name,
    )
    return await _workflow_out(user, chosen, written=True)


@router.delete(
    "/workspaces/{workspace_id}/workflows/{workflow_id}",
    status_code=204,
    dependencies=[declares("work:DeleteWorkflow")],
)
async def delete_workflow(
    workspace_id: str = WorkspaceId,
    workflow_id: int = WorkflowId,
    user: User = Depends(get_current_user_required),
    service: Work = Depends(_service),
) -> Response:
    await _require_feature(user, workspace_id)
    await _call(
        service.delete_workflow,
        workspace_id,
        workflow_id,
        stored=lambda: service.get_workflow(workspace_id, workflow_id),
    )
    await record_activity(workspace_id, "deleted", WORK_WORKFLOW, str(workflow_id))
    return Response(status_code=204)


__all__ = ["router", "get_work_service"]
