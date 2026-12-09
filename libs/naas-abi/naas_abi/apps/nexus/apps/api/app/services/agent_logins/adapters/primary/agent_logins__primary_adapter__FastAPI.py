"""A person's own logins over HTTP: ``/api/agent-logins`` (Account › Logins).

The login routes of the core ``agent_session`` service (``AgentSessions.logins``,
``naas_abi_core.services.agent_session.LoginService``). A login is one person's
own credential for one agent kind: a Claude subscription token that the person
makes with ``claude setup-token`` on their own computer and pastes here.

* ``GET /``: the caller's logins (metadata only), their order of each kind, the
  kinds and the text a person confirms when they add a token. ``?refresh=true``
  reads each login's usage again (at most once a minute for each login).
* ``POST /``: add a login (``kind``, ``name``, ``token``, ``acknowledged``: the
  version of the text confirmed). The service checks the token with one usage
  reading, seals it and stores it; a rejected token is not stored. At most
  ``TOKEN_CHECKS_PER_MINUTE`` checks of one person in a minute (429
  ``TOO_MANY_CHECKS``, no vendor call). Adding a login and replacing a token
  need the service in this process: with a client of a remote engine, 501.
* ``PATCH /{id}``: rename it (``name``) and/or replace its token (``token``),
  in one write: a refused name or token changes nothing.
* ``DELETE /{id}``: remove it and its sealed token.
* ``PUT /order``: the order of one kind (``kind``, ``entries``).
* ``POST /{id}/usage``: read its usage again (once a minute at most).

**Never the token.** No answer, error or log line has it: the answers are
metadata only; the bodies are parsed here and a refused body is answered
without its input (FastAPI's own 422 would repeat it); the activity log never
records a body of these routes (``DEFAULT_SKIP_BODY_PATH_PREFIXES``); no route
logs its body. The token never goes in a URL.

**Who.** Each route acts for the signed-in user (``api`` on behalf of them):
the user never comes from a body. The service checks
``agent_session:*Login*`` on ``login/<owner>/<id>`` and refuses anyone but the
owner: a login of another user is a 404, whoever asks. In a view
(``view_as``), the person's logins are private: the list is empty and every
other route is a 404. A session only: an API key adds no login.

Off unless both are true; else every route is a 404:

* the engine has the service (``services.agent_session`` is configured);
* the platform offers the feature ``agent_session_logins`` (``feature_exists``).

The service is synchronous: each call runs in a worker thread.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime
from typing import Any, TypeVar

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
    User,
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.adapters.primary.agent_sessions__primary_adapter__FastAPI import (  # noqa: E501
    get_agent_session_service,
)
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.adapters.primary.coding_environment__primary_adapter__guard import (  # noqa: E501
    KernelRoute,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import feature_exists
from naas_abi.apps.nexus.apps.api.app.services.iam.guards import declares
from naas_abi.apps.nexus.apps.api.app.services.view_as.active import viewing
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    AgentSessionError,
    AgentSessions,
)
from naas_abi_core.services.agent_session.LoginPorts import (
    ACKNOWLEDGEMENT_TEXT,
    ACKNOWLEDGEMENT_VERSION,
    KINDS,
    MAX_LOGIN_NAME,
    Login,
    UsageReading,
    scrub,
)
from naas_abi_core.services.iam.IAMPorts import (
    PermissionDeniedError,
    ResourceNotFoundError,
)
from pydantic import BaseModel, ConfigDict, Field, ValidationError

FEATURE = "agent_session_logins"
NOT_FOUND = "Not found"
# The most a body of these routes may be: a token is 4,096 characters at most.
MAX_BODY = 64 * 1024
T = TypeVar("T")

router = APIRouter(dependencies=[Depends(get_current_user_required)], route_class=KernelRoute)


def _not_found() -> HTTPException:
    return HTTPException(status_code=404, detail=NOT_FOUND)


def _in_process(service: AgentSessions, method: str) -> Callable[..., Any]:
    """A call that takes a token: only on the serving engine in this process.
    A client of a remote engine has none (no subject carries a token): 501."""
    fn = getattr(service.logins, method, None)
    if not callable(fn):
        raise HTTPException(
            status_code=501,
            detail={
                "code": "LOGINS_IN_PROCESS_ONLY",
                "message": "A token is added only where the agent session "
                "service runs in this process",
            },
        )
    return fn


def _service(
    service: AgentSessions | None = Depends(get_agent_session_service),
) -> AgentSessions:
    """The engine's service, while the platform offers the feature; else 404."""
    if service is None or not feature_exists(FEATURE):
        raise _not_found()
    return service


