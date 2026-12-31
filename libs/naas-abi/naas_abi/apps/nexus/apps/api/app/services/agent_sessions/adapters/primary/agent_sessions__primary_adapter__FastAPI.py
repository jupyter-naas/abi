"""Agent sessions over HTTP: ``/api/agent-sessions``.

The routes of the core ``agent_session`` service (``naas_abi_core.services.
agent_session``): start, list, get, prompt, answer, cancel, resume, close, add a
file, a page of stored events, the events as Server-Sent Events
(``agent_sessions__primary_adapter__streaming``), and the terminal takeover:
``POST /{id}/takeover``, ``POST /{id}/give-back`` and the terminal's WebSocket
(``agent_sessions__primary_adapter__terminal``).

Off unless both are true; else every route is a 404, as for a session that does
not exist:

* the engine has the service (``services.agent_session`` is configured);
* the caller may use the feature ``agent_session`` in the session's workspace
  (IAM's ``nexus:UseFeature``: the platform, the organization and the workspace
  offer it, and the caller's level uses it). A list and a start name the
  workspace; the other routes read the session's own.

The service decides who sees and acts on a session (``agent_session:*``, checked
inside it as ``api`` for the signed-in user): a session it does not show the
caller is a 404 (``SessionNotFoundError``), and so is one it does not let the
caller read (the list leaves it out too); one the caller reads but may not act
on is a 403. A session is personal: only its owner acts; a platform admin reads.
The feature comes before the checks of the body's values: with the feature off,
every route is a 404 (only FastAPI's own 422 for a body of the wrong shape comes
first).
A start runs in the container of the workspace it names (never the request's
other values), so the session is placed there and its ``workspace_id`` is that
workspace. A start may name one of the caller's enrolled machines
(``machine_id``) and ask to run there directly as the caller (``direct``): a
machine the caller does not own is a 404, as one that does not exist, and an
offline one is ``MACHINE_OFFLINE`` (409). The session's ``machine_id`` and
``direct`` (its real mode) come back with it. A start on ABI may name a
``repository`` of the platform's forge and a ``branch``: they are cloned into
the session's sandbox, a branch that the repository does not have made from the
first of ``cut_from`` that it has (``INVALID_REQUEST`` for a bad name, or where agents run
in no sandbox). The clone needs the caller's forge user: the start ensures it
first (with the user's email and name), and a deployment with no
``source_control`` refuses a repository (``SOURCE_CONTROL_UNAVAILABLE``, 422).
In a view (``view_as``), the person's sessions are private: the list
is empty and a session is a 404.

**Credential.** A start, and a resume (body ``{"credential": ...}``, optional),
may name what the agent runs on: ``organisation`` (the organisation's key) or
the id of one of the caller's own logins (``/api/agent-logins``). None: the
first entry of the caller's order that has room. Another user's login id is a
404, as one that does not exist; a login in a workspace that does not offer
own logins is ``LOGINS_NOT_OFFERED`` (403); a call that is not the person's
own is ``LOGIN_NOT_IN_PERSON`` (403); a profile that cannot run on it is
``CREDENTIAL_NOT_AVAILABLE`` (409). The session's ``credential`` comes back
with it: a name or a login id, never a value.

**Terminal takeover.** ``POST /{id}/takeover`` (body ``{"cancel_turn": bool}``)
runs the agent's own TUI in place of the agent: the session is ``taken_over``,
with its ``lease``. During a turn the call needs ``cancel_turn`` (else
``TURN_RUNNING``), and the turn ends ``cancelled``. ``POST /{id}/give-back``
ends the TUI and starts the agent again on the same ACP session. Only the owner
(``agent_session:TakeOver``). A profile whose program has no TUI is
``TAKEOVER_UNSUPPORTED`` (409); a prompt while taken over is ``TAKEN_OVER``
(409); a takeover or a give-back that the engine did not end in 90 s is
``TERMINAL_TIMEOUT`` (504): it goes on, and the session's events tell its end.

**Files.** ``POST /{id}/files`` takes one file (multipart, field ``file``) and
writes it into the session's sandbox, outside its clone; 201 with the ACP
``resource_link`` block of the file. A next prompt gives that block next to its
text: the agent reads the file with its own tools. Only the session's owner
adds a file (``agent_session:AddFile``), to a session that is not closed or
failed; a file over the service's ``max_file_bytes`` is ``FILE_TOO_BIG`` (413),
a write that fails ``FILE_WRITE_FAILED`` (502). Nothing goes to object storage:
there is no download.

Errors of the service keep their code: ``{"detail": {"code": ..., "message":
...}}`` with its status (``TURN_RUNNING`` and ``REQUEST_NOT_OPEN`` 409,
``INVALID_ANSWER`` and ``INVALID_REQUEST`` 422, ``CAPACITY`` 503, ...).

The service is synchronous: each call runs in a worker thread
(``run_in_threadpool``), and the stream reads in threads of its own.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, replace
from functools import partial
from typing import Annotated, Any, Literal, TypeVar

from fastapi import (
    APIRouter,
    Depends,
    Header,
    HTTPException,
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
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.adapters.primary import (
    agent_sessions__primary_adapter__streaming as sse,
)
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.adapters.primary.coding_environment__primary_adapter__guard import (  # noqa: E501
    KernelRoute,
    get_iam,
)
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.adapters.primary.coding_environment__primary_adapter__repositories import (  # noqa: E501
    _forge_username,
    _get_source_control_service,
)
from naas_abi.apps.nexus.apps.api.app.services.iam import authz
from naas_abi.apps.nexus.apps.api.app.services.iam.guards import declares
from naas_abi.apps.nexus.apps.api.app.services.view_as.active import viewing
from naas_abi.apps.nexus.apps.api.app.services.work.coordinator_labels import (
    WorkspaceNames,
    get_workspace_names,
    name_own,
)
from naas_abi_core.engine.call_context import current_call_context, use_call_context
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    AgentSessionError,
    AgentSessions,
    Answer,
    Session,
    SessionNotFoundError,
    SessionState,
)
from naas_abi_core.services.agent_session.LoginPorts import LoginNotFoundError
from naas_abi_core.services.agent_session.MachinePorts import MachineNotFoundError
from naas_abi_core.services.agent_session.paste_files import (
    FILE_CHUNK_BYTES,
    max_file_bytes_of,
)
from naas_abi_core.services.iam.IAMPorts import IIAMService, PermissionDeniedError
from naas_abi_core.services.source_control.repo_access import (
    RepositoryAccessRefused,
    grant_repository_access,
)
from naas_abi_core.services.source_control.SourceControlPorts import SourceControlError
from naas_abi_core.services.source_control.SourceControlService import SourceControlService
from pydantic import BaseModel, ConfigDict, Field
from starlette.datastructures import UploadFile
from starlette.requests import HTTPConnection

FEATURE = "agent_session"
T = TypeVar("T")

router = APIRouter(dependencies=[Depends(get_current_user_required)], route_class=KernelRoute)

# What every 404 says: a session that does not exist, one the caller may not see,
# a feature that is not offered and a service that is off look the same.
NOT_FOUND = "Not found"


def _not_found() -> HTTPException:
    return HTTPException(status_code=404, detail=NOT_FOUND)


# -- the service -------------------------------------------------------------------


def get_agent_session_service(request: HTTPConnection) -> AgentSessions | None:
    """The engine's ``agent_session`` service, or None when it is not configured.
    A request's or a WebSocket's (the terminal)."""
    service = getattr(request.app.state, "agent_session", None)
    if service is not None:
        return service
    try:
        from naas_abi import ABIModule  # noqa: PLC0415

        services = ABIModule.get_instance().engine.services
        service = services.agent_session if services.agent_session_available() else None
    except Exception:
        return None
    if service is not None:
        request.app.state.agent_session = service
    return service


def _service(
    service: AgentSessions | None = Depends(get_agent_session_service),
) -> AgentSessions:
    if service is None:
        raise _not_found()
    return service


async def _call(fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """A call of the service in a worker thread, its errors as HTTP."""
    try:
        return await run_in_threadpool(fn, *args, **kwargs)
    except (SessionNotFoundError, MachineNotFoundError, LoginNotFoundError) as exc:
        raise _not_found() from exc
    except AgentSessionError as exc:
        raise HTTPException(
            status_code=exc.status, detail={"code": exc.code, "message": str(exc)}
        ) from exc


async def _require_feature(user: User, workspace_id: str) -> None:
    """The caller may use ``agent_session`` in ``workspace_id``, or 404."""
    if not await authz.AUTHZ.allowed("UseFeature", user=user, workspace=workspace_id, id=FEATURE):
        raise _not_found()


async def _ensure_forge_user(
    source_control: SourceControlService | None,
    iam: IIAMService | None,
    user: User,
    repository: str,
) -> None:
    """The caller's forge user, which the clone of a repository needs (its git
    token is the forge user's), and its access to ``repository``. ``source_control``
    makes it with the user's email and name, which the core service does not have;
    the access is core's rule (``grant_repository_access``): write or read as IAM
    lets the caller, granted as ``api``; nothing when IAM lets them neither (404,
    as for a repository that does not exist). Safe to repeat."""
    if source_control is None:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "SOURCE_CONTROL_UNAVAILABLE",
                "message": "This deployment has no source control: it clones no repository",
            },
        )
    if iam is None:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "AUTHORIZATION_UNAVAILABLE",
                "message": "Authorization is unavailable: no repository is cloned",
            },
        )
    email = str(user.email)
    username = _forge_username(user.name or "", email)
    try:
        await run_in_threadpool(
            source_control.ensure_user,
            external_id=user.id,
            email=email,
            username=username,
        )
        await run_in_threadpool(grant_repository_access, source_control, iam, repository, username)
    except RepositoryAccessRefused as exc:
        raise HTTPException(
            status_code=404,
            detail={
                "code": "REPOSITORY_NOT_FOUND",
                "message": f"Repository {repository} is not found, or you may not read it",
            },
        ) from exc
    except SourceControlError as exc:
        raise HTTPException(
            status_code=502,
            detail={
                "code": "SOURCE_CONTROL_ERROR",
                "message": "The forge did not make the caller's forge user",
            },
        ) from exc


async def _session(service: AgentSessions, user: User, session_id: str) -> Session:
    """The session, if the caller sees it and may use the feature in its workspace."""
    if viewing():
        raise _not_found()  # the person's sessions are private to them
    try:
        session = await _call(service.get, session_id)
    except PermissionDeniedError as exc:
        # A session the caller may not read is one it does not see (a level that
        # caps ``service:agent_session`` leaves it out of the list too): a 404,
        # whatever the feature. A write the caller may not do stays a 403.
        raise _not_found() from exc
    await _require_feature(user, session.workspace_id)
    return session


# -- shapes ------------------------------------------------------------------------


async def _titled(names: WorkspaceNames, sessions: list[Session]) -> list[dict[str, Any]]:
    """``session_json`` of each, a work coordinator's title naming its workspace by
    its name rather than its id. Only the session's own workspace is named (a
    session runs in a workspace its start was allowed in): a title its owner chose
    names no other workspace."""
    shown = [session_json(session) for session in sessions]
    titled = await name_own(names, [(s.title or "", s.workspace_id) for s in sessions])
    for item, title in zip(shown, titled, strict=True):
        if isinstance(item["title"], str):
            item["title"] = title
    return shown


def session_json(session: Session) -> dict[str, Any]:
    agent, settings = session.agent, session.agent_settings
    return {
        "id": session.id,
        "owner": session.owner,
        "workspace_id": session.workspace_id,
        "profile_id": session.profile_id,
        "title": session.title,
        "state": session.state.value,
        "mode": session.mode,
        "agent": None
        if agent is None
        else {
            "name": agent.name,
            "version": agent.version,
            "protocol_version": agent.protocol_version,
            "load_session": agent.load_session,
        },
        # The program, the model and the effort its agent works with, as the
        # ``agent_settings`` event gives them (None: not known).
        "settings": None if settings is None else settings.told(),
        # The context and the cost its program last reported (None: not known).
        "usage": None if session.usage is None else asdict(session.usage),
        # How its last turn ended: "error" after one that failed, when its state
        # is "idle" as after one that worked (None: not known).
        "last_stop_reason": session.last_stop_reason,
        # The task it was started for: its number, and the stage and the agent at
        # the start, as people read them (None: for no task, or not known).
        "started_for": None if session.started_for is None else asdict(session.started_for),
        "current_turn_id": session.current_turn_id,
        "open_requests": [
            {"request_id": request_id, "kind": kind} for request_id, kind in session.open_requests
        ],
        "last_seq": session.last_seq,
        "created_at": session.created_at.isoformat(),
        "updated_at": session.updated_at.isoformat(),
        "last_activity_at": session.last_activity_at.isoformat(),
        "machine_id": session.machine_id,
        "direct": session.direct,
        "environment_id": session.environment_id,
        "repository": session.repository,
        "branch": session.branch,
        # The branches it was cut from, when the start made it (else empty).
        "cut_from": list(session.cut_from),
        # What its agent runs on: "organisation" or a login id, never a value.
        "credential": session.credential,
        # A usage limit: no login of its owner had room; it continues by
        # itself at this time (None: it does not wait).
        "usage_wait_until": None
        if session.usage_wait is None
        else session.usage_wait.until.isoformat(),
        # While taken over: who holds the agent in its TUI, and since when.
        "lease": None
        if session.lease is None
        else {"holder": session.lease.holder, "since": session.lease.since.isoformat()},
    }


class TextBlock(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["text"] = "text"
    text: str = Field(min_length=1)


class ResourceLinkBlock(BaseModel):
    """A link to a file of the session, as ``POST /{id}/files`` gave it. The
    service checks that it points into the session's own paste folder."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["resource_link"]
    uri: str = Field(min_length=1, max_length=4096)
    name: str = Field(min_length=1, max_length=255)
    mimeType: str | None = Field(default=None, max_length=127)  # noqa: N815 - ACP's key
    size: int | None = Field(default=None, ge=0)


