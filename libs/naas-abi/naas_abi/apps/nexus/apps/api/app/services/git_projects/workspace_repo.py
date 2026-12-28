"""The workspace's Code repository, where its git-backed projects live.

One repository per workspace: its default repository (``WorkspaceModel.
coding_default_repo_id``, the code section's ``GET/PUT /default-repo``) when IAM
places it in the workspace. A workspace without one gets it on first use: Nexus
creates ``<owner>/<workspace slug>`` as itself (``api``) in the workspace's
container, places it there (``repo_access.place_created_repo``) and records it as
the default. The deployment's shared repository is the platform's, never a
workspace's: a workspace whose default is that one gets a repository of its own,
and its default is left as it was.

Finding never creates: reading a workspace's projects makes nothing.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import replace
from typing import Any

from naas_abi.apps.nexus.apps.api.app.core.config import settings
from naas_abi.apps.nexus.apps.api.app.models import WorkspaceModel
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.repo_access import (
    SERVICE,
    RepoNameTaken,
    canonical_repo_id,
    place_created_repo,
)
from naas_abi.apps.nexus.apps.api.app.services.git_projects.port import ProjectError
from naas_abi.apps.nexus.apps.api.app.services.iam import runtime
from naas_abi.apps.nexus.apps.api.app.services.iam.names import SERVICE as NEXUS
from naas_abi.apps.nexus.apps.api.app.services.iam.names import (
    WORKSPACE,
    workspace_container,
    workspace_of,
)
from naas_abi_core import logger
from naas_abi_core.engine.call_context import (
    as_service_account,
    current_call_context,
    use_call_context,
)
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.source_control.SourceControlPorts import (
    RepoExistsError,
    RepoNotFoundError,
)
from naas_abi_core.services.source_control.SourceControlService import SourceControlService
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


class WorkspaceRepoUnavailableError(ProjectError):
    """No IAM, or no git storage: the workspace's repository cannot be resolved."""


def repo_owner() -> str:
    """The forge owner of the repositories Nexus creates (the shared one's)."""
    owner = (settings.coding_repo_id or "").split("/", 1)[0]
    return owner or "abi"


def _names(base: str, workspace_id: str) -> list[str]:
    name = _NAME_RE.sub("-", base).strip("-._")[:80] or "workspace"
    digest = hashlib.sha1(workspace_id.encode("utf-8")).hexdigest()[:6]
    return [name, f"{name}-{digest}"]


def _iam() -> Any:
    try:
        return runtime.iam()
    except runtime.IAMUnavailableError as exc:
        raise WorkspaceRepoUnavailableError("Authorization is unavailable.") from exc


def _owned(iam: Any, sc: SourceControlService, repo_id: str, workspace_id: str) -> bool:
    """Whether ``repo_id`` exists and IAM places it in ``workspace_id`` itself
    (the shared repository, on the platform, is no workspace's)."""
    with as_service_account("api"):
        placed = iam.resolve_placement(SERVICE, canonical_repo_id(repo_id))
        if workspace_of(placed) != workspace_id:
            return False
        try:
            sc.list_branches(repo_id=repo_id)
        except RepoNotFoundError:
            return False
    return True


def _create(
    iam: Any,
    sc: SourceControlService,
    repo_id: str,
    workspace_id: str,
    organization_id: str | None,
) -> bool:
    """Create ``repo_id`` for the workspace, as ``api`` in its container, and
    place it there; False when the name is another's."""
    owner, _, name = repo_id.partition("/")
    with as_service_account("api"):
        container = iam.container(NEXUS, WORKSPACE, workspace_id) or workspace_container(
            organization_id, workspace_id
        )
        context = replace(current_call_context(), container=container)
        try:
            with use_call_context(context):
                repo = sc.create_repo(owner=owner, name=name, private=True, auto_init=True)
        except (RepoExistsError, RepoNotFoundError, PermissionDeniedError):
            # The name exists, in any letter case, or another container holds it.
            return False
    try:
        place_created_repo(iam, repo, workspace_id, organization_id)
    except RepoNameTaken:
        return False
    logger.info(f"Created the Code repository {repo_id} of workspace {workspace_id}")
    return True


async def _workspace_row(db: AsyncSession | None, workspace_id: str) -> WorkspaceModel | None:
    if db is None:
        return None
    return (
        await db.execute(select(WorkspaceModel).where(WorkspaceModel.id == workspace_id))
    ).scalar_one_or_none()


async def _resolve(
    db: AsyncSession | None,
    sc: SourceControlService,
    workspace_id: str,
    *,
    create: bool,
) -> str | None:
    iam = _iam()
    row = await _workspace_row(db, workspace_id)
    stored = row.coding_default_repo_id if row is not None else None
    if stored and await run_in_threadpool(_owned, iam, sc, stored, workspace_id):
        return stored
    candidates = [
        f"{repo_owner()}/{name}"
        for name in _names(row.slug if row is not None else workspace_id, workspace_id)
    ]
    found = None
    for repo_id in candidates:
        if await run_in_threadpool(_owned, iam, sc, repo_id, workspace_id):
            found = repo_id
            break
    if found is None and create:
        organization_id = row.organization_id if row is not None else None
        for repo_id in candidates:
            made = await run_in_threadpool(_create, iam, sc, repo_id, workspace_id, organization_id)
            # A concurrent first use made it: it is the workspace's all the same.
            if made or await run_in_threadpool(_owned, iam, sc, repo_id, workspace_id):
                found = repo_id
                break
        if found is None:
            raise WorkspaceRepoUnavailableError("No repository name is free for this workspace.")
    if found is not None and row is not None and not stored:
        row.coding_default_repo_id = found
        await db.commit()  # type: ignore[union-attr]
    return found


async def find_workspace_repo(
    db: AsyncSession | None, sc: SourceControlService, workspace_id: str
) -> str | None:
    """The workspace's Code repository, or None while it has none."""
    return await _resolve(db, sc, workspace_id, create=False)


async def ensure_workspace_repo(
    db: AsyncSession | None, sc: SourceControlService, workspace_id: str
) -> str:
    """The workspace's Code repository, created and recorded on first use."""
    repo_id = await _resolve(db, sc, workspace_id, create=True)
    assert repo_id is not None
    return repo_id
