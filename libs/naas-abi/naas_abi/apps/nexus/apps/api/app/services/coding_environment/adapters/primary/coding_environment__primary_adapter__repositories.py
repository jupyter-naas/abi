"""The repositories of Code: list and create them, read their files, their commits and
their branches, get a git token, and set the workspace's default repository.

Authorization: every route is behind the ``code`` feature of the request's
``workspace_id`` (``ReadCode`` to read, ``WriteCode`` to change anything; the default
repository is ``SetDefaultRepo``, an admin action). Repositories are kernel resources,
decided by the kernel with the user's role once placed in the workspace: a repository
named by a request must belong to that workspace (``repo_access``), and write access on
it is granted only after IAM let the user write it.

The core ``SourceControlService`` is synchronous, so every call is offloaded to a worker
thread via ``run_in_threadpool`` to avoid blocking the event loop.
"""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
    User,
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.core.config import settings
from naas_abi.apps.nexus.apps.api.app.core.database import get_db
from naas_abi.apps.nexus.apps.api.app.models import WorkspaceModel
from naas_abi.apps.nexus.apps.api.app.services.audit import audited_change
from naas_abi.apps.nexus.apps.api.app.services.coding_environment import git_tokens
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.adapters.primary.coding_environment__primary_adapter__guard import (  # noqa: E501
    KernelRoute,
    authorize_repo,
    get_iam,
    require_path,
    require_ref,
    source_control_error,
)
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.repo_access import (
    RepoNameTaken,
    belongs_to_workspace,
    grant_write,
    nexus_repos,
    place_created_repo,
)
from naas_abi.apps.nexus.apps.api.app.services.iam import authz
from naas_abi.apps.nexus.apps.api.app.services.iam.guards import declares, guard
from naas_abi_core.engine.call_context import current_call_context, use_call_context
from naas_abi_core.services.iam.IAMPorts import IIAMService, ResourceNotFoundError
from naas_abi_core.services.source_control.SourceControlPorts import (
    BranchNameConflictError,
    Repo,
    RepoExistsError,
    RepoNotFoundError,
    SourceControlError,
)
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
    repo_key,
)
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(dependencies=[Depends(get_current_user_required)], route_class=KernelRoute)


def _get_source_control_service(request: Request) -> SourceControlService | None:
    """Resolve the source_control service, or None if it isn't configured.

    Returns None (rather than raising) so workspace provisioning degrades to a
    plain empty workspace when no git backend is wired, instead of failing.
    """
    service = getattr(request.app.state, "source_control", None)
    if service is not None:
        return service
    try:
        from naas_abi import ABIModule  # noqa: PLC0415

        module = ABIModule.get_instance()
        service = module.engine.services.source_control
    except Exception:
        return None
    request.app.state.source_control = service
    return service


def _forge_username(name: str, email: str) -> str:
    """Map a display name / email to a valid Forgejo username.

    (lowercase alphanumeric + ``-_.``, must not start/end with a separator,
    <=39 chars). Mirrors the Coder username sanitization so the same person
    maps to a stable forge handle.
    """

    def slug(raw: str) -> str:
        return re.sub(r"[^a-z0-9._-]+", "-", raw.strip().lower()).strip("-._")[:39].strip("-._")

    return slug(name) or slug(email.split("@", 1)[0]) or "abi-user"


def _default_repo_id(provided: str | None) -> str:
    """The repo to act on: an explicit one, else the configured default."""
    return provided or settings.coding_repo_id


def _repo_owner() -> str:
    """Owner under which new repos are created (from the default repo id)."""
    return settings.coding_repo_id.split("/", 1)[0] if settings.coding_repo_id else ""


def _public_clone_url(repo_id: str) -> str:
    """Externally-reachable HTTPS clone URL a developer pushes to from a laptop."""
    return f"{settings.coding_git_public_base.rstrip('/')}/{repo_id}.git"


