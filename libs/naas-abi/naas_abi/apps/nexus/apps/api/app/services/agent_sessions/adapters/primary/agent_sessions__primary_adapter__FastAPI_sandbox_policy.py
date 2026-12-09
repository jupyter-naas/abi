"""Sandbox policies and access requests over HTTP, under ``/api/agent-sessions``.

The hosts an agent's sandbox may reach, set for an organisation (the floor)
and for a workspace, and the access requests of the sandboxes (a connection a
sandbox denied, which an approver answers). The core ``agent_session``
service holds them (its ``sandbox_policy`` and ``access_requests`` packages);
these routes call it, in process or over NATS (its NATS client).

* ``GET``/``PUT /sandbox-policy/organizations/{org_id}``: the organisation's
  document: ``blocked``, ``may_allow`` (the boundary; empty: none),
  ``allowed``, ``access_requests`` (on or off) and ``direct_on_machines``
  (whether an agent may run directly as its user, with no sandbox, on the
  user's own enrolled machine; off unless set; a ``PUT`` without it turns
  it off). Each change of it is in the activity log
  (``sandbox_policy.updated``, its ``summary``).
* ``GET``/``PUT /sandbox-policy/workspaces/{workspace_id}``: the workspace's
  document: ``allowed`` and ``blocked``.
* ``GET /sandbox-policy/workspaces/{workspace_id}/effective``: what its
  sandboxes get (the composed rules), and the entries left out with their
  reason (``blocked``, ``outside_boundary``, ``host``: it reaches the host
  that the sandbox runs on).
* ``GET /access-requests?workspace_id=[&state=&cursor=&limit=]``: the access
  requests of the workspace's sandboxes, newest first.
* ``POST /access-requests/{request_id}/answer?workspace_id=``: ``{session_id,
  decision: approve | reject, scope: sandbox | workspace}``.
* ``GET /{session_id}/access-rights``: what the caller may answer in the
  session (its access request card): ``approve``, ``allow_in_workspace``,
  ``reject``.

A ``GET`` of a document also gives ``rights``: whether the caller may change
it (``update``) and answer the access requests there (``approve``). A ``PUT``
takes ``if_version``, the version read (0: none stored yet): a document that
changed since is ``SANDBOX_POLICY_CONFLICT`` (409). An entry the service
refuses is ``INVALID_REQUEST`` (422) with its message, for example an entry
outside the organisation's boundary, or one that the organisation blocks. The
answer of a ``PUT`` counts the sandboxes updated, failed and still pending.

**The container** of each call is the organisation's or the workspace's that
the route names (``abi:nexus:organization/O``, ``.../nexus:workspace/W``),
never a body field: a body has no ``container``. The service checks IAM on
that container's ``agent_session:sandbox_policy/-``: ``GetSandboxPolicy``,
``UpdateSandboxPolicy``, ``ApproveAccess``. A refusal is a 403; a request or a
session that the caller does not see is a 404. An answer is made in the
workspace's container: the service answers only a request of a sandbox of that
workspace (its own projects included).

**Off unless** the engine has the service and the feature ``agent_session`` is
offered: in the workspace, for the caller (``nexus:UseFeature``); at the
organisation, by its offer ("<O> access") and the deployment. Else every route
is a 404.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Any, Literal, TypeVar

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.concurrency import run_in_threadpool
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
    User,
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.adapters.primary.agent_sessions__primary_adapter__FastAPI import (  # noqa: E501
    FEATURE,
    _call,
    _not_found,
    _require_feature,
    _service,
    _session,
)
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.adapters.primary.coding_environment__primary_adapter__guard import (  # noqa: E501
    KernelRoute,
)
from naas_abi.apps.nexus.apps.api.app.services.iam import authz, runtime
from naas_abi.apps.nexus.apps.api.app.services.iam.guards import declares
from naas_abi.apps.nexus.apps.api.app.services.iam.names import ORGANIZATION
from naas_abi.apps.nexus.apps.api.app.services.iam.names import SERVICE as NEXUS
from naas_abi_core.engine.call_context import (
    call_subject,
    current_call_context,
    use_call_context,
)
from naas_abi_core.services.agent_session.access_requests.AccessRequestPorts import (
    AccessRequest,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import AgentSessions
from naas_abi_core.services.agent_session.iam_catalog import SANDBOX_POLICY, SERVICE
from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
    MAX_BINARIES,
    MAX_ENTRIES,
    MAX_HOST,
    MAX_NOTE,
    MAX_PATH,
    AllowedHost,
    EffectiveSandboxPolicy,
    HostPattern,
    PolicyRule,
    SandboxPolicyDocument,
    placement_of,
)
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError, ResourceNotFoundError
from naas_abi_core.services.iam.names import action_name, resource_name
from pydantic import BaseModel, ConfigDict, Field

T = TypeVar("T")

router = APIRouter(dependencies=[Depends(get_current_user_required)], route_class=KernelRoute)

WorkspaceId = Query(min_length=1, max_length=256)
# An organisation id names a container: the same bound as a workspace id.
MAX_ID = 256


# -- where -------------------------------------------------------------------------


async def _workspace(user: User, workspace_id: str) -> str:
    """The container of ``workspace_id``, once the caller may use the feature
    there; a workspace that does not exist is a 404, as a refusal."""
    container = await authz.AUTHZ.container_of(workspace_id)
    if container is None:
        raise _not_found()
    await _require_feature(user, workspace_id)
    return container


async def _organization(org_id: str) -> str:
    """The container of ``org_id``, as IAM registered it, once its offer has
    the feature (and the deployment does); else a 404, as for an organisation
    that IAM does not know. Who may read or change its document is the
    service's IAM check, on that container."""
    if not org_id or len(org_id) > MAX_ID or not authz.feature_exists(FEATURE):
        raise _not_found()
    container = await run_in_threadpool(runtime.iam().container, NEXUS, ORGANIZATION, org_id)
    if container is None:
        raise _not_found()
    offer = await authz.AUTHZ.offer_of(container)
    if offer is not None and FEATURE not in offer.features:
        raise _not_found()
    return container


