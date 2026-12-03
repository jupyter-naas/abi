"""Enrolled machines over HTTP: ``/api/machines``.

The machine routes of the core ``agent_session`` service (``AgentSessions.machines``,
``naas_abi_core.services.agent_session.MachineService``). A machine is one of a
person's computers that runs ``abi-node``: it enrols with a one-time code made
here, and gets a service account (``machine/<name>-<suffix>``) and one key.

* ``POST /codes``: a code for the caller's next machine (``XXXX-XXXX``, single
  use, 10 minutes, at most 5 open). A session only: an API key makes no code
  (``credentials.SESSION_ONLY_PREFIXES``), as it makes no key.
* ``POST /enrol``: the node's enrolment. No session and no key: the code is the
  credential. The route calls the service as ``api`` (a first party, the only
  caller the service takes an enrolment from). Failed codes count against the
  caller's address (``rate_limit_ip_attempts`` a window), and every failed code
  gets the same answer, whether it is wrong, used or expired. The answer holds
  the key (this one time), the machine, the NATS URL (``wss://<api host>/nats``,
  from ``api_url``) and the subject prefix of the node.
* ``GET /``: the caller's machines (``?all=true``: everyone's, for the platform
  admin; for another caller the service keeps none). ``GET /{id}``,
  ``DELETE /{id}``: one machine; the removal revokes its keys and cuts its node
  off the broker.

Off unless both are true; else every route is a 404:

* the engine has the service (``services.agent_session`` is configured);
* the platform offers the feature ``agent_session`` (``feature_exists``). A
  machine is the person's own, in no workspace: the platform's offer is the one
  that applies.

The service decides who sees a machine (``agent_session:*`` on
``machine/<owner>/<id>``, checked inside it as ``api`` for the signed-in user):
one it does not show the caller is a 404, and so is one of another user. In a view
(``view_as``), the person's machines are private: the list is empty, a machine
is a 404 and no code is made.

The service is synchronous: each call runs in a worker thread.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any, TypeVar
from urllib.parse import urlsplit, urlunsplit

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
    User,
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.core.config import settings
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.adapters.primary.agent_sessions__primary_adapter__FastAPI import (  # noqa: E501
    get_agent_session_service,
)
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.adapters.primary.coding_environment__primary_adapter__guard import (  # noqa: E501
    KernelRoute,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import feature_exists
from naas_abi.apps.nexus.apps.api.app.services.iam.guards import declares
from naas_abi.apps.nexus.apps.api.app.services.rate_limit import (
    ensure_under_limit,
    get_rate_limit_identifier,
    record_attempt,
)
from naas_abi.apps.nexus.apps.api.app.services.view_as.active import viewing
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    AgentSessionError,
    AgentSessions,
)
from naas_abi_core.services.agent_session.MachinePorts import (
    MAX_FACT,
    MAX_NAME,
    EnrolRefusedError,
    Machine,
)
from naas_abi_core.services.iam.IAMPorts import ResourceNotFoundError
from pydantic import BaseModel, Field

FEATURE = "agent_session"
ENROL_ENDPOINT = "/api/machines/enrol"
# What a node needs to reach the broker: the API's host, over TLS, at this path.
NATS_PATH = "/nats"
NOT_FOUND = "Not found"
T = TypeVar("T")

router = APIRouter(route_class=KernelRoute)


def _not_found() -> HTTPException:
    return HTTPException(status_code=404, detail=NOT_FOUND)


def _service(
    service: AgentSessions | None = Depends(get_agent_session_service),
) -> AgentSessions:
    """The engine's service, while the platform offers the feature; else 404."""
    if service is None or not feature_exists(FEATURE):
        raise _not_found()
    return service