def _to_repo_item(repo: Repo) -> RepoListItem:
    repo_id = f"{repo.owner}/{repo.name}"
    clone_url = repo.clone_url if repo.clone_url.startswith("file:") else _public_clone_url(repo_id)
    return RepoListItem(
        repo_id=repo_id,
        name=repo.name,
        default_branch=repo.default_branch,
        clone_url=clone_url,
        description=repo.description,
        private=repo.private,
        empty=repo.empty,
        updated_at=repo.updated_at,
    )


class BranchResponse(BaseModel):
    name: str
    protected: bool = False


class BranchCreateRequest(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=100)
    name: str = Field(..., min_length=1, max_length=200)
    source_branch: str = Field(default="main", max_length=200)
    repo_id: str | None = Field(default=None, max_length=200)


class RepoListItem(BaseModel):
    repo_id: str
    name: str
    default_branch: str = ""
    clone_url: str = ""
    description: str = ""
    private: bool = True
    empty: bool = False
    updated_at: str | None = None


class ContentEntryResponse(BaseModel):
    name: str
    path: str
    type: str
    size: int = 0


class FileContentResponse(BaseModel):
    path: str
    name: str
    size: int
    text: str | None = None
    is_binary: bool = False


class CommitResponse(BaseModel):
    sha: str
    message: str
    author: str
    date: str | None = None


class RepoCreateRequest(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=100)
    name: str = Field(..., min_length=1, max_length=100, pattern=r"^[a-zA-Z0-9._-]+$")
    private: bool = True
    # Initialize with a README (vs. a truly empty repo you push existing code to).
    auto_init: bool = False


class GitTokenRequest(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=100)
    repo_id: str | None = Field(default=None, max_length=200)


class GitTokenResponse(BaseModel):
    username: str
    token: str
    # When the token stops working (UTC). None: the forge needs no token.
    expires_at: datetime | None = None


class DefaultRepoResponse(BaseModel):
    repo_id: str


class DefaultRepoRequest(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=100)
    repo_id: str = Field(..., min_length=1, max_length=200)


class RepoResponse(BaseModel):
    repo_id: str


@router.get(
    "/repos",
    dependencies=[guard("ReadCode"), declares("source_control:ListRepos")],
)
async def list_repos(
    workspace_id: str,
    source_control: SourceControlService | None = Depends(_get_source_control_service),
    iam: IIAMService | None = Depends(get_iam),
) -> list[RepoListItem]:
    """Repositories the user can work in (for the repo selector): this
    workspace's and the shared deployment repository, surfaced first."""
    if source_control is None or iam is None:
        return []
    try:
        repos = nexus_repos(await run_in_threadpool(source_control.list_repos))
    except SourceControlError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    items = [
        _to_repo_item(r)
        for r in repos
        if await run_in_threadpool(belongs_to_workspace, iam, f"{r.owner}/{r.name}", workspace_id)
    ]
    default = settings.coding_repo_id
    items.sort(key=lambda i: (i.repo_id != default, i.repo_id.lower()))
    return items


