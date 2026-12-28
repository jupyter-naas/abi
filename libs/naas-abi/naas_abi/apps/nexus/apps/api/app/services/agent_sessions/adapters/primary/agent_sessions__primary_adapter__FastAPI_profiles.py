"""Agent profiles over HTTP: ``/api/agent-sessions/profiles``.

The profiles of the core ``agent_session`` service: the built-in ones (the
engine configuration's, read-only) and the workspace's own.

* ``GET /profiles?workspace_id=``: the profiles the caller may list, each with
  ``usable`` (the caller may start a session with it), ``model_offered``
  (the workspace offers its model) and ``terminal`` (its program has a TUI: a
  session of it may be taken over);
* ``GET /profiles/{id}?workspace_id=``: one of them;
* ``POST /profiles/{id}?workspace_id=``: a workspace profile (a workspace
  admin): its fields as the body;
* ``PATCH /profiles/{id}?workspace_id=``: the fields given change, the others
  stay; ``version`` in the body is a compare-and-set (``PROFILE_CONFLICT``,
  409, when the profile changed since);
* ``DELETE /profiles/{id}?workspace_id=[&version=]``;
* ``GET /direct-mode?workspace_id=``: ``{"organisation_allows": bool}``,
  whether the workspace's organisation allows direct mode on enrolled
  machines (its sandbox policy's ``direct_on_machines``): the start form
  offers "direct" only then, and only on a machine whose node allows it. A
  start checks both again.

This router is mounted before the sessions' router, so ``/profiles`` and
``/direct-mode`` are never read as a session id. As the sessions' routes, each is a 404 unless the engine
has the service and the caller may use the feature ``agent_session`` in the
workspace. Each call runs in the container of the workspace that
``workspace_id`` names: the service reads the workspace from that container,
never from a request field.

A body never sets what a program sets (a command, arguments, an image, an
endpoint, a provider, the program's own model id): ``INVALID_PROFILE`` (422),
with the field's name. A profile holds no secret value: ``secrets`` maps a slot
of its program to the name of a secret. The service's errors keep their code
(``PROFILE_NOT_FOUND`` 404, ``PROFILE_EXISTS`` and ``PROFILE_READ_ONLY`` 409,
``INVALID_PROFILE`` 422); an action the caller may not do is a 403.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Any, TypeVar

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Response
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
    User,
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.adapters.primary.agent_sessions__primary_adapter__FastAPI import (  # noqa: E501
    _call,
    _not_found,
    _require_feature,
    _service,
)
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.adapters.primary.coding_environment__primary_adapter__guard import (  # noqa: E501
    KernelRoute,
)
from naas_abi.apps.nexus.apps.api.app.services.iam import authz
from naas_abi.apps.nexus.apps.api.app.services.iam.guards import declares
from naas_abi_core.engine.call_context import current_call_context, use_call_context
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    AgentSessions,
    InvalidProfileError,
)
from naas_abi_core.services.agent_session.ProfilePorts import (
    SPEC_FIELDS,
    AgentProfile,
    ProfileView,
    spec_from_input,
)
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError

T = TypeVar("T")

router = APIRouter(dependencies=[Depends(get_current_user_required)], route_class=KernelRoute)

WorkspaceId = Query(min_length=1, max_length=256)
# The most a body says: a profile's prompt is bounded by the service too.
MAX_BODY_KEYS = 32


def profile_json(profile: AgentProfile) -> dict[str, Any]:
    spec = profile.spec
    return {
        "id": profile.id,
        "name": spec.name,
        "description": spec.description,
        "program": spec.program,
        "model": spec.model,
        "tools": list(spec.tools),
        "prompt": spec.prompt,
        "mode": spec.mode,
        "effort": spec.effort,
        "runs": spec.runs,
        # Slot -> the name of a secret: never a value.
        "secrets": dict(spec.secrets),
        "env": dict(spec.env),
        "builtin": profile.builtin,
        "workspace_id": profile.workspace_id,
        "version": profile.version,
        "created_by": profile.created_by,
        "created_at": profile.created_at.isoformat() if profile.created_at else None,
        "updated_at": profile.updated_at.isoformat() if profile.updated_at else None,
    }


def view_json(view: ProfileView) -> dict[str, Any]:
    return {
        **profile_json(view.profile),
        "usable": view.usable,
        "model_offered": view.model_offered,
        # Its program has a TUI: a session of it may be taken over.
        "terminal": view.terminal,
        # The kinds of a person's own login it may run on, and whether it has
        # no organisation key (a start then needs one of the person's logins).
        "logins": list(view.logins),
        "login_only": view.login_only,
    }


async def _workspace(user: User, workspace_id: str) -> str:
    """The container of ``workspace_id``, once the caller may use the feature
    there; a workspace that does not exist is a 404, as a refusal."""
    container = await authz.AUTHZ.container_of(workspace_id)
    if container is None:
        raise _not_found()
    await _require_feature(user, workspace_id)
    return container


async def _in(container: str, fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """``fn`` in ``container`` (a workspace's), its errors as HTTP."""

    def run() -> T:
        with use_call_context(replace(current_call_context(), container=container)):
            return fn(*args, **kwargs)

    try:
        return await _call(run)
    except PermissionDeniedError as exc:
        raise HTTPException(
            status_code=403,
            detail={"code": "FORBIDDEN", "message": "You may not do this in this workspace"},
        ) from exc


def _spec_input(body: dict[str, Any]) -> dict[str, Any]:
    if len(body) > MAX_BODY_KEYS:
        raise HTTPException(status_code=422, detail="Too many fields")
    return body


def _spec(body: dict[str, Any]) -> Any:
    try:
        return spec_from_input(body)
    except InvalidProfileError as exc:
        raise HTTPException(
            status_code=exc.status, detail={"code": exc.code, "message": str(exc)}
        ) from exc


@router.get("/profiles", dependencies=[declares("agent_session:ListProfiles")])
async def list_profiles(
    workspace_id: str = WorkspaceId,
    user: User = Depends(get_current_user_required),
    service: AgentSessions = Depends(_service),
) -> dict[str, Any]:
    """The built-in and workspace profiles the caller may list."""
    container = await _workspace(user, workspace_id)
    views = await _in(container, service.list_profiles, workspace_id=workspace_id)
    return {"items": [view_json(v) for v in views]}


@router.get("/direct-mode", dependencies=[declares("agent_session:ListMachines")])
async def direct_mode(
    workspace_id: str = WorkspaceId,
    user: User = Depends(get_current_user_required),
    service: AgentSessions = Depends(_service),
) -> dict[str, Any]:
    """Whether the workspace's organisation allows direct mode on enrolled machines."""
    container = await _workspace(user, workspace_id)
    allowed = await _in(container, service.direct_mode, workspace_id=workspace_id)
    return {"organisation_allows": bool(allowed)}


@router.get("/profiles/{profile_id}", dependencies=[declares("agent_session:GetProfile")])
async def get_profile(
    profile_id: str,
    workspace_id: str = WorkspaceId,
    user: User = Depends(get_current_user_required),
    service: AgentSessions = Depends(_service),
) -> dict[str, Any]:
    container = await _workspace(user, workspace_id)
    view = await _in(container, service.get_profile, profile_id, workspace_id=workspace_id)
    return view_json(view)


@router.post(
    "/profiles/{profile_id}",
    status_code=201,
    dependencies=[declares("agent_session:CreateProfile")],
)
async def create_profile(
    profile_id: str,
    body: dict[str, Any] = Body(...),
    workspace_id: str = WorkspaceId,
    user: User = Depends(get_current_user_required),
    service: AgentSessions = Depends(_service),
) -> dict[str, Any]:
    """A workspace profile: ``name``, ``program``, ``model``, and optionally
    ``description``, ``tools``, ``prompt``, ``mode``, ``runs``, ``secrets`` and
    ``env``."""
    container = await _workspace(user, workspace_id)  # first: with the feature off, a 404
    spec = _spec(_spec_input(body))
    created = await _in(
        container, service.create_profile, profile_id, spec, workspace_id=workspace_id
    )
    return profile_json(created)


@router.patch("/profiles/{profile_id}", dependencies=[declares("agent_session:UpdateProfile")])
async def update_profile(
    profile_id: str,
    body: dict[str, Any] = Body(...),
    workspace_id: str = WorkspaceId,
    user: User = Depends(get_current_user_required),
    service: AgentSessions = Depends(_service),
) -> dict[str, Any]:
    """The fields given change; ``version``: the version read (compare-and-set).
    The other fields and the version come from the workspace's stored profile,
    also one that a built-in profile with the same id hides (never from the
    built-in one)."""
    container = await _workspace(user, workspace_id)  # first: with the feature off, a 404
    changes = dict(_spec_input(body))
    version = changes.pop("version", None)
    if version is not None and (isinstance(version, bool) or not isinstance(version, int)):
        raise HTTPException(status_code=422, detail="version is an integer")
    _spec({"name": "-", "program": "-", "model": "-", **changes})  # forbidden fields first
    current = await _in(
        container, service.get_profile, profile_id, workspace_id=workspace_id, stored=True
    )
    merged = {k: v for k, v in profile_json(current.profile).items() if k in SPEC_FIELDS}
    merged.update(changes)
    updated = await _in(
        container,
        service.update_profile,
        profile_id,
        _spec(merged),
        workspace_id=workspace_id,
        version=version if version is not None else current.profile.version,
    )
    return profile_json(updated)


@router.delete(
    "/profiles/{profile_id}",
    status_code=204,
    dependencies=[declares("agent_session:DeleteProfile")],
)
async def delete_profile(
    profile_id: str,
    workspace_id: str = WorkspaceId,
    version: int | None = Query(default=None, ge=1),
    user: User = Depends(get_current_user_required),
    service: AgentSessions = Depends(_service),
) -> Response:
    container = await _workspace(user, workspace_id)
    await _in(
        container,
        service.delete_profile,
        profile_id,
        workspace_id=workspace_id,
        version=version,
    )
    return Response(status_code=204)


__all__ = ["router"]