# A prompt says something: an empty text, or no block, is a 422. Links only
# are a prompt too.
Content = (
    Annotated[str, Field(min_length=1)]
    | Annotated[list[TextBlock | ResourceLinkBlock], Field(min_length=1)]
)


def _content(content: Content) -> str | list[dict[str, Any]]:
    if isinstance(content, str):
        return content
    return [block.model_dump(exclude_none=True) for block in content]


class StartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workspace_id: str = Field(min_length=1, max_length=256)
    profile_id: str = Field(min_length=1, max_length=256)
    title: str | None = Field(default=None, max_length=512)
    prompt: Content | None = None
    # One of the caller's enrolled machines; none: ABI (hosted).
    machine_id: str | None = Field(default=None, min_length=1, max_length=256)
    # Ask to run directly as the caller on that machine (else in its sandbox).
    direct: bool = False
    # Clone this repository (<owner>/<name> of the platform's forge) into the
    # session's sandbox, on this branch (checked out, or made). The service
    # checks both names.
    repository: str | None = Field(default=None, min_length=3, max_length=201)
    branch: str | None = Field(default=None, min_length=1, max_length=200)
    # A ``branch`` that the repository does not have is made from the first of
    # these that it has (none given: from the default branch).
    cut_from: list[Annotated[str, Field(min_length=1, max_length=200)]] = Field(
        default_factory=list, max_length=4
    )
    # What the agent runs on: "organisation" or one of the caller's login ids.
    credential: str | None = Field(default=None, min_length=1, max_length=128)
    # The effort of its agent (a level of the program); none: its profile's.
    effort: str | None = Field(default=None, min_length=1, max_length=32)


class ResumeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # As a start's; none: the session's own, else the caller's order.
    credential: str | None = Field(default=None, min_length=1, max_length=128)


class PromptRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: Content


class TakeOverRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # During a turn: cancel it (else TURN_RUNNING).
    cancel_turn: bool = False


class AnswerRequest(BaseModel):
    """A permission takes ``option_id``; a question takes ``action`` (and, on
    ``accept``, ``content``, the form's values)."""

    model_config = ConfigDict(extra="forbid")

    option_id: str | None = Field(default=None, min_length=1, max_length=256)
    action: Literal["accept", "decline", "cancel"] | None = None
    content: dict[str, Any] | None = None


# -- routes ------------------------------------------------------------------------


@router.post(
    "",
    status_code=201,
    dependencies=[
        declares("agent_session:StartSession"),
        declares("source_control:EnsureUser"),
        declares("source_control:ListContents"),
    ],
)
async def start_session(
    body: StartRequest,
    user: User = Depends(get_current_user_required),
    service: AgentSessions = Depends(_service),
    source_control: SourceControlService | None = Depends(_get_source_control_service),
    iam: IIAMService | None = Depends(get_iam),
) -> dict[str, Any]:
    """Start a session in ``workspace_id``; it is ``starting`` and the agent starts
    in the background, then takes ``prompt`` if given. With a ``repository``, the
    caller's forge user is ensured first, with the access IAM lets them have: the
    sandbox clones with its token."""
    container = await authz.AUTHZ.container_of(body.workspace_id)
    if container is None:
        raise _not_found()
    await _require_feature(user, body.workspace_id)
    prompt = _content(body.prompt) if body.prompt is not None else None
    if body.repository is not None and body.machine_id is None:
        # A repository on a machine is the service's INVALID_REQUEST: no forge
        # user for it.
        await _ensure_forge_user(source_control, iam, user, body.repository)

    def start() -> Session:
        # In the named workspace's container (the body carries it, which the identity
        # middleware does not read): the session is placed there, and its
        # ``workspace_id`` is the workspace of that container.
        with use_call_context(replace(current_call_context(), container=container)):
            return service.start(
                workspace_id=body.workspace_id,
                profile_id=body.profile_id,
                title=body.title,
                prompt=prompt,
                machine_id=body.machine_id,
                direct=body.direct,
                repository=body.repository,
                branch=body.branch,
                cut_from=tuple(body.cut_from),
                credential=body.credential,
                effort=body.effort,
            )

    return session_json(await _call(start))