async def _call(fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """A call of the service in a worker thread, its errors as HTTP. A
    service's message never holds a token; it is scrubbed of key forms all
    the same."""
    try:
        return await run_in_threadpool(fn, *args, **kwargs)
    except ResourceNotFoundError:
        raise _not_found() from None
    except PermissionDeniedError as exc:
        raise HTTPException(status_code=403, detail=scrub(str(exc))) from None
    except AgentSessionError as exc:
        raise HTTPException(
            status_code=exc.status,
            detail={"code": exc.code, "message": scrub(str(exc))},
        ) from None


M = TypeVar("M", bound=BaseModel)


async def _body(request: Request, model: type[M]) -> M:
    """The JSON body as ``model``, or 422 that never repeats the input."""
    raw = await request.body()
    if len(raw) > MAX_BODY:
        raise HTTPException(status_code=413, detail="Request body too large")
    try:
        data = json.loads(raw or b"{}")
        return model.model_validate(data)
    except ValidationError as exc:
        problems = [
            {"loc": list(error.get("loc", ())), "msg": error.get("msg", "")}
            for error in exc.errors(include_input=False, include_url=False)
        ]
        raise HTTPException(status_code=422, detail=problems) from None
    except ValueError:
        raise HTTPException(status_code=422, detail="The body is not JSON") from None


# -- the bodies ----------------------------------------------------------------------


class UsageWindowOut(BaseModel):
    name: str
    utilization: float
    resets_at: datetime | None = None


class UsageOut(BaseModel):
    read_at: datetime
    windows: list[UsageWindowOut]
    extra_usage: bool | None = None

    @classmethod
    def of(cls, reading: UsageReading | None) -> UsageOut | None:
        if reading is None:
            return None
        return cls(
            read_at=reading.read_at,
            windows=[
                UsageWindowOut(name=w.name, utilization=w.utilization, resets_at=w.resets_at)
                for w in reading.windows
            ],
            extra_usage=reading.extra_usage,
        )


class LoginOut(BaseModel):
    """A login's metadata: never its token, sealed or not."""

    id: str
    kind: str
    kind_label: str
    name: str
    state: str
    created_at: datetime
    updated_at: datetime
    token_set_at: datetime
    acknowledgement_version: int
    out_until: datetime | None = None
    usage: UsageOut | None = None
    usage_available: bool
    usage_checked_at: datetime | None = None

    @classmethod
    def of(cls, login: Login) -> LoginOut:
        return cls(
            id=login.id,
            kind=login.kind,
            kind_label=login.kind_label,
            name=login.name,
            state=login.state.value,
            created_at=login.created_at,
            updated_at=login.updated_at,
            token_set_at=login.token_set_at,
            acknowledgement_version=login.acknowledgement_version,
            out_until=login.out_until,
            usage=UsageOut.of(login.reading),
            usage_available=login.usage_available,
            usage_checked_at=login.usage_checked_at,
        )


class AcknowledgementOut(BaseModel):
    version: int
    text: str


class LoginListOut(BaseModel):
    logins: list[LoginOut]
    orders: dict[str, list[str]]
    kinds: dict[str, str]
    acknowledgement: AcknowledgementOut


class OrderOut(BaseModel):
    kind: str
    entries: list[str]


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AddLoginIn(_In):
    kind: str = Field(..., max_length=64)
    name: str = Field(..., min_length=1, max_length=MAX_LOGIN_NAME)
    # Checked by the service (length, no space, no line break); never echoed.
    token: str
    acknowledged: int | None = None


class ChangeLoginIn(_In):
    name: str | None = Field(default=None, min_length=1, max_length=MAX_LOGIN_NAME)
    token: str | None = None


class OrderIn(_In):
    kind: str = Field(..., max_length=64)
    entries: list[str] = Field(default_factory=list, max_length=64)


def _listing(service: AgentSessions, refresh: bool) -> LoginListOut:
    """The caller's logins; with ``refresh``, each one's usage read again
    first (the service reads each at most once a minute)."""
    found = service.logins.list_logins()
    if refresh and found.logins:
        for login in found.logins:
            try:
                service.logins.refresh_usage(login.id)
            except (AgentSessionError, ResourceNotFoundError, PermissionDeniedError):
                # Removed meanwhile, changed, or a refresh the caller may not
                # make: the list shows the last reading.
                continue
        found = service.logins.list_logins()
    return LoginListOut(
        logins=[LoginOut.of(x) for x in found.logins],
        orders={kind: list(entries) for kind, entries in found.orders.items()},
        kinds=dict(KINDS),
        acknowledgement=AcknowledgementOut(
            version=ACKNOWLEDGEMENT_VERSION, text=ACKNOWLEDGEMENT_TEXT
        ),
    )


# -- the routes ----------------------------------------------------------------------


@router.get(
    "",
    response_model=LoginListOut,
    dependencies=[declares("agent_session:ListLogins")],
)
async def list_logins(
    refresh: bool = Query(False, description="Read each login's usage again first."),
    current_user: User = Depends(get_current_user_required),
    service: AgentSessions = Depends(_service),
) -> LoginListOut:
    if viewing():
        # The person's logins are private to them.
        return LoginListOut(
            logins=[],
            orders={},
            kinds=dict(KINDS),
            acknowledgement=AcknowledgementOut(
                version=ACKNOWLEDGEMENT_VERSION, text=ACKNOWLEDGEMENT_TEXT
            ),
        )
    return await _call(_listing, service, refresh)


@router.post(
    "",
    response_model=LoginOut,
    status_code=201,
    dependencies=[declares("agent_session:CreateLogin")],
)
async def add_login(
    request: Request,
    current_user: User = Depends(get_current_user_required),
    service: AgentSessions = Depends(_service),
) -> LoginOut:
    if viewing():
        raise _not_found()
    body = await _body(request, AddLoginIn)
    login = await _call(
        _in_process(service, "add_login"),
        body.kind,
        body.name,
        body.token,
        acknowledged=body.acknowledged,
    )
    return LoginOut.of(login)


def _change(
    service: AgentSessions,
    replace_token: Callable[..., Login] | None,
    login_id: str,
    body: ChangeLoginIn,
) -> Login:
    """A rename, a token replaced, or both in one write of the service: a
    refused name or token changes nothing."""
    if body.token is not None and replace_token is not None:
        return replace_token(login_id, body.token, name=body.name)
    if body.name is not None:
        return service.logins.rename_login(login_id, body.name)
    return service.logins.get_login(login_id)


@router.patch(
    "/{login_id}",
    response_model=LoginOut,
    dependencies=[declares("agent_session:UpdateLogin")],
)
async def change_login(
    login_id: str,
    request: Request,
    current_user: User = Depends(get_current_user_required),
    service: AgentSessions = Depends(_service),
) -> LoginOut:
    if viewing():
        raise _not_found()
    body = await _body(request, ChangeLoginIn)
    replace = _in_process(service, "replace_token") if body.token is not None else None
    return LoginOut.of(await _call(_change, service, replace, login_id, body))


@router.delete(
    "/{login_id}",
    status_code=204,
    dependencies=[declares("agent_session:DeleteLogin")],
)
async def remove_login(
    login_id: str,
    current_user: User = Depends(get_current_user_required),
    service: AgentSessions = Depends(_service),
) -> Response:
    if viewing():
        raise _not_found()
    await _call(service.logins.remove_login, login_id)
    return Response(status_code=204)


@router.put(
    "/order",
    response_model=OrderOut,
    dependencies=[declares("agent_session:UpdateLogin")],
)
async def set_order(
    request: Request,
    current_user: User = Depends(get_current_user_required),
    service: AgentSessions = Depends(_service),
) -> OrderOut:
    if viewing():
        raise _not_found()
    body = await _body(request, OrderIn)
    order = await _call(service.logins.set_order, body.kind, body.entries)
    return OrderOut(kind=order.kind, entries=list(order.entries))


@router.post(
    "/{login_id}/usage",
    response_model=LoginOut,
    dependencies=[declares("agent_session:UpdateLogin")],
)
async def refresh_usage(
    login_id: str,
    current_user: User = Depends(get_current_user_required),
    service: AgentSessions = Depends(_service),
) -> LoginOut:
    if viewing():
        raise _not_found()
    return LoginOut.of(await _call(service.logins.refresh_usage, login_id))