async def _in(where: str, fn: Callable[..., T], /, *args: Any, **kwargs: Any) -> T:
    """``fn`` in the container ``where``, its errors as HTTP: a kernel refusal
    is a 403, a resource the caller does not see a 404."""

    def run() -> T:
        with use_call_context(replace(current_call_context(), container=where)):
            return fn(*args, **kwargs)

    try:
        return await _call(run)
    except PermissionDeniedError as exc:
        raise HTTPException(
            status_code=403,
            detail={"code": "FORBIDDEN", "message": "You may not do this here"},
        ) from exc
    except ResourceNotFoundError as exc:
        raise _not_found() from exc


async def _rights(container: str, **actions: str) -> dict[str, bool]:
    """Whether the caller may perform each action on the sandbox policy of
    ``container`` (IAM, as the call's context gives the caller): what a page
    shows, never what the service allows (it checks each call itself)."""
    resource = resource_name(SERVICE, SANDBOX_POLICY, kind="singleton", container=container)

    def run() -> dict[str, bool]:
        found: dict[str, bool] = {}
        with use_call_context(replace(current_call_context(), container=container)):
            iam = runtime.iam()
            for key, action in actions.items():
                try:
                    found[key] = bool(iam.authorize(action_name(SERVICE, action), resource).allowed)
                except Exception:  # noqa: BLE001 - an action IAM cannot decide: not shown
                    found[key] = False
        return found

    return await run_in_threadpool(run)


# -- shapes ------------------------------------------------------------------------


def _allowed_json(entry: AllowedHost) -> dict[str, Any]:
    return {
        "host": entry.host,
        "port": entry.port,
        "binaries": list(entry.binaries),
        "protocol": entry.protocol,
        "access": entry.access,
        "note": entry.note,
    }


