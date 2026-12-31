"""Coding environments FastAPI primary adapter.

Per-user browser coding environments (Coder-backed) exposed to Nexus:
provision / start / stop / delete / status / access, plus template listing.

Authorization: every route is behind the ``code`` feature of the request's
``workspace_id`` (``ReadCode`` to read, ``WriteCode`` to change anything; the
default repository is ``SetDefaultRepo``, an admin action). Repositories and
environments are kernel resources, decided by the kernel with the user's role
once placed in the workspace: a repository named by a request must belong to
that workspace (``repo_access``), write access on it is granted only after IAM
let the user write it, and an environment is personal to its owner
(``environment/<owner>/<id>``) and to the workspace it was provisioned for.

The core ``CodingEnvironmentService`` is synchronous, so every call is offloaded
to a worker thread via ``run_in_threadpool`` to avoid blocking the event loop.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import time
import urllib.error
import urllib.request
from dataclasses import replace
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
    User,
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.core.config import settings
from naas_abi.apps.nexus.apps.api.app.core.database import get_db
from naas_abi.apps.nexus.apps.api.app.models import (
    CodingEnvironmentModel,
)
from naas_abi.apps.nexus.apps.api.app.services.coding_environment import (
    agent_credentials,
    git_tokens,
)
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.adapters.primary.coding_environment__primary_adapter__guard import (  # noqa: E501
    KernelRoute,
    authorize_environment,
    authorize_repo,
    get_iam,
    require_ref,
)
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.adapters.primary.coding_environment__primary_adapter__repositories import (  # noqa: E501
    _default_repo_id,
    _forge_username,
    _get_source_control_service,
)
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.adapters.primary.coding_environment__primary_adapter__repositories import (  # noqa: E501
    router as repositories_router,
)
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.repo_access import (
    grant_write,
)
from naas_abi.apps.nexus.apps.api.app.services.iam import authz
from naas_abi.apps.nexus.apps.api.app.services.iam.guards import declares, guard
from naas_abi.apps.nexus.apps.api.app.services.view_as.active import viewing
from naas_abi_core import logger
from naas_abi_core.engine.call_context import current_call_context, use_call_context
from naas_abi_core.services.coding_environment.adapters.secondary.CoderAdapter import (
    _sanitize_coder_username,
)
from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
    AccessDeniedError,
    AgentNeverConnectedError,
    CodingEnvironmentError,
    InvalidRequestError,
    ProvisionFailedError,
    ProvisionTimeoutError,
    QuotaExceededError,
    TemplateNotFoundError,
    WorkspaceNameConflictError,
    WorkspaceNotFoundError,
    WorkspaceStatus,
    WorkspaceTemplate,
)
from naas_abi_core.services.coding_environment.CodingEnvironmentService import (
    CodingEnvironmentService,
)
from naas_abi_core.services.iam.IAMPorts import IIAMService
from naas_abi_core.services.source_control.SourceControlPorts import (
    SourceControlError,
)
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(dependencies=[Depends(get_current_user_required)], route_class=KernelRoute)
# First: ``/{environment_id}`` below would take ``/repos``.
router.include_router(repositories_router)


_HTTP_STATUS_BY_ERROR: dict[type[CodingEnvironmentError], int] = {
    WorkspaceNotFoundError: 404,
    TemplateNotFoundError: 404,
    WorkspaceNameConflictError: 409,
    QuotaExceededError: 429,
    AccessDeniedError: 403,
    InvalidRequestError: 422,
    ProvisionFailedError: 502,
    ProvisionTimeoutError: 504,
    AgentNeverConnectedError: 504,
}


def _http_error(exc: CodingEnvironmentError) -> HTTPException:
    status_code = _HTTP_STATUS_BY_ERROR.get(type(exc), 502)
    return HTTPException(status_code=status_code, detail=str(exc) or type(exc).__name__)


def _get_coding_environment_service(request: Request) -> CodingEnvironmentService:
    service = getattr(request.app.state, "coding_environment", None)
    if service is not None:
        return service
    try:
        from naas_abi import ABIModule  # noqa: PLC0415

        module = ABIModule.get_instance()
        service = module.engine.services.coding_environment
        request.app.state.coding_environment = service
        return service
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail="Coding environment service is not initialized.",
        ) from exc


# Port the in-workspace exec sidecar listens on (must match the workspace
# template's sidecar launch in .deploy/docker/coder_prototype/template/main.tf).
_SIDECAR_PORT = 8378


async def _mint_agent_token(
    user_id: str,
    workspace_id: str | None,
    ws_base: str | None,
    label: str = "",
) -> str:
    """The key the in-workspace agent (the Continue extension) authenticates to
    the OpenAI gateway with, as the user: a personal key made for this
    environment, bound to its sidecar (``ws_base``, which the gateway resolves
    to the sidecar's secret server-side) and narrowed to its workspace
    (``agent_credentials``). Never a session token."""
    return await run_in_threadpool(
        agent_credentials.mint_agent_key,
        user_id=user_id,
        workspace_id=workspace_id,
        sidecar_base=ws_base,
        label=label,
    )


def _coder_username(name: str | None, email: str) -> str:
    """The Coder username for this user — same derivation the Coder adapter uses
    for ``ensure_user``, so it matches the workspace owner in the container name
    ``coder-<owner>-<workspace>``."""
    return _sanitize_coder_username(name or "") or _sanitize_coder_username(email.split("@", 1)[0])


def _continue_agent_ids() -> list[str]:
    """Agent ids to surface in Continue's model picker: every agent the OpenAI
    gateway exposes (minus internal ``_``-prefixed ones), with the configured
    default first so it is Continue's default selection."""
    default = settings.coding_default_agent
    try:
        # Reuse the gateway's own enumeration so the IDE list mirrors /v1/models.
        from naas_abi.apps.nexus.apps.api.app.services.openai_gateway.adapters.primary.openai_gateway__primary_adapter__FastAPI import (  # noqa: E501
            _list_agent_model_ids,
        )

        ids = [a for a in _list_agent_model_ids() if not a.startswith("_")]
    except Exception:
        ids = []
    ordered = ([default] if default and default in ids else []) + [a for a in ids if a != default]
    return ordered or ([default] if default else ["AbiAgent"])


def _prepare_clone(
    sc: SourceControlService,
    iam: IIAMService | None,
    *,
    repo_id: str,
    external_id: str,
    email: str,
    display_name: str,
    source_branch: str,
    new_branch: str | None,
    clones: bool,
) -> tuple[str | None, str, str | None]:
    """Ensure the caller can push to ``repo_id`` on the right branch, and return
    ``(authenticated_clone_url, checkout_branch, name of the git token)``. Without
    ``clones`` (a backend that takes no URL to clone) nothing would use the token:
    none is minted, and there is no URL.

    Branch model: a workspace is created *on* ``source_branch`` (an existing
    branch); if ``new_branch`` is given it is created from ``source_branch``
    (branch-per-workspace) and becomes the checkout target.
    """
    username = _forge_username(display_name, email)
    sc.ensure_user(external_id=external_id, email=email, username=username)
    # Per-user push: the user pushes branch-per-workspace changes to a shared
    # monorepo they don't own, so they need write access. The caller checked
    # ``_authorize_repo(..., write=True)`` first.
    grant_write(sc, iam, repo_id, username)

    if new_branch:
        existing = {b.name for b in sc.list_branches(repo_id=repo_id)}
        if new_branch not in existing:
            sc.create_branch(repo_id=repo_id, name=new_branch, from_ref=source_branch)
        checkout = new_branch
    else:
        checkout = source_branch

    if not clones:
        return None, checkout, None
    repos = sc.list_repos()
    repo = next((item for item in repos if f"{item.owner}/{item.name}" == repo_id), None)
    if repo and repo.clone_url.startswith("file:"):
        return repo.clone_url, checkout, None

    minted = sc.mint_revocable_git_token()
    creds = f"{quote(username, safe='')}:{quote(minted.token, safe='')}"
    repo_url = (
        f"{settings.coding_git_clone_scheme}://{creds}"
        f"@{settings.coding_git_clone_host}/{repo_id}.git"
    )
    return repo_url, checkout, minted.name


# The template parameters a client may set, each with the values it takes.
# Every other parameter (the repository, the network, the tokens, the API base)
# is the server's: a request that names one is refused.
CLIENT_TEMPLATE_PARAMS: dict[str, re.Pattern[str]] = {
    # The port the Preview app proxies to.
    "dev_port": re.compile(r"[1-9][0-9]{0,4}"),
}


def client_template_params(raw: dict[str, str] | None) -> dict[str, str]:
    """The client's template parameters, checked against
    ``CLIENT_TEMPLATE_PARAMS``; 422 for any other name or a value out of range."""
    params: dict[str, str] = {}
    for key, value in (raw or {}).items():
        pattern = CLIENT_TEMPLATE_PARAMS.get(key)
        if pattern is None:
            raise HTTPException(
                status_code=422,
                detail=f"Template parameter {key!r} is set by the server",
            )
        if not pattern.fullmatch(value) or (key == "dev_port" and int(value) > 65535):
            raise HTTPException(
                status_code=422, detail=f"Invalid value for template parameter {key!r}"
            )
        params[key] = value
    return params


class EnvironmentProvisionRequest(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=100)
    name: str = Field(..., min_length=1, max_length=100, pattern=r"^[a-z0-9][a-z0-9-]*$")
    template_id: str = Field(..., min_length=1, max_length=200)
    # Which repo to clone (defaults to the configured repo when omitted).
    repo_id: str | None = Field(default=None, max_length=200)
    # Branch model: open the workspace on `source_branch` (an existing branch);
    # if `branch` is given, create it from `source_branch` and check it out.
    source_branch: str = Field(default="main", max_length=200)
    branch: str | None = Field(default=None, max_length=200)
    params: dict[str, str] | None = None


class EnvironmentResponse(BaseModel):
    id: str
    name: str
    phase: str
    agent_ready: bool
    # The repo this workspace was cloned from ("owner/name"), when known.
    repo_id: str | None = None
    # Coder dashboard URL (https://coder…/@owner/name) when resolvable.
    ui_url: str | None = None


class LogsResponse(BaseModel):
    lines: list[str]


class EnvironmentAccessResponse(BaseModel):
    url: str
    expires_at: str | None = None
    # Coder dashboard URL for the workspace (https://coder…/@owner/name).
    ui_url: str | None = None


class TemplateResponse(BaseModel):
    id: str
    name: str
    active_version_id: str


def _to_env(
    status: WorkspaceStatus,
    repo_id: str | None = None,
    ui_url: str | None = None,
) -> EnvironmentResponse:
    return EnvironmentResponse(
        id=status.id,
        name=status.name,
        phase=status.phase,
        agent_ready=status.agent_ready,
        repo_id=repo_id,
        ui_url=ui_url,
    )


def _to_template(template: WorkspaceTemplate) -> TemplateResponse:
    return TemplateResponse(
        id=template.id,
        name=template.name,
        active_version_id=template.active_version_id,
    )


async def _orchestrator_user(service: CodingEnvironmentService, user: User) -> str:
    """The caller's orchestrator user, ensured: the service names an environment
    by its owner, which it finds again (after a restart) only once the owner's
    orchestrator user is ensured. In a view it is not: ensuring the person's user is a write
    a page load must not make, and what it would find is private to them."""
    if viewing():
        return user.id
    return await run_in_threadpool(
        service.ensure_user,
        external_id=user.id,
        email=str(user.email),
        username=user.name,
    )


@router.get(
    "/templates",
    dependencies=[guard("ReadCode"), declares("coding_environment:ListTemplates")],
)
async def list_templates(
    service: CodingEnvironmentService = Depends(_get_coding_environment_service),
) -> list[TemplateResponse]:
    try:
        templates = await run_in_threadpool(service.list_templates)
    except CodingEnvironmentError as exc:
        raise _http_error(exc) from exc
    return [_to_template(template) for template in templates]


@router.get(
    "",
    dependencies=[guard("ReadCode"), declares("coding_environment:ListEnvironments")],
)
async def list_environments(
    workspace_id: str,
    repo_id: str | None = None,
    current_user: User = Depends(get_current_user_required),
    service: CodingEnvironmentService = Depends(_get_coding_environment_service),
    db: AsyncSession = Depends(get_db),
) -> list[EnvironmentResponse]:
    if viewing():
        return []  # the person's coding environments are private to them
    try:
        user_id = await _orchestrator_user(service, current_user)
        envs = await run_in_threadpool(service.list_environments, user_id=user_id)
    except CodingEnvironmentError as exc:
        raise _http_error(exc) from exc
    # Attach each workspace's source repo (recorded at provision) and, when a
    # repo filter is given, show only that repo's workspaces. Workspaces with no
    # recorded binding (e.g. provisioned before this was tracked) are excluded
    # from a filtered view rather than leaking into every repo.
    repo_by_env = await _repo_by_env(db, workspace_id, [e.id for e in envs])
    if repo_id:
        envs = [e for e in envs if repo_by_env.get(e.id) == repo_id]
    return [_to_env(env, repo_by_env.get(env.id)) for env in envs]


async def _repo_by_env(
    db: AsyncSession, workspace_id: str, env_ids: list[str]
) -> dict[str, str | None]:
    """Map Coder workspace id -> its recorded source repo for this workspace."""
    if not env_ids:
        return {}
    rows = (
        await db.execute(
            select(CodingEnvironmentModel.id, CodingEnvironmentModel.repo_id).where(
                CodingEnvironmentModel.workspace_id == workspace_id,
                CodingEnvironmentModel.id.in_(env_ids),
            )
        )
    ).all()
    return dict(rows)


def _environment_ids(service: CodingEnvironmentService, user_id: str) -> set[str]:
    """The caller's environments before a provision, which gives back one that has the
    name already, with its own clone."""
    return {environment.id for environment in service.list_environments(user_id=user_id)}


async def _record_environment(
    db: AsyncSession, row: CodingEnvironmentModel, binding: tuple[str, str] | None
) -> None:
    """Add the row of an environment. One that has a row keeps it, with the address that
    the backend gives now (``binding``). The caller commits."""
    known = await db.get(CodingEnvironmentModel, row.id)
    if known is None:
        db.add(row)
    elif binding:
        known.sidecar_base, known.sidecar_secret = binding


@router.post(
    "",
    dependencies=[
        declares("WriteCode"),
        declares("coding_environment:Provision"),
        declares("source_control:UpsertFile"),
    ],
)
async def provision_environment(
    body: EnvironmentProvisionRequest,
    current_user: User = Depends(get_current_user_required),
    service: CodingEnvironmentService = Depends(_get_coding_environment_service),
    source_control: SourceControlService | None = Depends(_get_source_control_service),
    db: AsyncSession = Depends(get_db),
    iam: IIAMService | None = Depends(get_iam),
) -> EnvironmentResponse:
    await authz.require("WriteCode", user=current_user, workspace=body.workspace_id)
    require_ref(body.source_branch, "source branch")
    require_ref(body.branch, "branch")
    params = client_template_params(body.params)
    checkout_branch = body.branch or body.source_branch
    repo_id = _default_repo_id(body.repo_id)
    token_name: str | None = None
    if repo_id and source_control is not None:
        # Cloning grants the caller write on the repository: only when they may.
        await authorize_repo(iam, repo_id, body.workspace_id, write=True)

    try:  # before a git token is minted: a failure here leaves none
        user_id = await _orchestrator_user(service, current_user)
        known = await run_in_threadpool(_environment_ids, service, user_id)
    except CodingEnvironmentError as exc:
        raise _http_error(exc) from exc

    # Auto-clone the chosen repo on the chosen branch (when a repo + git backend
    # are configured; otherwise the workspace just opens an empty folder).
    if repo_id and source_control is not None:
        try:
            repo_url, checkout_branch, token_name = await run_in_threadpool(
                _prepare_clone,
                source_control,
                iam,
                repo_id=repo_id,
                external_id=current_user.id,
                email=str(current_user.email),
                display_name=current_user.name or "",
                source_branch=body.source_branch,
                new_branch=body.branch,
                clones=service.clones_from_params(),
            )
            if repo_url:
                params["repo_url"] = repo_url
            params["git_author_name"] = current_user.name or ""
            params["git_author_email"] = str(current_user.email)
        except SourceControlError as exc:
            raise HTTPException(status_code=502, detail=f"Git setup failed: {exc}") from exc

    params["branch"] = checkout_branch
    if settings.coding_workspace_docker_network:
        params["docker_network"] = settings.coding_workspace_docker_network

    # Workspace exec-sidecar bridge: the server-side agent tools reach this
    # workspace's ~/project via a sidecar at coder-<owner>-<name>:PORT over the
    # docker network. Mint a per-workspace secret, inject it into the sidecar
    # (template param), and embed (base, secret) in the token so the shim can
    # bind the tools to this exact container. owner/name derived server-side.
    ws_secret = secrets.token_hex(16)
    coder_username = _coder_username(current_user.name, str(current_user.email))
    ws_base = (
        f"http://coder-{coder_username}-{body.name.lower()}:{_SIDECAR_PORT}"
        if coder_username
        else None
    )
    params["sidecar_secret"] = ws_secret

    # In-IDE agent bridge: give the baked-in Continue extension a long-lived
    # token + the workspace-reachable Nexus API base so it can talk to abi
    # agents through the OpenAI shim. The agent list is enumerated server-side so
    # Continue's model picker lists every agent the gateway exposes.
    params["abi_token"] = await _mint_agent_token(
        current_user.id, body.workspace_id, ws_base, label=body.name
    )
    params["abi_api_base"] = settings.coding_agent_api_base
    params["abi_agents"] = ",".join(await run_in_threadpool(_continue_agent_ids))
    container = await authz.AUTHZ.container_of(body.workspace_id)

    def provision() -> WorkspaceStatus:
        # In the workspace's own call context (it is carried by the body, which
        # the identity middleware does not read), so the kernel places the new
        # environment in this workspace.
        with use_call_context(replace(current_call_context(), container=container)):
            return service.provision(
                user_id=user_id,
                template_id=body.template_id,
                name=body.name,
                params=params or None,
            )

    try:
        async with git_tokens.reserved(db, source_control, token_name, user_id=current_user.id):
            status = await run_in_threadpool(provision)
        if status.id in known:  # it keeps the token of its own clone
            await git_tokens.release(db, source_control, token_name)
            token_name = None
    except CodingEnvironmentError as exc:
        raise _http_error(exc) from exc
    except git_tokens.TokenNotRecorded as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    sidecar_base = ws_base
    sidecar_secret = ws_secret
    binding = await run_in_threadpool(service.get_runtime_binding, workspace_id=status.id)
    if binding:
        sidecar_base, sidecar_secret = binding
        if sidecar_base != ws_base:
            # The runtime is reached elsewhere than where the key was bound.
            await run_in_threadpool(agent_credentials.revoke_agent_keys, current_user.id, ws_base)
            params["abi_token"] = await _mint_agent_token(
                current_user.id, body.workspace_id, sidecar_base, label=body.name
            )

    # Record which repo this workspace was cloned from so the workspaces list can
    # be scoped per-repo. Best-effort: the workspace already exists in Coder, so a
    # bookkeeping failure must not fail the request. The token's name is saved
    # already: the clone keeps working (``git_tokens.RESERVED_DAYS``).
    try:
        await _record_environment(
            db,
            CodingEnvironmentModel(
                id=status.id,
                workspace_id=body.workspace_id,
                user_id=current_user.id,
                repo_id=repo_id or None,
                sidecar_base=sidecar_base,
                sidecar_secret=sidecar_secret,
            ),
            binding,
        )
        await git_tokens.remember_for_environment(
            db, token_name, user_id=current_user.id, environment_id=status.id
        )
        await db.commit()
    except Exception as exc:
        await db.rollback()
        # The type only: the text of the error can have the sidecar's secret.
        logger.error(f"Environment {status.id} was made, but not recorded: {type(exc).__name__}")
    return _to_env(status, repo_id or None)


class SandboxRuntimeResponse(BaseModel):
    ensured: bool
    sidecar_ready: bool = False
    environment_id: str | None = None
    label: str
    branch: str
    detail: str | None = None


def _code_runtime_label(*, workspace_id: str, repo_id: str, branch: str) -> str:
    ws = re.sub(r"[^a-zA-Z0-9._-]+", "-", workspace_id.strip()).strip("-._")
    branch_slug = re.sub(r"[^a-zA-Z0-9._-]+", "-", branch.strip()).strip("-._")
    return f"code/{ws}/{repo_id}/{branch_slug}"


def _sandbox_workspace_name(*, workspace_id: str, repo_id: str, branch: str) -> str:
    digest = hashlib.sha1(f"{workspace_id}:{repo_id}:{branch}".encode()).hexdigest()[:10]
    return f"sbox-{digest}"


def _wait_for_sidecar(base: str, secret: str, *, timeout_s: float = 15.0) -> bool:
    req = urllib.request.Request(
        f"{base.rstrip('/')}/health",
        headers={"Authorization": f"Bearer {secret}"},
        method="GET",
    )
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(req, timeout=1.0) as resp:  # nosec B310
                payload = json.loads(resp.read().decode("utf-8"))
                if payload.get("ok"):
                    return True
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
            time.sleep(0.25)
    return False


async def lookup_code_bindings(
    db: AsyncSession,
    *,
    workspace_id: str,
    user_id: str,
    repo_id: str,
    branch: str,
) -> tuple[str | None, str | None, str | None]:
    """Return sidecar_base, sidecar_secret, environment_id."""
    label = _code_runtime_label(workspace_id=workspace_id, repo_id=repo_id, branch=branch)
    result = await db.execute(
        select(CodingEnvironmentModel).where(
            CodingEnvironmentModel.workspace_id == workspace_id,
            CodingEnvironmentModel.user_id == user_id,
            CodingEnvironmentModel.label == label,
        )
    )
    row = result.scalars().first()
    if not row or not row.sidecar_base or not row.sidecar_secret:
        return None, None, None
    return str(row.sidecar_base), str(row.sidecar_secret), str(row.id)


async def lookup_code_sidecar(
    db: AsyncSession,
    *,
    workspace_id: str,
    user_id: str,
    repo_id: str,
    branch: str,
) -> tuple[str | None, str | None]:
    sidecar_base, sidecar_secret, _ = await lookup_code_bindings(
        db,
        workspace_id=workspace_id,
        user_id=user_id,
        repo_id=repo_id,
        branch=branch,
    )
    return sidecar_base, sidecar_secret


@router.post(
    "/sandbox/runtime",
    response_model=SandboxRuntimeResponse,
    dependencies=[
        guard("WriteCode"),
        declares("coding_environment:Provision"),
        declares("source_control:UpsertFile"),
    ],
)
async def ensure_sandbox_runtime(
    workspace_id: str,
    repo_id: str,
    branch: str = "main",
    current_user: User = Depends(get_current_user_required),
    service: CodingEnvironmentService = Depends(_get_coding_environment_service),
    source_control: SourceControlService | None = Depends(_get_source_control_service),
    db: AsyncSession = Depends(get_db),
    iam: IIAMService | None = Depends(get_iam),
) -> SandboxRuntimeResponse:
    """Ensure a local sandbox + sidecar for the open repo (Slides-parity)."""
    if source_control is not None:
        await authorize_repo(iam, repo_id, workspace_id, write=True)
    label = _code_runtime_label(workspace_id=workspace_id, repo_id=repo_id, branch=branch)
    name = _sandbox_workspace_name(workspace_id=workspace_id, repo_id=repo_id, branch=branch)

    existing = await db.execute(
        select(CodingEnvironmentModel).where(
            CodingEnvironmentModel.workspace_id == workspace_id,
            CodingEnvironmentModel.user_id == current_user.id,
            CodingEnvironmentModel.label == label,
        )
    )
    row = existing.scalars().first()
    if row and row.sidecar_base and row.sidecar_secret:
        ready = await run_in_threadpool(
            _wait_for_sidecar, str(row.sidecar_base), str(row.sidecar_secret)
        )
        if not ready:
            await run_in_threadpool(service.start, workspace_id=row.id)
            ready = await run_in_threadpool(
                _wait_for_sidecar, str(row.sidecar_base), str(row.sidecar_secret)
            )
        return SandboxRuntimeResponse(
            ensured=True,
            sidecar_ready=ready,
            environment_id=row.id,
            label=label,
            branch=branch,
            detail=None if ready else "Sidecar not reachable",
        )

    templates = await run_in_threadpool(service.list_templates)
    template = next((item for item in templates if item.name == "local-directory"), None)
    if template is None:
        template = templates[0] if templates else None
    if template is None:
        return SandboxRuntimeResponse(
            ensured=False,
            label=label,
            branch=branch,
            detail="No coding environment template available",
        )

    # Before a git token is minted: a failure here leaves none.
    user_id = await _orchestrator_user(service, current_user)
    try:
        known = await run_in_threadpool(_environment_ids, service, user_id)
    except CodingEnvironmentError as exc:
        return SandboxRuntimeResponse(ensured=False, label=label, branch=branch, detail=str(exc))

    ws_secret = secrets.token_hex(16)
    params: dict[str, str] = {"branch": branch, "sidecar_secret": ws_secret}
    token_name: str | None = None
    if source_control is not None:
        try:
            repo_url, checkout_branch, token_name = await run_in_threadpool(
                _prepare_clone,
                source_control,
                iam,
                repo_id=repo_id,
                external_id=current_user.id,
                email=str(current_user.email),
                display_name=current_user.name or "",
                source_branch=branch,
                new_branch=None,
                clones=service.clones_from_params(),
            )
            if repo_url:
                params["repo_url"] = repo_url
            params["branch"] = checkout_branch
        except SourceControlError as exc:
            return SandboxRuntimeResponse(
                ensured=False,
                label=label,
                branch=branch,
                detail=str(exc),
            )

    try:
        async with git_tokens.reserved(db, source_control, token_name, user_id=current_user.id):
            status = await run_in_threadpool(
                service.provision,
                user_id=user_id,
                template_id=template.id,
                name=name,
                params=params,
            )
        if status.id in known:  # it keeps the token of its own clone
            await git_tokens.release(db, source_control, token_name)
            token_name = None
    except (CodingEnvironmentError, git_tokens.TokenNotRecorded) as exc:
        return SandboxRuntimeResponse(
            ensured=False,
            label=label,
            branch=branch,
            detail=str(exc),
        )

    sidecar_base = None
    sidecar_secret = ws_secret
    binding = await run_in_threadpool(service.get_runtime_binding, workspace_id=status.id)
    if binding:
        sidecar_base, sidecar_secret = binding

    ready = bool(
        sidecar_base and await run_in_threadpool(_wait_for_sidecar, sidecar_base, sidecar_secret)
    )
    try:
        await _record_environment(
            db,
            CodingEnvironmentModel(
                id=status.id,
                workspace_id=workspace_id,
                user_id=current_user.id,
                repo_id=repo_id,
                label=label,
                sidecar_base=sidecar_base,
                sidecar_secret=sidecar_secret,
            ),
            binding,
        )
        await git_tokens.remember_for_environment(
            db, token_name, user_id=current_user.id, environment_id=status.id
        )
        await db.commit()
    except Exception as exc:
        await db.rollback()
        # The type only: the text of the error can have the sidecar's secret.
        logger.error(f"Environment {status.id} was made, but not recorded: {type(exc).__name__}")

    return SandboxRuntimeResponse(
        ensured=True,
        sidecar_ready=ready,
        environment_id=status.id,
        label=label,
        branch=params.get("branch", branch),
        detail=None if ready else "Sidecar not reachable",
    )


@router.get(
    "/{environment_id}",
    dependencies=[guard("ReadCode"), declares("coding_environment:GetStatus")],
)
async def get_environment(
    environment_id: str,
    workspace_id: str,
    current_user: User = Depends(get_current_user_required),
    service: CodingEnvironmentService = Depends(_get_coding_environment_service),
    iam: IIAMService | None = Depends(get_iam),
) -> EnvironmentResponse:
    if viewing():
        # The person's coding environments are private to them: none is found.
        raise HTTPException(status_code=404, detail="Environment not found")
    await authorize_environment(iam, environment_id, workspace_id)
    try:
        await _orchestrator_user(service, current_user)
        status = await run_in_threadpool(service.get_status, workspace_id=environment_id)
        ui_url = await run_in_threadpool(service.get_workspace_ui_url, workspace_id=environment_id)
    except CodingEnvironmentError as exc:
        raise _http_error(exc) from exc
    return _to_env(status, ui_url=ui_url)


@router.get(
    "/{environment_id}/logs",
    dependencies=[guard("ReadCode"), declares("coding_environment:GetLogs")],
)
async def get_environment_logs(
    environment_id: str,
    workspace_id: str,
    current_user: User = Depends(get_current_user_required),
    service: CodingEnvironmentService = Depends(_get_coding_environment_service),
    iam: IIAMService | None = Depends(get_iam),
) -> LogsResponse:
    """Recent provisioning + startup log lines, polled by the IDE to show live
    progress while a workspace is being prepared."""
    if viewing():
        # The person's coding environments are private to them: none is found.
        raise HTTPException(status_code=404, detail="Environment not found")
    await authorize_environment(iam, environment_id, workspace_id)
    try:
        await _orchestrator_user(service, current_user)
        lines = await run_in_threadpool(service.get_logs, workspace_id=environment_id)
    except CodingEnvironmentError as exc:
        raise _http_error(exc) from exc
    return LogsResponse(lines=lines)


@router.post(
    "/{environment_id}/start",
    dependencies=[guard("WriteCode"), declares("coding_environment:Start")],
)
async def start_environment(
    environment_id: str,
    workspace_id: str,
    current_user: User = Depends(get_current_user_required),
    service: CodingEnvironmentService = Depends(_get_coding_environment_service),
    iam: IIAMService | None = Depends(get_iam),
) -> EnvironmentResponse:
    await authorize_environment(iam, environment_id, workspace_id)
    try:
        await _orchestrator_user(service, current_user)
        status = await run_in_threadpool(service.start, workspace_id=environment_id)
    except CodingEnvironmentError as exc:
        raise _http_error(exc) from exc
    return _to_env(status)


@router.post(
    "/{environment_id}/stop",
    dependencies=[guard("WriteCode"), declares("coding_environment:Stop")],
)
async def stop_environment(
    environment_id: str,
    workspace_id: str,
    current_user: User = Depends(get_current_user_required),
    service: CodingEnvironmentService = Depends(_get_coding_environment_service),
    iam: IIAMService | None = Depends(get_iam),
) -> EnvironmentResponse:
    await authorize_environment(iam, environment_id, workspace_id)
    try:
        await _orchestrator_user(service, current_user)
        status = await run_in_threadpool(service.stop, workspace_id=environment_id)
    except CodingEnvironmentError as exc:
        raise _http_error(exc) from exc
    return _to_env(status)


@router.delete(
    "/{environment_id}",
    dependencies=[guard("WriteCode"), declares("coding_environment:Delete")],
)
async def delete_environment(
    environment_id: str,
    workspace_id: str,
    current_user: User = Depends(get_current_user_required),
    service: CodingEnvironmentService = Depends(_get_coding_environment_service),
    source_control: SourceControlService | None = Depends(_get_source_control_service),
    db: AsyncSession = Depends(get_db),
    iam: IIAMService | None = Depends(get_iam),
) -> dict[str, str]:
    await authorize_environment(iam, environment_id, workspace_id)
    try:
        async with git_tokens.ending(
            db,
            source_control,
            environment_id,
            gone=lambda: git_tokens.is_gone(service, environment_id),
        ):
            await _orchestrator_user(service, current_user)
            await run_in_threadpool(service.delete, workspace_id=environment_id)
    except CodingEnvironmentError as exc:
        raise _http_error(exc) from exc
    return {"status": "deleted"}


@router.get(
    "/{environment_id}/access",
    dependencies=[guard("WriteCode"), declares("coding_environment:GetAccess")],
)
async def get_environment_access(
    environment_id: str,
    workspace_id: str,
    app_slug: str = "code-server",
    current_user: User = Depends(get_current_user_required),
    service: CodingEnvironmentService = Depends(_get_coding_environment_service),
    iam: IIAMService | None = Depends(get_iam),
) -> EnvironmentAccessResponse:
    if viewing():
        # The person's coding environments are private to them: none is found.
        raise HTTPException(status_code=404, detail="Environment not found")
    await authorize_environment(iam, environment_id, workspace_id)
    try:
        user_id = await _orchestrator_user(service, current_user)
        access = await run_in_threadpool(
            service.get_access,
            workspace_id=environment_id,
            user_id=user_id,
            app_slug=app_slug,
        )
        ui_url = await run_in_threadpool(service.get_workspace_ui_url, workspace_id=environment_id)
    except CodingEnvironmentError as exc:
        raise _http_error(exc) from exc
    return EnvironmentAccessResponse(url=access.url, expires_at=access.expires_at, ui_url=ui_url)