@router.get("", dependencies=[declares("agent_session:ListSessions")])
async def list_sessions(
    workspace_id: str = Query(min_length=1, max_length=256),
    state: SessionState | None = None,
    repository: str | None = Query(default=None, min_length=1, max_length=201),
    branch: str | None = Query(default=None, min_length=1, max_length=200),
    cursor: str | None = Query(default=None, max_length=4096),
    limit: int = Query(default=50, ge=1, le=200),
    user: User = Depends(get_current_user_required),
    service: AgentSessions = Depends(_service),
    names: WorkspaceNames = Depends(get_workspace_names),
) -> dict[str, Any]:
    """The caller's own sessions in ``workspace_id``, newest first; with
    ``repository`` (and ``branch``), only those whose start named it. The filter
    shows nothing more: the page of a repository lists the caller's own sessions
    too. A work coordinator's title names its workspace by its name
    (``coordinator_labels``)."""
    await _require_feature(user, workspace_id)
    if viewing():
        return {"items": [], "cursor": None}
    try:
        page = await _call(
            service.list,
            workspace_id=workspace_id,
            state=state,
            repository=repository,
            branch=branch,
            cursor=cursor,
            limit=limit,
        )
    except ValueError as exc:  # a cursor of another query, or none at all
        raise HTTPException(status_code=422, detail="Invalid cursor") from exc
    return {"items": await _titled(names, page.items), "cursor": page.cursor}