def _pattern_json(entry: HostPattern) -> dict[str, Any]:
    return {"host": entry.host, "port": entry.port}


def policy_json(document: SandboxPolicyDocument) -> dict[str, Any]:
    return {
        "container": document.container,
        "level": placement_of(document.container).level,
        "allowed": [_allowed_json(e) for e in document.allowed],
        "blocked": [_pattern_json(e) for e in document.blocked],
        "may_allow": [_pattern_json(e) for e in document.may_allow],
        "access_requests": document.access_requests,
        "direct_on_machines": document.direct_on_machines,
        "version": document.version,
        "updated_by": document.updated_by or None,
        "updated_at": document.updated_at.isoformat() if document.updated_at else None,
    }


def _rule_json(rule: PolicyRule) -> dict[str, Any]:
    return {
        "name": rule.name,
        "host": rule.host,
        "port": rule.port,
        "binaries": list(rule.binaries),
        "protocol": rule.protocol,
        "access": rule.access,
        "source": rule.source,
        "note": rule.note,
    }


def effective_json(effective: EffectiveSandboxPolicy) -> dict[str, Any]:
    policy = effective.policy
    return {
        "container": effective.container,
        "hash": policy.hash,
        "rules": [_rule_json(r) for r in policy.rules],
        "inactive": [
            {"rule": _rule_json(i.rule), "reason": i.reason, "detail": i.detail}
            for i in policy.inactive
        ],
    }


def access_request_json(request: AccessRequest) -> dict[str, Any]:
    placement = request.placement
    return {
        "id": request.id,
        "session_id": request.session_id,
        "sandbox_id": request.sandbox_id,
        "container": request.container,
        "organization": placement.organization or None,
        "workspace": placement.workspace or None,
        "project": placement.project or None,
        "host": request.host,
        "port": request.port,
        "binary": request.binary,
        "protocol": request.protocol,
        "access": request.access,
        "rule": dict(request.rule),
        "state": request.state,
        "reason": request.reason or None,
        "decided_by": request.decided_by or None,
        "scope": request.scope or None,
        "owner": request.owner,
        "created_at": request.created_at.isoformat() if request.created_at else None,
        "updated_at": request.updated_at.isoformat() if request.updated_at else None,
        "decided_at": request.decided_at.isoformat() if request.decided_at else None,
    }


class AllowedIn(BaseModel):
    """An ``allowed`` entry. The service checks the host, the port and the
    binaries, and gives each refusal its message."""

    model_config = ConfigDict(extra="forbid")

    host: str = Field(min_length=1, max_length=MAX_HOST)
    port: int = 443
    binaries: list[str] = Field(default_factory=list, max_length=MAX_BINARIES)
    protocol: Literal["rest", "tcp"] = "rest"
    access: Literal["read-only", "read-write", "full"] = "read-write"
    note: str = Field(default="", max_length=MAX_NOTE)

    def entry(self) -> AllowedHost:
        if any(len(b) > MAX_PATH for b in self.binaries):
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "INVALID_REQUEST",
                    "message": f"A binary path has at most {MAX_PATH} characters",
                },
            )
        return AllowedHost(
            host=self.host,
            port=self.port,
            binaries=tuple(self.binaries),
            protocol=self.protocol,
            access=self.access,
            note=self.note,
        )


class PatternIn(BaseModel):
    """A ``blocked`` or a ``may_allow`` entry: a host pattern, and a port (none:
    every port)."""

    model_config = ConfigDict(extra="forbid")

    host: str = Field(min_length=1, max_length=MAX_HOST)
    port: int | None = None

    def entry(self) -> HostPattern:
        return HostPattern(host=self.host, port=self.port)