@router.post(
    "/repos",
    dependencies=[declares("WriteCode"), declares("source_control:EnsureRepo")],
)
async def create_repo(
    body: RepoCreateRequest,
    current_user: User = Depends(get_current_user_required),
    source_control: SourceControlService | None = Depends(_get_source_control_service),
    iam: IIAMService | None = Depends(get_iam),
    db: AsyncSession = Depends(get_db),
) -> RepoListItem:
    """Create a repository for this workspace, placed in it, and make the
    creator a writer."""
    await authz.require("WriteCode", user=current_user, workspace=body.workspace_id)
    if source_control is None or not _repo_owner():
        raise HTTPException(status_code=503, detail="No git backend configured.")
    if iam is None:
        raise HTTPException(status_code=503, detail="Authorization is unavailable.")
    username = _forge_username(current_user.name or "", str(current_user.email))
    repo_id = f"{_repo_owner()}/{body.name}"
    row = (
        await db.execute(select(WorkspaceModel).where(WorkspaceModel.id == body.workspace_id))
    ).scalar_one_or_none()
    taken = HTTPException(status_code=409, detail="That repository name is taken.")
    container = await authz.AUTHZ.container_of(body.workspace_id)

    def create() -> Repo:
        # Created in the workspace's own call context, so the kernel places the
        # new repository there (the kernel's create rule) and checks the user's
        # role on it: a workspace role reaches it, the platform's ``EnsureRepo``
        # is not needed. ``create_repo`` never returns a repository that existed,
        # in any letter case, so nothing that existed is ever placed here or
        # granted.
        context = current_call_context()
        with use_call_context(replace(context, container=container)):
            return source_control.create_repo(
                owner=_repo_owner(),
                name=body.name,
                private=body.private,
                # auto_init=False -> a truly empty repo, so an existing local
                # history can be pushed to it (the "create new repo, then push"
                # onboarding flow).
                auto_init=body.auto_init,
            )

    try:
        repo = await run_in_threadpool(create)
    except (RepoExistsError, RepoNotFoundError, ResourceNotFoundError):
        # Not found, for a create, is a name another workspace or the platform
        # holds. A refusal of the caller's own (``PermissionDeniedError``) is a 403.
        raise taken from None
    except SourceControlError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    if repo_key(f"{repo.owner}/{repo.name}") != repo_key(repo_id):
        raise taken
    try:
        await run_in_threadpool(
            place_created_repo,
            iam,
            repo,
            body.workspace_id,
            getattr(row, "organization_id", None),
        )
        await authorize_repo(iam, repo_id, body.workspace_id, write=True)
        # Repos are owned by the platform account, so grant the creator write
        # access — otherwise their push is rejected as "repository not found".
        await run_in_threadpool(
            source_control.ensure_user,
            external_id=current_user.id,
            email=str(current_user.email),
            username=username,
        )
        await run_in_threadpool(grant_write, source_control, iam, repo_id, username)
    except RepoNameTaken:
        raise taken from None
    except SourceControlError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return _to_repo_item(repo)


@router.get(
    "/repo-contents",
    dependencies=[guard("ReadCode"), declares("source_control:ListContents")],
)
async def repo_contents(
    workspace_id: str,
    repo_id: str | None = None,
    path: str = "",
    ref: str | None = None,
    source_control: SourceControlService | None = Depends(_get_source_control_service),
    iam: IIAMService | None = Depends(get_iam),
) -> list[ContentEntryResponse]:
    """Directory listing at ``path`` on ``ref`` — powers the repo file browser."""
    require_path(path, root_ok=True)
    require_ref(ref)
    repo = _default_repo_id(repo_id)
    if not repo or source_control is None:
        return []
    await authorize_repo(iam, repo, workspace_id, write=False)
    try:
        entries = await run_in_threadpool(
            source_control.list_contents, repo_id=repo, path=path, ref=ref
        )
    except SourceControlError as exc:
        raise source_control_error(exc) from exc
    return [
        ContentEntryResponse(name=e.name, path=e.path, type=e.type, size=e.size) for e in entries
    ]


@router.get(
    "/repo-file",
    dependencies=[guard("ReadCode"), declares("source_control:GetFile")],
)
async def repo_file(
    workspace_id: str,
    path: str,
    repo_id: str | None = None,
    ref: str | None = None,
    source_control: SourceControlService | None = Depends(_get_source_control_service),
    iam: IIAMService | None = Depends(get_iam),
) -> FileContentResponse:
    require_path(path)
    require_ref(ref)
    repo = _default_repo_id(repo_id)
    if not repo or source_control is None:
        raise HTTPException(status_code=503, detail="No git backend configured.")
    await authorize_repo(iam, repo, workspace_id, write=False)
    try:
        f = await run_in_threadpool(source_control.get_file, repo_id=repo, path=path, ref=ref)
    except SourceControlError as exc:
        raise source_control_error(exc) from exc
    return FileContentResponse(
        path=f.path, name=f.name, size=f.size, text=f.text, is_binary=f.is_binary
    )