@router.get("/{session_id}", dependencies=[declares("agent_session:GetSession")])
async def get_session(
    session_id: str,
    user: User = Depends(get_current_user_required),
    service: AgentSessions = Depends(_service),
    names: WorkspaceNames = Depends(get_workspace_names),
) -> dict[str, Any]:
    return (await _titled(names, [await _session(service, user, session_id)]))[0]


@router.post(
    "/{session_id}/prompt", status_code=202, dependencies=[declares("agent_session:Prompt")]
)
async def prompt_session(
    session_id: str,
    body: PromptRequest,
    user: User = Depends(get_current_user_required),
    service: AgentSessions = Depends(_service),
) -> dict[str, str]:
    """Start a turn; its id at once. A ``stopped`` session resumes first."""
    await _session(service, user, session_id)
    return {"turn_id": await _call(service.prompt, session_id, _content(body.content))}


@router.post(
    "/{session_id}/answers/{request_id}",
    status_code=204,
    dependencies=[declares("agent_session:Answer")],
)
async def answer_request(
    session_id: str,
    request_id: str,
    body: AnswerRequest,
    user: User = Depends(get_current_user_required),
    service: AgentSessions = Depends(_service),
) -> Response:
    """Answer an open permission (``option_id``) or question (``action``)."""
    await _session(service, user, session_id)  # first: with the feature off, a 404
    if (body.option_id is None) == (body.action is None):
        raise HTTPException(status_code=422, detail="Give option_id or action, not both")
    if body.content is not None and body.action != "accept":
        raise HTTPException(status_code=422, detail="Only an accept has content")
    answer = Answer(option_id=body.option_id, action=body.action, content=body.content)
    await _call(service.answer, session_id, request_id, answer)
    return Response(status_code=204)