class WorkspacePolicyIn(BaseModel):
    """A workspace's document. ``if_version``: the version read (0: none stored
    yet)."""

    model_config = ConfigDict(extra="forbid")

    allowed: list[AllowedIn] = Field(default_factory=list, max_length=MAX_ENTRIES)
    blocked: list[PatternIn] = Field(default_factory=list, max_length=MAX_ENTRIES)
    if_version: int | None = Field(default=None, ge=0)


class OrganizationPolicyIn(WorkspacePolicyIn):
    """The organisation's document, the floor: also the boundary and the
    switch of the access requests."""

    may_allow: list[PatternIn] = Field(default_factory=list, max_length=MAX_ENTRIES)
    access_requests: bool = True
    # Direct mode on the people's enrolled machines: off unless sent.
    direct_on_machines: bool = False


class AnswerAccessIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1, max_length=256)
    decision: Literal["approve", "reject"]
    # This sandbox only (a grant of its policy), or the workspace's allowed list.
    scope: Literal["sandbox", "workspace"] = "sandbox"


def _document(container: str, body: WorkspacePolicyIn) -> SandboxPolicyDocument:
    document = SandboxPolicyDocument(
        container=container,
        allowed=tuple(e.entry() for e in body.allowed),
        blocked=tuple(e.entry() for e in body.blocked),
    )
    if isinstance(body, OrganizationPolicyIn):
        document = document.but(
            may_allow=tuple(e.entry() for e in body.may_allow),
            access_requests=body.access_requests,
            direct_on_machines=body.direct_on_machines,
        )
    return document


async def _put(service: AgentSessions, container: str, body: WorkspacePolicyIn) -> dict[str, Any]:
    update = await _in(
        container,
        service.update_sandbox_policy,
        _document(container, body),
        container=container,
        if_version=body.if_version,
    )
    return {
        "policy": policy_json(update.document),
        "sandboxes": {
            "updated": update.updated,
            "failed": update.failed,
            "pending": update.pending,
        },
    }


async def _get(service: AgentSessions, container: str) -> dict[str, Any]:
    document = await _in(container, service.get_sandbox_policy, container=container)
    rights = await _rights(container, update="UpdateSandboxPolicy", approve="ApproveAccess")
    return {"policy": policy_json(document), "rights": rights}


# -- the organisation ----------------------------------------------------------------


@router.get(
    "/sandbox-policy/organizations/{org_id}",
    dependencies=[declares("agent_session:GetSandboxPolicy")],
)
async def get_organization_policy(
    org_id: str,
    service: AgentSessions = Depends(_service),
) -> dict[str, Any]:
    """The organisation's sandbox policy (the floor); version 0 when none is
    stored."""
    return await _get(service, await _organization(org_id))


@router.put(
    "/sandbox-policy/organizations/{org_id}",
    dependencies=[declares("agent_session:UpdateSandboxPolicy")],
)
async def put_organization_policy(
    org_id: str,
    body: OrganizationPolicyIn,
    service: AgentSessions = Depends(_service),
) -> dict[str, Any]:
    """Replace the organisation's sandbox policy, then write the policy of each
    live sandbox of its workspaces."""
    return await _put(service, await _organization(org_id), body)


# -- the workspace -------------------------------------------------------------------


@router.get(
    "/sandbox-policy/workspaces/{workspace_id}",
    dependencies=[declares("agent_session:GetSandboxPolicy")],
)
async def get_workspace_policy(
    workspace_id: str,
    user: User = Depends(get_current_user_required),
    service: AgentSessions = Depends(_service),
) -> dict[str, Any]:
    """The workspace's own sandbox policy; version 0 when none is stored."""
    return await _get(service, await _workspace(user, workspace_id))


@router.put(
    "/sandbox-policy/workspaces/{workspace_id}",
    dependencies=[declares("agent_session:UpdateSandboxPolicy")],
)
async def put_workspace_policy(
    workspace_id: str,
    body: WorkspacePolicyIn,
    user: User = Depends(get_current_user_required),
    service: AgentSessions = Depends(_service),
) -> dict[str, Any]:
    """Replace the workspace's sandbox policy (not the floor), then write the
    policy of each of its live sandboxes. ``may_allow`` and
    ``access_requests`` are the organisation's: a body with them is a 422."""
    return await _put(service, await _workspace(user, workspace_id), body)