@router.get(
    "/repo-commits",
    dependencies=[guard("ReadCode"), declares("source_control:ListCommits")],
)
async def repo_commits(
    workspace_id: str,
    repo_id: str | None = None,
    ref: str | None = None,
    limit: int = 20,
    source_control: SourceControlService | None = Depends(_get_source_control_service),
    iam: IIAMService | None = Depends(get_iam),
) -> list[CommitResponse]:
    require_ref(ref)
    repo = _default_repo_id(repo_id)
    if not repo or source_control is None:
        return []
    await authorize_repo(iam, repo, workspace_id, write=False)
    try:
        commits = await run_in_threadpool(
            source_control.list_commits, repo_id=repo, ref=ref, limit=limit
        )
    except SourceControlError as exc:
        raise source_control_error(exc) from exc
    return [
        CommitResponse(sha=c.sha, message=c.message, author=c.author, date=c.date) for c in commits
    ]


@router.post(
    "/git-token",
    dependencies=[declares("WriteCode"), declares("source_control:MintGitToken")],
)
async def generate_git_token(
    body: GitTokenRequest,
    current_user: User = Depends(get_current_user_required),
    source_control: SourceControlService | None = Depends(_get_source_control_service),
    db: AsyncSession = Depends(get_db),
    iam: IIAMService | None = Depends(get_iam),
) -> GitTokenResponse:
    """Mint a personal git access token for the caller (shown once) and grant
    write access on ``repo_id``, when the caller may write it, so they can push
    to it from outside. It works until ``expires_at``, or until the caller's right
    ends before that."""
    await authz.require("WriteCode", user=current_user, workspace=body.workspace_id)
    if source_control is None:
        raise HTTPException(status_code=503, detail="No git backend configured.")
    username = _forge_username(current_user.name or "", str(current_user.email))
    repo_id = _default_repo_id(body.repo_id)
    if repo_id:
        await authorize_repo(iam, repo_id, body.workspace_id, write=True)
    try:
        await run_in_threadpool(
            source_control.ensure_user,
            external_id=current_user.id,
            email=str(current_user.email),
            username=username,
        )
        if repo_id:
            await run_in_threadpool(grant_write, source_control, iam, repo_id, username)
        # The token is the caller's: the service mints for the call's user.
        minted = await run_in_threadpool(source_control.mint_revocable_git_token)
    except SourceControlError as exc:
        raise source_control_error(exc) from exc
    ends = await git_tokens.remember_for_person(db, minted, user_id=current_user.id)
    return GitTokenResponse(
        username=username,
        token=minted.token,
        expires_at=ends.replace(tzinfo=UTC) if ends else None,
    )


@router.get("/default-repo", dependencies=[guard("ReadCode")])
async def get_default_repo(
    workspace_id: str,
    db: AsyncSession = Depends(get_db),
) -> DefaultRepoResponse:
    """The team-shared default repo for new workspaces in this Nexus workspace."""
    row = (
        await db.execute(select(WorkspaceModel).where(WorkspaceModel.id == workspace_id))
    ).scalar_one_or_none()
    repo_id = (row.coding_default_repo_id if row else None) or settings.coding_repo_id
    return DefaultRepoResponse(repo_id=repo_id)


