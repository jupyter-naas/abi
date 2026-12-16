"""Coordinators and Masters over HTTP: ``/api/work/coordinators``, ``/api/work/masters``
and ``/api/work/settings/coordinators``.

Each person has their own coordinators (one per project, one per workspace, one for the
organisation) and their own Master in each organisation. These routes call the engine's
``Work`` port (``engine.services.work``) for its coordinators' operations
(``WorkPorts.WorkCoordinators``): in the process that serves the work service, the
service itself; in a client engine, its NATS client. A ``Work`` without them makes every
route here a 404, as a service that is off.

The person is always the caller: a coordinator is named by its place alone, ``{key}`` =
``project:<id>``, ``workspace:<id>`` or ``organisation:<id>``, and is the caller's own.
A key that names another person (``project:3:<person>``) is a 404. No body names a
person, a workspace or a project to act for.

Paths (under ``/api/work``):

* ``/coordinators?workspace_id=`` (the caller's coordinators seen from the workspace:
  the organisation's, the workspace's, each project's);
* ``/coordinators/requests?workspace_id=`` (the open requests the caller settles:
  their own coordinators', and those that name them as a request approver), with
  ``/coordinators/requests/{request_id}/approve`` and ``/decline``;
* ``/coordinators/{key}`` (read; ``PUT``: switch it on or off, set its recipe), with
  ``/log`` (a page of its chat, or of a thread's), ``/read`` (the read mark),
  ``/messages`` (send), ``/wake``, ``/threads`` (list, open),
  ``/threads/{thread_id}/close`` and ``/proposals`` (its open ones);
* ``/masters?workspace_id=`` (the caller's Master in the workspace's organisation),
  with ``/masters/start``, ``/new``, ``/stop``, ``/masters/requests`` (its write
  requests, and those that name the caller as an approver),
  ``/masters/requests/{request_id}/approve``, ``/deny`` and ``/output``;
* ``/settings/coordinators?workspace_id=`` (Settings › Coordinators of the
  workspace's organisation: read, ``PUT``).

The rules of the work routes hold (``work__primary_adapter__FastAPI``): off (404) unless
the engine has the service and the caller may use the feature ``work`` in the workspace.
A project's or a workspace's coordinator is read first, and the feature is checked in its
workspace; an organisation's, and every request, Master and settings route, take
``workspace_id``: a workspace of the organisation, where the feature is checked (and an
organisation coordinator's key must be the one of that workspace's organisation).

The service checks every action itself, for the caller: ``GetCoordinator`` (read) on
their own coordinator or Master for a read; ``TalkToCoordinator`` (write) for a message,
the read mark, a wake, a thread opened or closed, and a Master's Start, New and Stop;
``ConfigureCoordinator`` (write) for a switch or a recipe, and only the person's own call
switches one on (their consent: Nexus for its signed-in person); ``ApproveRequest`` for
a request settled by its person (on their own coordinator or Master), or by a request
approver it names (on its project): another person's is a 404;
``UpdateCoordinatorSettings`` (admin, at the organisation) for the settings, read or
written. A cap of ``service:work`` at ``read`` refuses each write (403) where it holds: a
workspace's on its coordinators and their requests, the organisation's on the Masters, the
organisation coordinators and the settings (which, an admin's page, are then not read either).

Errors: those of the work routes; 409 ``VERSION_CONFLICT`` for settings read at an older
``version``.

Each write records one change in the workspace's activity: ``work_coordinator``
(``<person>/<key>``: a switch, a recipe, a message, a wake, a thread opened or closed, a
request settled, on the request's coordinator, in its workspace, whichever workspace
named it), ``work_master`` (``<person>``: a Start,
New, Stop, a request answered) and ``work_coordinator_settings`` (``-``). Each is shown
to whoever may read it as its own page does (its person; the settings' admins). The read
mark is the caller's own reading state, as a notification's is: not a change of the
workspace, it records none.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from datetime import datetime
from typing import Any, Protocol, TypeVar, cast

from fastapi import APIRouter, Depends, Path, Query
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
    User,
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.core.database import get_db
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.adapters.primary.coding_environment__primary_adapter__guard import (  # noqa: E501
    KernelRoute,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.guards import declares
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary.work__primary_adapter__FastAPI import (  # noqa: E501
    ERRORS,
    _call,
    _not_found,
    _require_feature,
    _service,
)
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary.work__primary_adapter__models import (  # noqa: E501
    MAX_ID,
    SHORT,
)
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary.work__primary_adapter__people import (  # noqa: E501
    PeopleNames,
    get_people_names,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.port import (
    WORK_COORDINATOR,
    WORK_COORDINATOR_SETTINGS,
    WORK_MASTER,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.recorder import (
    record_activity,
)
from naas_abi_core.engine.call_context import call_subject
from naas_abi_core.services.work.coordinators.domain.models import (
    LOG_PAGE,
    MAX_LOG_PAGE,
    MAX_MESSAGE,
    MAX_MINUTES,
    MAX_OPEN_THREADS_SETTING,
    MAX_THREAD_PROJECTS,
    MAX_THREAD_TASKS,
    MAX_THREAD_TITLE,
)
from naas_abi_core.services.work.coordinators.domain.request_models import (
    MAX_DECLINE_REASON,
)
from naas_abi_core.services.work.WorkPorts import (
    Coordinator,
    CoordinatorRecipe,
    CoordinatorSettings,
    Work,
    WorkCoordinators,
)
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

router = APIRouter(
    dependencies=[Depends(get_current_user_required)], route_class=KernelRoute, responses=ERRORS
)

CoordinatorKey = Path(
    min_length=3,
    max_length=SHORT,
    description="Its place: project:<id>, workspace:<id> or organisation:<id>",
)
RequestId = Path(ge=1, le=MAX_ID)
ThreadId = Path(ge=1, le=MAX_ID)
OfWorkspace = Query(min_length=1, max_length=SHORT, description="A workspace of the organisation")
ORGANISATION = "organisation:"


class CoordinatorWork(Work, WorkCoordinators, Protocol):
    """The work service with its coordinators' operations."""