@router.get(
    "/sandbox-policy/workspaces/{workspace_id}/effective",
    dependencies=[declares("agent_session:GetSandboxPolicy")],
)
async def get_workspace_effective_policy(
    workspace_id: str,
    user: User = Depends(get_current_user_required),
    service: AgentSessions = Depends(_service),
) -> dict[str, Any]:
    """What the workspace's sandboxes get before their own grants: the rules,
    and the entries left out with their reason."""
    container = await _workspace(user, workspace_id)
    effective = await _in(container, service.effective_sandbox_policy, container=container)
    return effective_json(effective)


# -- access requests -----------------------------------------------------------------


@router.get("/access-requests", dependencies=[declares("agent_session:ApproveAccess")])
async def list_access_requests(
    workspace_id: str = WorkspaceId,
    state: Literal["pending", "approved", "rejected", "refused", "closed"] | None = None,
    cursor: str | None = Query(default=None, max_length=4096),
    limit: int = Query(default=50, ge=1, le=200),
    user: User = Depends(get_current_user_required),
    service: AgentSessions = Depends(_service),
) -> dict[str, Any]:
    """The access requests of the workspace's sandboxes, newest first."""
    container = await _workspace(user, workspace_id)
    try:
        page = await _in(
            container,
            service.list_access_requests,
            container=container,
            state=state,
            cursor=cursor,
            limit=limit,
        )
    except ValueError as exc:  # a cursor of another query, or none at all
        raise HTTPException(status_code=422, detail="Invalid cursor") from exc
    return {"items": [access_request_json(r) for r in page.items], "cursor": page.cursor}


@router.post(
    "/access-requests/{request_id}/answer",
    dependencies=[declares("agent_session:ApproveAccess")],
)
async def answer_access_request(
    request_id: str,
    body: AnswerAccessIn,
    workspace_id: str = WorkspaceId,
    user: User = Depends(get_current_user_required),
    service: AgentSessions = Depends(_service),
) -> dict[str, Any]:
    """Approve (for this sandbox, or for the workspace: its allowed list) or
    reject one access request of a sandbox of the workspace. The session's
    owner may reject; an approval needs ``ApproveAccess``. Answered already:
    ``ACCESS_REQUEST_NOT_OPEN`` (409)."""
    container = await _workspace(user, workspace_id)
    answered = await _in(
        container,
        service.answer_access,
        body.session_id,
        request_id,
        approve=body.decision == "approve",
        scope=body.scope,
    )
    return access_request_json(answered)


@router.get(
    "/{session_id}/access-rights",
    dependencies=[declares("agent_session:GetSession")],
)
async def session_access_rights(
    session_id: str,
    user: User = Depends(get_current_user_required),
    service: AgentSessions = Depends(_service),
) -> dict[str, bool]:
    """What the caller may answer of the session's access requests:
    ``approve`` (``ApproveAccess`` on the session's container),
    ``allow_in_workspace`` (``UpdateSandboxPolicy`` on its workspace's too)
    and ``reject`` (the session's owner, or an approver)."""
    session = await _session(service, user, session_id)
    workspace = await authz.AUTHZ.container_of(session.workspace_id)
    approve = (
        (await _rights(session.container, approve="ApproveAccess"))["approve"]
        if session.container
        else False
    )
    widen = (
        (await _rights(workspace, update="UpdateSandboxPolicy"))["update"]
        if workspace is not None
        else False
    )
    return {
        "approve": approve,
        "allow_in_workspace": approve and widen,
        # The owner as the service checks it: the call's subject (its IAM principal).
        "reject": approve or (call_subject() or "") == session.owner,
    }


__all__ = ["router"]