@router.put("/default-repo", dependencies=[declares("SetDefaultRepo")])
async def set_default_repo(
    body: DefaultRepoRequest,
    current_user: User = Depends(get_current_user_required),
    db: AsyncSession = Depends(get_db),
    iam: IIAMService | None = Depends(get_iam),
) -> DefaultRepoResponse:
    await authz.require(
        "SetDefaultRepo",
        user=current_user,
        workspace=body.workspace_id,
        denied="Only a workspace owner/admin can set the default repo.",
    )
    await authorize_repo(iam, body.repo_id, body.workspace_id, write=False)
    row = (
        await db.execute(select(WorkspaceModel).where(WorkspaceModel.id == body.workspace_id))
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Workspace not found.")

    async def set_repo() -> None:
        row.coding_default_repo_id = body.repo_id
        await db.commit()

    # A configuration change of the workspace's settings, recorded first (#1868).
    await audited_change(
        "settings.",
        "code",
        "set_default_repo",
        body.workspace_id,
        set_repo,
        user=current_user,
        detail=f"repository {body.repo_id}",
    )
    return DefaultRepoResponse(repo_id=body.repo_id)


@router.get(
    "/branches",
    dependencies=[guard("ReadCode"), declares("source_control:ListBranches")],
)
async def list_repo_branches(
    workspace_id: str,
    repo_id: str | None = None,
    source_control: SourceControlService | None = Depends(_get_source_control_service),
    iam: IIAMService | None = Depends(get_iam),
) -> list[BranchResponse]:
    """Branches of a repo (defaults to the configured one), for picking a source
    branch. Empty when no repo / git backend is configured."""
    repo = _default_repo_id(repo_id)
    if not repo or source_control is None:
        return []
    await authorize_repo(iam, repo, workspace_id, write=False)
    try:
        branches = await run_in_threadpool(source_control.list_branches, repo_id=repo)
    except SourceControlError as exc:
        raise source_control_error(exc) from exc
    return [BranchResponse(name=b.name, protected=b.protected) for b in branches]


@router.post(
    "/branches",
    dependencies=[declares("WriteCode"), declares("source_control:CreateBranch")],
)
async def create_repo_branch(
    body: BranchCreateRequest,
    current_user: User = Depends(get_current_user_required),
    source_control: SourceControlService | None = Depends(_get_source_control_service),
    iam: IIAMService | None = Depends(get_iam),
) -> BranchResponse:
    await authz.require("WriteCode", user=current_user, workspace=body.workspace_id)
    require_ref(body.name, "branch")
    require_ref(body.source_branch, "source branch")
    repo = _default_repo_id(body.repo_id)
    if not repo or source_control is None:
        raise HTTPException(status_code=503, detail="No git backend configured.")
    await authorize_repo(iam, repo, body.workspace_id, write=True)
    try:
        branch = await run_in_threadpool(
            source_control.create_branch,
            repo_id=repo,
            name=body.name,
            from_ref=body.source_branch,
        )
    except BranchNameConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except SourceControlError as exc:
        raise source_control_error(exc) from exc
    return BranchResponse(name=branch.name, protected=branch.protected)


@router.delete(
    "/branches",
    dependencies=[guard("WriteCode"), declares("source_control:DeleteBranch")],
)
async def delete_repo_branch(
    workspace_id: str,
    name: str,
    repo_id: str | None = None,
    source_control: SourceControlService | None = Depends(_get_source_control_service),
    iam: IIAMService | None = Depends(get_iam),
) -> dict[str, bool]:
    """Delete a branch. ``name`` may contain slashes (url-encoded)."""
    require_ref(name, "branch")
    repo = _default_repo_id(repo_id)
    if not repo or source_control is None:
        raise HTTPException(status_code=503, detail="No git backend configured.")
    await authorize_repo(iam, repo, workspace_id, write=True)
    try:
        await run_in_threadpool(source_control.delete_branch, repo_id=repo, name=name)
    except SourceControlError as exc:
        raise source_control_error(exc) from exc
    return {"ok": True}


@router.get("/repo", dependencies=[guard("ReadCode")])
async def get_repo() -> RepoResponse:
    """The default repo id (back-compat for callers without a selector)."""
    return RepoResponse(repo_id=settings.coding_repo_id)