# -- shapes ----------------------------------------------------------------------------


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _Response(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class RecipeModel(_Request):
    """An agent's provider, model and effort; a model or effort left out is the
    agent's default."""

    provider: str = Field(min_length=1, max_length=SHORT)
    model: str | None = Field(default=None, min_length=1, max_length=SHORT)
    effort: str | None = Field(default=None, min_length=1, max_length=SHORT)


class RecipeResponse(_Response):
    provider: str
    model: str | None
    effort: str | None


class ConfigureCoordinatorRequest(_Request):
    """``enabled``: on (the caller's consent that it acts for them) or off. ``recipe``:
    its own recipe; left out, the default of its kind (Settings › Coordinators)."""

    enabled: bool
    recipe: RecipeModel | None = None


class CoordinatorResponse(_Response):
    """``key``: its place. ``inherits``: its recipe is the default of its kind.
    ``error``: why it last failed to start or stopped. The counts are of its chat:
    unread entries, open escalations and waits, open proposals and requests.
    ``workspace_id`` is null for the organisation's."""

    key: str
    kind: str
    label: str
    enabled: bool
    recipe: RecipeResponse
    inherits: bool
    live: bool
    starting: bool
    session_id: str | None
    resumes: bool
    queued: int
    error: str | None
    unread: int
    escalations: int
    open_items: int
    proposals: int
    requests: int
    workspace_id: str | None
    project_id: int | None


class CoordinatorList(BaseModel):
    items: list[CoordinatorResponse]


class LogEntryResponse(_Response):
    """``kind``: ``you`` (its person's message), ``coordinator`` (its answer), and the
    entries of what happened (waits, proposals, requests, its Master, threads), whose
    fields are in ``details``."""

    id: int
    kind: str
    text: str
    at: datetime
    author: str | None
    recipient: str | None
    task_id: int | None
    thread_id: int | None
    details: dict[str, Any]


class CoordinatorLogResponse(_Response):
    """A page of the chat, oldest first; ``more``: older entries remain (read them with
    ``before`` = the first entry's id). ``read_up_to``: the newest entry its person read."""

    entries: list[LogEntryResponse]
    more: bool
    read_up_to: int
    unread: int


class MarkReadRequest(_Request):
    up_to: int = Field(ge=0, le=MAX_ID)
    thread_id: int | None = Field(default=None, ge=1, le=MAX_ID)


class MessageRequest(_Request):
    """A message to the coordinator, in its main chat or in one of its threads."""

    text: str = Field(min_length=1, max_length=MAX_MESSAGE)
    thread_id: int | None = Field(default=None, ge=1, le=MAX_ID)


class OpenThreadRequest(_Request):
    """A thread on a subject, with its first message; ``project_ids`` and ``task_ids``:
    what it is about, in the coordinator's scope."""

    title: str = Field(min_length=1, max_length=MAX_THREAD_TITLE)
    text: str = Field(min_length=1, max_length=MAX_MESSAGE)
    project_ids: list[int] = Field(default_factory=list, max_length=MAX_THREAD_PROJECTS)
    task_ids: list[int] = Field(default_factory=list, max_length=MAX_THREAD_TASKS)


class ThreadResponse(_Response):
    """``status``: ``open``, ``wrapped_up`` or ``closed``; ``live``, ``starting``,
    ``session_id`` and ``error``: its own agent's."""

    id: int
    coordinator: str
    title: str
    status: str
    opened_at: datetime
    updated_at: datetime
    opener: str
    summary: str
    ended_at: datetime | None
    project_ids: list[int]
    task_ids: list[int]
    unread: int
    live: bool
    starting: bool
    session_id: str | None
    error: str | None


class ThreadList(BaseModel):
    items: list[ThreadResponse]


class ProposalResponse(_Response):
    id: int
    project_id: int
    origin_id: int
    by: str
    title: str
    description: str
    at: datetime
    state: str
    task_id: int | None
    reason: str | None


class ProposalList(BaseModel):
    items: list[ProposalResponse]


class CoordinatorRequestResponse(_Response):
    """A coordinator's request to its person (``person``): ``steps`` on a task, in words
    in ``says``, or a Master of its own (``kind`` ``master``). ``needs``: the steps its
    person may not do, which a request approver of the project settles. ``yours``: the
    caller is its person; ``may_approve``, ``may_decline``: what the caller may do.
    ``workspace_id``: its coordinator's workspace (null for the organisation's), where a
    change of it is recorded."""

    id: int
    person: str
    kind: str
    reason: str
    state: str
    at: datetime
    task_id: int | None
    steps: list[str]
    says: str
    needs: list[str]
    coordinator: str
    settled_at: datetime | None
    outcome: str | None
    ran: int
    settled_by: str | None
    yours: bool
    may_approve: bool
    may_decline: bool
    workspace_id: str | None


class CoordinatorRequestList(BaseModel):
    items: list[CoordinatorRequestResponse]


class DeclineRequest(_Request):
    reason: str | None = Field(default=None, max_length=MAX_DECLINE_REASON)


class MasterResponse(_Response):
    """The caller's own Master: ``live`` or ``starting``, its agent session, the project
    it runs in, its recipe, whether a Start picks its last conversation up (``resumes``),
    and why its last start failed (``error``)."""

    live: bool
    starting: bool
    session_id: str | None
    project_id: int | None
    provider: str | None
    model: str | None
    effort: str | None
    resumes: bool
    error: str | None


class MasterRequestResponse(_Response):
    """A Master's write request: ``action`` (``kind`` ``api``: ``method``, ``path``,
    ``body``; ``git``: ``project_id``, ``task_id``, ``argv``), ``why``, and how it ended
    (``status``, ``code``, ``error``; its output from ``/output`` when ``has_output``).
    ``person_name``: its person's name, as the workspace's notes name people (null for
    one the caller may not see)."""

    id: int
    person: str
    person_name: str | None = None
    master: str
    action: dict[str, Any]
    why: str
    created_at: datetime
    expires_at: datetime | None
    state: str
    comment: str | None
    decided_at: datetime | None
    decided_by: str | None
    finished_at: datetime | None
    status: int | None
    code: int | None
    error: str | None
    has_output: bool
    needs: list[str]
    yours: bool
    may_approve: bool
    may_decline: bool


class MasterRequestList(BaseModel):
    items: list[MasterRequestResponse]


class AnswerRequest(_Request):
    comment: str | None = Field(default=None, max_length=MAX_DECLINE_REASON)


class MasterOutputResponse(BaseModel):
    output: str


class CoordinatorSettingsModel(_Request):
    """Settings › Coordinators of the organisation: the default recipe of each kind of
    coordinator and of the Masters, the times (minutes), the open threads per
    coordinator, and the home project (where the organisation's coordinators and the
    Masters run). ``version``: the one read (409 when they changed since). The numbers
    have the coordinators domain's bounds (a 422 outside them)."""

    project_recipe: RecipeModel
    workspace_recipe: RecipeModel
    organisation_recipe: RecipeModel
    master_recipe: RecipeModel
    wait_timeout_minutes: int = Field(ge=1, le=MAX_MINUTES)
    idle_stop_minutes: int = Field(ge=1, le=MAX_MINUTES)
    quiet_minutes: int = Field(ge=0, le=MAX_MINUTES)
    max_open_threads: int = Field(ge=1, le=MAX_OPEN_THREADS_SETTING)
    home_project: int | None = Field(default=None, ge=1, le=MAX_ID)
    version: int = Field(ge=0, le=MAX_ID)


class CoordinatorSettingsResponse(_Response):
    project_recipe: RecipeResponse
    workspace_recipe: RecipeResponse
    organisation_recipe: RecipeResponse
    master_recipe: RecipeResponse
    wait_timeout_minutes: int
    idle_stop_minutes: int
    quiet_minutes: int
    max_open_threads: int
    home_project: int | None
    version: int


# -- the service and the place ---------------------------------------------------------


def _coordinators(service: Work = Depends(_service)) -> CoordinatorWork:
    """The engine's work service, if it has the coordinators' operations, else 404."""
    if not callable(getattr(service, "list_coordinators", None)):
        raise _not_found()
    return cast(CoordinatorWork, service)


class WorkspaceNames(Protocol):
    async def __call__(self, ids: Iterable[str]) -> dict[str, str]: ...


class SqlWorkspaceNames:
    """The names of workspaces, by id, from Nexus's workspaces."""

    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    async def __call__(self, ids: Iterable[str]) -> dict[str, str]:
        from naas_abi.apps.nexus.apps.api.app.models import WorkspaceModel

        wanted = sorted(set(ids))
        if not wanted:
            return {}
        rows = await self._db.execute(
            select(WorkspaceModel.id, WorkspaceModel.name).where(WorkspaceModel.id.in_(wanted))
        )
        return {str(row[0]): str(row[1]) for row in rows.all() if row[1]}


def get_workspace_names(db: AsyncSession = Depends(get_db)) -> WorkspaceNames:
    return SqlWorkspaceNames(db)


# The work service names a coordinator by its workspace's id ("Coordinator · ws-1/web"):
# it keeps no workspace's name. The routes name it as Nexus does now.
PLACE = re.compile(r"(Coordinator · )([^/\s·]+)")
LABELS = ("label", "coordinator", "master")
R = TypeVar("R", bound=BaseModel)


async def _named(names: WorkspaceNames, items: list[R]) -> list[R]:
    """``items`` with each coordinator's label naming its workspace by its name. A name
    that is not read leaves the id: the names are a hint, never a failure."""
    texts = [getattr(item, field, None) for item in items for field in LABELS]
    ids = {m.group(2) for text in texts if isinstance(text, str) for m in PLACE.finditer(text)}
    if not ids:
        return items
    try:
        found = await names(ids)
    except Exception:  # noqa: BLE001 - the names are a hint: the read goes on without them
        logger.warning("work: the workspaces of coordinators were not named", exc_info=True)
        return items

    def name(text: str) -> str:
        return PLACE.sub(lambda m: m.group(1) + found.get(m.group(2), m.group(2)), text)

    return [
        item.model_copy(
            update={
                field: name(getattr(item, field))
                for field in LABELS
                if isinstance(getattr(item, field, None), str)
            }
        )
        for item in items
    ]


async def _one_named(names: WorkspaceNames, item: R) -> R:
    return (await _named(names, [item]))[0]


async def _coordinator(
    service: CoordinatorWork, user: User, key: str, workspace_id: str | None
) -> tuple[Coordinator, str]:
    """The caller's coordinator and the workspace its changes are recorded in, if they
    may use the feature there: a project's or a workspace's, its own; the
    organisation's, ``workspace_id``, a workspace of that organisation."""
    if key.startswith(ORGANISATION):
        if workspace_id is None:
            raise _not_found()
        await _require_feature(user, workspace_id)
        found = await _call(service.get_coordinator, key)
        listed = await _call(service.list_coordinators, workspace_id)
        if found.key not in {c.key for c in listed}:
            raise _not_found()
        return found, workspace_id
    found = await _call(service.get_coordinator, key)
    assert found.workspace_id is not None
    await _require_feature(user, found.workspace_id)
    return found, found.workspace_id


async def _changed(
    workspace_id: str, resource_type: str, resource_id: str, summary: str, *, label: str
) -> None:
    await record_activity(workspace_id, "updated", resource_type, resource_id, summary, label=label)


async def _coordinator_changed(
    workspace_id: str, person: str, key: str, summary: str, label: str
) -> None:
    await _changed(workspace_id, WORK_COORDINATOR, f"{person}/{key}", summary, label=label)


def _me(user: User) -> str:
    """The caller as the work service names its person: the call's subject."""
    return call_subject() or str(user.id)


def _recipe(value: RecipeModel | None) -> CoordinatorRecipe | None:
    return None if value is None else CoordinatorRecipe(value.provider, value.model, value.effort)


# -- coordinators: lists and requests first (``/coordinators/{key}`` takes any word) ---


@router.get(
    "/coordinators",
    response_model=CoordinatorList,
    dependencies=[declares("work:GetCoordinator")],
)
async def list_coordinators(
    workspace_id: str = OfWorkspace,
    user: User = Depends(get_current_user_required),
    service: CoordinatorWork = Depends(_coordinators),
    names: WorkspaceNames = Depends(get_workspace_names),
) -> CoordinatorList:
    """The caller's coordinators seen from the workspace: the organisation's, the
    workspace's, then each of its projects', on or off."""
    await _require_feature(user, workspace_id)
    found = await _call(service.list_coordinators, workspace_id)
    return CoordinatorList(
        items=await _named(names, [CoordinatorResponse.model_validate(c) for c in found])
    )


@router.get(
    "/coordinators/requests",
    response_model=CoordinatorRequestList,
    dependencies=[declares("work:GetCoordinator")],
)
async def list_coordinator_requests(
    workspace_id: str = OfWorkspace,
    user: User = Depends(get_current_user_required),
    service: CoordinatorWork = Depends(_coordinators),
    names: WorkspaceNames = Depends(get_workspace_names),
) -> CoordinatorRequestList:
    """The open requests the caller settles in the workspace's organisation: their own
    coordinators', and those that name them as a request approver."""
    await _require_feature(user, workspace_id)
    found = await _call(service.list_coordinator_requests, workspace_id)
    return CoordinatorRequestList(
        items=await _named(names, [CoordinatorRequestResponse.model_validate(r) for r in found])
    )


@router.post(
    "/coordinators/requests/{request_id}/approve",
    response_model=CoordinatorRequestResponse,
    dependencies=[declares("work:ApproveRequest")],
)
async def approve_coordinator_request(
    request_id: int = RequestId,
    workspace_id: str = OfWorkspace,
    user: User = Depends(get_current_user_required),
    service: CoordinatorWork = Depends(_coordinators),
    names: WorkspaceNames = Depends(get_workspace_names),
) -> CoordinatorRequestResponse:
    """Runs its steps, each as the caller's own."""
    await _require_feature(user, workspace_id)
    settled = await _call(service.approve_coordinator_request, workspace_id, request_id)
    await _coordinator_changed(
        settled.workspace_id or workspace_id,
        settled.person,
        settled.coordinator,
        f"Approved request {settled.id}: {settled.says}",
        settled.coordinator,
    )
    return await _one_named(names, CoordinatorRequestResponse.model_validate(settled))


@router.post(
    "/coordinators/requests/{request_id}/decline",
    response_model=CoordinatorRequestResponse,
    dependencies=[declares("work:ApproveRequest")],
)
async def decline_coordinator_request(
    body: DeclineRequest,
    request_id: int = RequestId,
    workspace_id: str = OfWorkspace,
    user: User = Depends(get_current_user_required),
    service: CoordinatorWork = Depends(_coordinators),
    names: WorkspaceNames = Depends(get_workspace_names),
) -> CoordinatorRequestResponse:
    await _require_feature(user, workspace_id)
    settled = await _call(
        service.decline_coordinator_request, workspace_id, request_id, body.reason
    )
    await _coordinator_changed(
        settled.workspace_id or workspace_id,
        settled.person,
        settled.coordinator,
        f"Declined request {settled.id}: {settled.says}",
        settled.coordinator,
    )
    return await _one_named(names, CoordinatorRequestResponse.model_validate(settled))


# -- one coordinator ---------------------------------------------------------------------


@router.get(
    "/coordinators/{key}",
    response_model=CoordinatorResponse,
    dependencies=[declares("work:GetCoordinator")],
)
async def get_coordinator(
    key: str = CoordinatorKey,
    workspace_id: str | None = Query(default=None, min_length=1, max_length=SHORT),
    user: User = Depends(get_current_user_required),
    service: CoordinatorWork = Depends(_coordinators),
    names: WorkspaceNames = Depends(get_workspace_names),
) -> CoordinatorResponse:
    found, _ = await _coordinator(service, user, key, workspace_id)
    return await _one_named(names, CoordinatorResponse.model_validate(found))


@router.put(
    "/coordinators/{key}",
    response_model=CoordinatorResponse,
    dependencies=[declares("work:ConfigureCoordinator")],
)
async def configure_coordinator(
    body: ConfigureCoordinatorRequest,
    key: str = CoordinatorKey,
    workspace_id: str | None = Query(default=None, min_length=1, max_length=SHORT),
    user: User = Depends(get_current_user_required),
    service: CoordinatorWork = Depends(_coordinators),
    names: WorkspaceNames = Depends(get_workspace_names),
) -> CoordinatorResponse:
    """Switch the caller's coordinator on (their consent that it acts for them) or off,
    and set its recipe (left out: the default of its kind)."""
    before, workspace = await _coordinator(service, user, key, workspace_id)
    done = await _call(service.configure_coordinator, key, body.enabled, _recipe(body.recipe))
    if before.enabled != done.enabled:
        summary = "Switched on" if done.enabled else "Switched off"
    else:
        summary = "Recipe set"
    response = await _one_named(names, CoordinatorResponse.model_validate(done))
    await _coordinator_changed(workspace, _me(user), done.key, summary, response.label)
    return response


@router.get(
    "/coordinators/{key}/log",
    response_model=CoordinatorLogResponse,
    dependencies=[declares("work:GetCoordinator")],
)
async def read_coordinator_log(
    key: str = CoordinatorKey,
    workspace_id: str | None = Query(default=None, min_length=1, max_length=SHORT),
    thread_id: int | None = Query(default=None, ge=1, le=MAX_ID),
    before: int | None = Query(default=None, ge=1, le=MAX_ID),
    limit: int = Query(default=LOG_PAGE, ge=1, le=MAX_LOG_PAGE),
    user: User = Depends(get_current_user_required),
    service: CoordinatorWork = Depends(_coordinators),
) -> CoordinatorLogResponse:
    """A page of its chat (of one of its threads with ``thread_id``), oldest first,
    older than the entry ``before``."""
    await _coordinator(service, user, key, workspace_id)
    log = await _call(service.read_coordinator_log, key, thread_id, before, limit)
    return CoordinatorLogResponse.model_validate(log)


@router.post(
    "/coordinators/{key}/read",
    response_model=CoordinatorLogResponse,
    dependencies=[declares("work:TalkToCoordinator")],
)
async def mark_coordinator_read(
    body: MarkReadRequest,
    key: str = CoordinatorKey,
    workspace_id: str | None = Query(default=None, min_length=1, max_length=SHORT),
    user: User = Depends(get_current_user_required),
    service: CoordinatorWork = Depends(_coordinators),
) -> CoordinatorLogResponse:
    """The caller read its chat (or a thread's) up to the entry ``up_to``: the read
    mark and what is still unread (no entries)."""
    await _coordinator(service, user, key, workspace_id)
    log = await _call(service.mark_coordinator_read, key, body.up_to, body.thread_id)
    return CoordinatorLogResponse.model_validate(log)


@router.post(
    "/coordinators/{key}/messages",
    status_code=201,
    response_model=LogEntryResponse,
    dependencies=[declares("work:TalkToCoordinator")],
)
async def talk_to_coordinator(
    body: MessageRequest,
    key: str = CoordinatorKey,
    workspace_id: str | None = Query(default=None, min_length=1, max_length=SHORT),
    user: User = Depends(get_current_user_required),
    service: CoordinatorWork = Depends(_coordinators),
) -> LogEntryResponse:
    """A message from the caller: it wakes the coordinator, or the thread's agent."""
    found, workspace = await _coordinator(service, user, key, workspace_id)
    entry = await _call(service.talk_to_coordinator, key, body.text, body.thread_id)
    await _coordinator_changed(
        workspace,
        _me(user),
        found.key,
        "Message" if body.thread_id is None else f"Message in thread {body.thread_id}",
        found.label,
    )
    return LogEntryResponse.model_validate(entry)


@router.post(
    "/coordinators/{key}/wake",
    response_model=CoordinatorResponse,
    dependencies=[declares("work:TalkToCoordinator")],
)
async def wake_coordinator(
    key: str = CoordinatorKey,
    workspace_id: str | None = Query(default=None, min_length=1, max_length=SHORT),
    user: User = Depends(get_current_user_required),
    service: CoordinatorWork = Depends(_coordinators),
    names: WorkspaceNames = Depends(get_workspace_names),
) -> CoordinatorResponse:
    _, workspace = await _coordinator(service, user, key, workspace_id)
    woken = await _call(service.wake_coordinator, key)
    response = await _one_named(names, CoordinatorResponse.model_validate(woken))
    await _coordinator_changed(workspace, _me(user), woken.key, "Woken", response.label)
    return response


@router.get(
    "/coordinators/{key}/threads",
    response_model=ThreadList,
    dependencies=[declares("work:GetCoordinator")],
)
async def list_coordinator_threads(
    key: str = CoordinatorKey,
    workspace_id: str | None = Query(default=None, min_length=1, max_length=SHORT),
    user: User = Depends(get_current_user_required),
    service: CoordinatorWork = Depends(_coordinators),
) -> ThreadList:
    await _coordinator(service, user, key, workspace_id)
    found = await _call(service.list_coordinator_threads, key)
    return ThreadList(items=[ThreadResponse.model_validate(t) for t in found])


@router.post(
    "/coordinators/{key}/threads",
    status_code=201,
    response_model=ThreadResponse,
    dependencies=[declares("work:TalkToCoordinator")],
)
async def open_coordinator_thread(
    body: OpenThreadRequest,
    key: str = CoordinatorKey,
    workspace_id: str | None = Query(default=None, min_length=1, max_length=SHORT),
    user: User = Depends(get_current_user_required),
    service: CoordinatorWork = Depends(_coordinators),
) -> ThreadResponse:
    found, workspace = await _coordinator(service, user, key, workspace_id)
    thread = await _call(
        service.open_coordinator_thread,
        key,
        body.title,
        body.text,
        tuple(body.project_ids),
        tuple(body.task_ids),
    )
    await _coordinator_changed(
        workspace, _me(user), found.key, f"Opened thread {thread.id}: {thread.title}", found.label
    )
    return ThreadResponse.model_validate(thread)


@router.post(
    "/coordinators/{key}/threads/{thread_id}/close",
    response_model=ThreadResponse,
    dependencies=[declares("work:TalkToCoordinator")],
)
async def close_coordinator_thread(
    key: str = CoordinatorKey,
    thread_id: int = ThreadId,
    workspace_id: str | None = Query(default=None, min_length=1, max_length=SHORT),
    user: User = Depends(get_current_user_required),
    service: CoordinatorWork = Depends(_coordinators),
) -> ThreadResponse:
    found, workspace = await _coordinator(service, user, key, workspace_id)
    thread = await _call(service.close_coordinator_thread, key, thread_id)
    await _coordinator_changed(
        workspace, _me(user), found.key, f"Closed thread {thread.id}: {thread.title}", found.label
    )
    return ThreadResponse.model_validate(thread)


@router.get(
    "/coordinators/{key}/proposals",
    response_model=ProposalList,
    dependencies=[declares("work:GetCoordinator")],
)
async def list_coordinator_proposals(
    key: str = CoordinatorKey,
    workspace_id: str | None = Query(default=None, min_length=1, max_length=SHORT),
    user: User = Depends(get_current_user_required),
    service: CoordinatorWork = Depends(_coordinators),
) -> ProposalList:
    """Its open proposals (a project coordinator's alone)."""
    await _coordinator(service, user, key, workspace_id)
    found = await _call(service.list_coordinator_proposals, key)
    return ProposalList(items=[ProposalResponse.model_validate(p) for p in found])


# -- the caller's Master -----------------------------------------------------------------


async def _master_changed(workspace_id: str, user: User, summary: str) -> None:
    await _changed(workspace_id, WORK_MASTER, _me(user), summary, label="Master")


@router.get(
    "/masters",
    response_model=MasterResponse,
    dependencies=[declares("work:GetCoordinator")],
)
async def get_master(
    workspace_id: str = OfWorkspace,
    user: User = Depends(get_current_user_required),
    service: CoordinatorWork = Depends(_coordinators),
) -> MasterResponse:
    """The caller's own Master in the workspace's organisation."""
    await _require_feature(user, workspace_id)
    return MasterResponse.model_validate(await _call(service.get_master, workspace_id))


async def _master_life(
    operation: str, summary: str, workspace_id: str, user: User, service: CoordinatorWork
) -> MasterResponse:
    await _require_feature(user, workspace_id)
    state = await _call(getattr(service, operation), workspace_id)
    await _master_changed(workspace_id, user, summary)
    return MasterResponse.model_validate(state)


@router.post(
    "/masters/start",
    response_model=MasterResponse,
    dependencies=[declares("work:TalkToCoordinator")],
)
async def start_master(
    workspace_id: str = OfWorkspace,
    user: User = Depends(get_current_user_required),
    service: CoordinatorWork = Depends(_coordinators),
) -> MasterResponse:
    """Starts the caller's Master, or picks its last conversation up again."""
    return await _master_life("start_master", "Started", workspace_id, user, service)


@router.post(
    "/masters/new",
    response_model=MasterResponse,
    dependencies=[declares("work:TalkToCoordinator")],
)
async def new_master(
    workspace_id: str = OfWorkspace,
    user: User = Depends(get_current_user_required),
    service: CoordinatorWork = Depends(_coordinators),
) -> MasterResponse:
    """Starts the caller's Master on a new conversation."""
    return await _master_life("new_master", "Started anew", workspace_id, user, service)


@router.post(
    "/masters/stop",
    response_model=MasterResponse,
    dependencies=[declares("work:TalkToCoordinator")],
)
async def stop_master(
    workspace_id: str = OfWorkspace,
    user: User = Depends(get_current_user_required),
    service: CoordinatorWork = Depends(_coordinators),
) -> MasterResponse:
    return await _master_life("stop_master", "Stopped", workspace_id, user, service)


@router.get(
    "/masters/requests",
    response_model=MasterRequestList,
    dependencies=[declares("work:GetCoordinator")],
)
async def list_master_requests(
    workspace_id: str = OfWorkspace,
    user: User = Depends(get_current_user_required),
    service: CoordinatorWork = Depends(_coordinators),
    names: WorkspaceNames = Depends(get_workspace_names),
    people: PeopleNames = Depends(get_people_names),
) -> MasterRequestList:
    """The caller's Masters' latest write requests, and the pending ones that name the
    caller as a request approver."""
    await _require_feature(user, workspace_id)
    found = await _call(service.list_master_requests, workspace_id)
    items = [MasterRequestResponse.model_validate(r) for r in found]
    who = await people(user, workspace_id, (item.person for item in items))
    items = [item.model_copy(update={"person_name": who.get(item.person)}) for item in items]
    return MasterRequestList(items=await _named(names, items))


async def _answer(
    operation: str,
    verb: str,
    workspace_id: str,
    request_id: int,
    body: AnswerRequest,
    user: User,
    service: CoordinatorWork,
) -> MasterRequestResponse:
    await _require_feature(user, workspace_id)
    answered = await _call(getattr(service, operation), workspace_id, request_id, body.comment)
    await _changed(
        workspace_id,
        WORK_MASTER,
        answered.person,
        f"{verb} request {answered.id}",
        label=answered.master,
    )
    return MasterRequestResponse.model_validate(answered)


@router.post(
    "/masters/requests/{request_id}/approve",
    response_model=MasterRequestResponse,
    dependencies=[declares("work:ApproveRequest")],
)
async def approve_master_request(
    body: AnswerRequest,
    request_id: int = RequestId,
    workspace_id: str = OfWorkspace,
    user: User = Depends(get_current_user_required),
    service: CoordinatorWork = Depends(_coordinators),
) -> MasterRequestResponse:
    """Runs the write as the caller's own."""
    return await _answer(
        "approve_master_request", "Approved", workspace_id, request_id, body, user, service
    )


@router.post(
    "/masters/requests/{request_id}/deny",
    response_model=MasterRequestResponse,
    dependencies=[declares("work:ApproveRequest")],
)
async def deny_master_request(
    body: AnswerRequest,
    request_id: int = RequestId,
    workspace_id: str = OfWorkspace,
    user: User = Depends(get_current_user_required),
    service: CoordinatorWork = Depends(_coordinators),
) -> MasterRequestResponse:
    return await _answer(
        "deny_master_request", "Denied", workspace_id, request_id, body, user, service
    )


@router.get(
    "/masters/requests/{request_id}/output",
    response_model=MasterOutputResponse,
    dependencies=[declares("work:GetCoordinator")],
)
async def read_master_output(
    request_id: int = RequestId,
    workspace_id: str = OfWorkspace,
    user: User = Depends(get_current_user_required),
    service: CoordinatorWork = Depends(_coordinators),
) -> MasterOutputResponse:
    """What the write gave back, for its Master's person or a request approver it names."""
    await _require_feature(user, workspace_id)
    output = await _call(service.read_master_output, workspace_id, request_id)
    return MasterOutputResponse(output=output)


# -- Settings › Coordinators -------------------------------------------------------------


@router.get(
    "/settings/coordinators",
    response_model=CoordinatorSettingsResponse,
    dependencies=[declares("work:UpdateCoordinatorSettings")],
)
async def get_coordinator_settings(
    workspace_id: str = OfWorkspace,
    user: User = Depends(get_current_user_required),
    service: CoordinatorWork = Depends(_coordinators),
) -> CoordinatorSettingsResponse:
    """Settings › Coordinators of the workspace's organisation, for its admins."""
    await _require_feature(user, workspace_id)
    found = await _call(service.get_coordinator_settings, workspace_id)
    return CoordinatorSettingsResponse.model_validate(found)


@router.put(
    "/settings/coordinators",
    response_model=CoordinatorSettingsResponse,
    dependencies=[declares("work:UpdateCoordinatorSettings")],
)
async def update_coordinator_settings(
    body: CoordinatorSettingsModel,
    workspace_id: str = OfWorkspace,
    user: User = Depends(get_current_user_required),
    service: CoordinatorWork = Depends(_coordinators),
) -> CoordinatorSettingsResponse:
    await _require_feature(user, workspace_id)
    settings = CoordinatorSettings(
        project_recipe=_recipe(body.project_recipe),  # type: ignore[arg-type]
        workspace_recipe=_recipe(body.workspace_recipe),  # type: ignore[arg-type]
        organisation_recipe=_recipe(body.organisation_recipe),  # type: ignore[arg-type]
        master_recipe=_recipe(body.master_recipe),  # type: ignore[arg-type]
        wait_timeout_minutes=body.wait_timeout_minutes,
        idle_stop_minutes=body.idle_stop_minutes,
        quiet_minutes=body.quiet_minutes,
        max_open_threads=body.max_open_threads,
        home_project=body.home_project,
        version=body.version,
    )
    saved = await _call(
        service.update_coordinator_settings,
        workspace_id,
        settings,
        stored=lambda: service.get_coordinator_settings(workspace_id),
    )
    await _changed(
        workspace_id,
        WORK_COORDINATOR_SETTINGS,
        "-",
        "Updated Settings › Coordinators",
        label="Coordinators",
    )
    return CoordinatorSettingsResponse.model_validate(saved)