@router.post("/{session_id}/cancel", dependencies=[declares("agent_session:Cancel")])
async def cancel_turn(
    session_id: str,
    user: User = Depends(get_current_user_required),
    service: AgentSessions = Depends(_service),
) -> dict[str, bool]:
    """Cancel the running turn; ``cancelled`` is false when none runs."""
    await _session(service, user, session_id)
    return {"cancelled": await _call(service.cancel, session_id)}


@router.post("/{session_id}/resume", dependencies=[declares("agent_session:Resume")])
async def resume_session(
    session_id: str,
    body: ResumeRequest | None = None,
    user: User = Depends(get_current_user_required),
    service: AgentSessions = Depends(_service),
) -> dict[str, str]:
    """Start the agent of a ``stopped`` session again (``session/load``), on
    the body's ``credential`` if given."""
    await _session(service, user, session_id)
    credential = body.credential if body is not None else None
    state = await _call(service.resume, session_id, credential=credential)
    return {"state": state.value}


@router.post("/{session_id}/close", dependencies=[declares("agent_session:CloseSession")])
async def close_session(
    session_id: str,
    user: User = Depends(get_current_user_required),
    service: AgentSessions = Depends(_service),
) -> dict[str, Any]:
    """Stop the agent and close the session (read only from then). Can be done again."""
    await _session(service, user, session_id)
    return session_json(await _call(service.close, session_id))


@router.post("/{session_id}/takeover", dependencies=[declares("agent_session:TakeOver")])
async def take_over(
    session_id: str,
    body: TakeOverRequest | None = None,
    user: User = Depends(get_current_user_required),
    service: AgentSessions = Depends(_service),
) -> dict[str, Any]:
    """Run the agent's own TUI in place of the agent (``taken_over``). The browser
    then opens the terminal's WebSocket. During a turn only with ``cancel_turn``."""
    await _session(service, user, session_id)
    cancel = body.cancel_turn if body is not None else False
    return session_json(await _call(service.take_over, session_id, cancel_turn=cancel))


@router.post("/{session_id}/give-back", dependencies=[declares("agent_session:TakeOver")])
async def give_back(
    session_id: str,
    user: User = Depends(get_current_user_required),
    service: AgentSessions = Depends(_service),
) -> dict[str, Any]:
    """End the TUI and give the agent back its keyboard: it starts again on the
    same ACP session, and the TUI's turns become events (``source: terminal``)."""
    await _session(service, user, session_id)
    return session_json(await _call(service.give_back, session_id))


# A multipart body holds its boundaries and part headers around the file: a
# body longer than the limit by more than this cannot hold a file within it.
MULTIPART_MARGIN_BYTES = 64 * 1024
_FILE_FORM = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["file"],
                    "properties": {"file": {"type": "string", "format": "binary"}},
                }
            }
        },
    }
}