async def _call(fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """A call of the service in a worker thread, its errors as HTTP."""
    try:
        return await run_in_threadpool(fn, *args, **kwargs)
    except ResourceNotFoundError as exc:
        raise _not_found() from exc
    except AgentSessionError as exc:
        raise HTTPException(
            status_code=exc.status, detail={"code": exc.code, "message": str(exc)}
        ) from exc


def nats_url(api_url: str | None = None) -> str:
    """The broker's URL for a node: the API's own host, ``wss`` (``ws`` for a
    local ``http`` API), at ``/nats``."""
    parts = urlsplit(api_url or settings.api_url)
    scheme = "ws" if parts.scheme == "http" else "wss"
    return urlunsplit((scheme, parts.netloc, NATS_PATH, "", ""))


# -- the bodies ----------------------------------------------------------------------


class MachineOut(BaseModel):
    id: str
    owner: str
    name: str
    account_id: str
    account_name: str
    subject_prefix: str
    os: str
    arch: str
    node_version: str
    direct_allowed: bool
    state: str
    online: bool
    created_at: datetime
    last_seen_at: datetime | None = None
    removed_at: datetime | None = None

    @classmethod
    def of(cls, machine: Machine) -> MachineOut:
        return cls(
            id=machine.id,
            owner=machine.owner,
            name=machine.name,
            account_id=machine.account_id,
            account_name=machine.account_name,
            subject_prefix=machine.subject_prefix,
            os=machine.os,
            arch=machine.arch,
            node_version=machine.node_version,
            direct_allowed=machine.direct_allowed,
            state=str(machine.state),
            online=machine.online,
            created_at=machine.created_at,
            last_seen_at=machine.last_seen_at,
            removed_at=machine.removed_at,
        )


class MachineListOut(BaseModel):
    items: list[MachineOut]
    cursor: str | None = None


class EnrolCodeOut(BaseModel):
    code: str = Field(description="The code, in clear: shown this once, never stored.")
    expires_at: datetime
    api_url: str = Field(description="The API the node enrols with (abi-node enrol <api_url>).")


class EnrolIn(BaseModel):
    code: str = Field(..., min_length=1, max_length=32)
    name: str = Field(..., min_length=1, max_length=MAX_NAME)
    os: str = Field(default="", max_length=MAX_FACT)
    arch: str = Field(default="", max_length=MAX_FACT)
    node_version: str = Field(default="", max_length=MAX_FACT)


class EnrolOut(BaseModel):
    key: str = Field(description="The machine's key. Shown this once: it is not stored.")
    key_id: str
    machine_id: str
    account_name: str
    nats_url: str
    subject_prefix: str
    machine: MachineOut


# -- the routes ----------------------------------------------------------------------


@router.post(
    "/codes",
    response_model=EnrolCodeOut,
    status_code=201,
    dependencies=[declares("agent_session:EnrolMachine")],
)
async def create_enrol_code(
    current_user: User = Depends(get_current_user_required),
    service: AgentSessions = Depends(_service),
) -> EnrolCodeOut:
    if viewing():
        raise _not_found()  # a view acts for no one: it makes no code
    code = await _call(service.machines.create_enrol_code)
    return EnrolCodeOut(code=code.code, expires_at=code.expires_at, api_url=settings.api_url)


def _enrol(service: AgentSessions, body: EnrolIn) -> Any:
    with as_service_account("api"):
        return service.machines.enrol(
            body.code,
            name=body.name,
            os=body.os,
            arch=body.arch,
            node_version=body.node_version,
        )


@router.post(
    "/enrol",
    response_model=EnrolOut,
    status_code=201,
    dependencies=[declares("agent_session:EnrolMachine")],
)
async def enrol_machine(
    body: EnrolIn,
    request: Request,
    service: AgentSessions = Depends(_service),
) -> EnrolOut:
    caller = get_rate_limit_identifier(request)
    await ensure_under_limit(caller, ENROL_ENDPOINT, settings.rate_limit_ip_attempts)
    try:
        enrolment = await run_in_threadpool(_enrol, service, body)
    except EnrolRefusedError:
        # Wrong, used or expired: one answer, and one more attempt counted.
        await record_attempt(caller, ENROL_ENDPOINT)
        refused = EnrolRefusedError()
        raise HTTPException(
            status_code=refused.status,
            detail={"code": refused.code, "message": EnrolRefusedError.MESSAGE},
        ) from None
    except AgentSessionError as exc:
        raise HTTPException(
            status_code=exc.status, detail={"code": exc.code, "message": str(exc)}
        ) from exc
    machine = enrolment.machine
    return EnrolOut(
        key=enrolment.key,
        key_id=enrolment.key_id,
        machine_id=machine.id,
        account_name=machine.account_name,
        nats_url=nats_url(),
        subject_prefix=machine.subject_prefix,
        machine=MachineOut.of(machine),
    )


@router.get(
    "",
    response_model=MachineListOut,
    dependencies=[declares("agent_session:ListMachines")],
)
async def list_machines(
    everyone: bool = Query(
        False, alias="all", description="Every user's machines (platform admin)."
    ),
    include_removed: bool = Query(False),
    cursor: str | None = Query(None, max_length=4096),
    limit: int = Query(50, ge=1, le=200),
    current_user: User = Depends(get_current_user_required),
    service: AgentSessions = Depends(_service),
) -> MachineListOut:
    if viewing():
        return MachineListOut(items=[])  # the person's machines are private to them
    fn = service.machines.list_all if everyone else service.machines.list
    try:
        page = await _call(fn, cursor=cursor, limit=limit, include_removed=include_removed)
    except ValueError as exc:  # a cursor of another query, or none at all
        raise HTTPException(status_code=422, detail="Invalid cursor") from exc
    return MachineListOut(items=[MachineOut.of(m) for m in page.items], cursor=page.cursor)


@router.get(
    "/{machine_id}",
    response_model=MachineOut,
    dependencies=[declares("agent_session:GetMachine")],
)
async def get_machine(
    machine_id: str,
    current_user: User = Depends(get_current_user_required),
    service: AgentSessions = Depends(_service),
) -> MachineOut:
    if viewing():
        raise _not_found()
    return MachineOut.of(await _call(service.machines.get, machine_id))


@router.delete(
    "/{machine_id}",
    response_model=MachineOut,
    dependencies=[declares("agent_session:RemoveMachine")],
)
async def remove_machine(
    machine_id: str,
    current_user: User = Depends(get_current_user_required),
    service: AgentSessions = Depends(_service),
) -> MachineOut:
    if viewing():
        raise _not_found()
    return MachineOut.of(await _call(service.machines.remove, machine_id))