def _file_too_big(limit: int) -> HTTPException:
    return HTTPException(
        status_code=413,
        detail={"code": "FILE_TOO_BIG", "message": f"A file has at most {limit} bytes"},
    )


@router.post(
    "/{session_id}/files",
    status_code=201,
    dependencies=[declares("agent_session:AddFile")],
    openapi_extra=_FILE_FORM,
)
async def add_file(
    session_id: str,
    request: Request,
    user: User = Depends(get_current_user_required),
    service: AgentSessions = Depends(_service),
) -> dict[str, Any]:
    """Write one file (the multipart part ``file``) into the session's sandbox;
    its ``resource_link`` block, for a next prompt. Every state but ``closed``
    and ``failed``: on ``stopped``, no agent starts. The body is read only after
    the session check and, by its ``Content-Length``, the size check."""
    await _session(service, user, session_id)
    limit = max_file_bytes_of(service)
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit + MULTIPART_MARGIN_BYTES:
        raise _file_too_big(limit)
    try:
        form = await request.form(max_files=1, max_fields=0)
    except Exception:  # noqa: BLE001 - a body that is not one file part
        raise HTTPException(
            status_code=422,
            detail={"code": "INVALID_REQUEST", "message": "Send one file, as the part 'file'"},
        ) from None
    try:
        file = form.get("file")
        if not isinstance(file, UploadFile):
            raise HTTPException(
                status_code=422,
                detail={"code": "INVALID_REQUEST", "message": "Send one file, as the part 'file'"},
            )
        source = file.file
        size = file.size
        if size is None:  # a parser that did not count it: count it here
            source.seek(0, 2)
            size = source.tell()
        if size > limit:
            raise _file_too_big(limit)
        source.seek(0)
        # In pieces from the spooled upload: the service, or its NATS upload,
        # never holds the whole file.
        pieces = iter(partial(source.read, FILE_CHUNK_BYTES), b"")
        return await _call(
            partial(
                service.add_file,
                session_id,
                name=file.filename or "",
                content_type=file.content_type,
                data=pieces,
                size=size,
            )
        )
    finally:
        await form.close()  # its spooled file goes


@router.get("/{session_id}/events", dependencies=[declares("agent_session:ReadEvents")])
async def list_events(
    session_id: str,
    after_seq: int = Query(default=0, ge=0, le=sse.MAX_SEQ),
    limit: int = Query(default=100, ge=1, le=500),
    user: User = Depends(get_current_user_required),
    service: AgentSessions = Depends(_service),
) -> dict[str, Any]:
    """A page of stored events after ``after_seq``, in ``seq`` order."""
    await _session(service, user, session_id)
    events = await _call(service.events, session_id, after_seq=after_seq, limit=limit)
    return {"items": [sse.event_json(e) for e in events]}


@router.get("/{session_id}/stream", dependencies=[declares("agent_session:ReadEvents")])
async def stream_events(
    session_id: str,
    after_seq: int | None = Query(default=None, ge=0, le=sse.MAX_SEQ),
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID", max_length=32),
    user: User = Depends(get_current_user_required),
    service: AgentSessions = Depends(_service),
) -> StreamingResponse:
    """The events after ``Last-Event-ID`` (else ``after_seq``, else 0) as SSE: the
    stored ones, then the live ones. It ends after the last event of a closed
    session; a client that goes away changes nothing in the turn."""
    await _session(service, user, session_id)
    start = sse.start_seq(last_event_id, after_seq)
    if not sse.OPEN_STREAMS.take(sse.MAX_OPEN_STREAMS):
        raise HTTPException(
            status_code=503,
            detail={"code": "CAPACITY", "message": "Too many open event streams"},
        )
    try:
        stream = await _call(service.stream, session_id, after_seq=start)
    except BaseException:
        sse.OPEN_STREAMS.give_back()
        raise
    return StreamingResponse(
        sse.SseBody(stream).events(), media_type="text/event-stream", headers=sse.SSE_HEADERS
    )


__all__ = ["router", "get_agent_session_service"]
