"""The workspace's GitHub link and Publish (#2210), settings of the code section.

* ``GET /github-link``: the link as anyone of the code section
  sees it (the repository, the folder, whether a token is saved, the workspace's
  Code repository), never the token. Publish shows on that repository's page.
* ``PUT`` / ``DELETE``: link or unlink, for the workspace's owners and admins
  (``SetDefaultRepo``, the code section's settings), recorded as a configuration
  change.
* ``POST /github-link/publish``: a review branch and a draft
  pull request of the module, for those who write code (``WriteCode``).

No response carries the token, and nothing logs it.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
    User,
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.core.database import get_db
from naas_abi.apps.nexus.apps.api.app.models import WorkspaceModel
from naas_abi.apps.nexus.apps.api.app.services.audit import audited_change
from naas_abi.apps.nexus.apps.api.app.services.git_projects.adapters.secondary.github import (
    GitHubRepoPublisher,
)
from naas_abi.apps.nexus.apps.api.app.services.git_projects.adapters.secondary.source_control import (  # noqa: E501
    GitProjectRepository,
)
from naas_abi.apps.nexus.apps.api.app.services.git_projects.port import (
    ProjectAuthor,
    ProjectError,
)
from naas_abi.apps.nexus.apps.api.app.services.git_projects.workspace_repo import (
    find_workspace_repo,
)
from naas_abi.apps.nexus.apps.api.app.services.github_link.adapters.secondary.database import (
    GitHubLinkStoreDatabase,
)
from naas_abi.apps.nexus.apps.api.app.services.github_link.port import (
    GitHubLinkError,
    NothingToPublishError,
    NotLinkedError,
)
from naas_abi.apps.nexus.apps.api.app.services.github_link.service import (
    GitHubLinkService,
    PublisherFactory,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.guards import guard
from naas_abi.apps.nexus.apps.api.app.services.slides.decks import BRANCH_PREFIX
from naas_abi.apps.nexus.apps.api.app.services.slides.factory import source_control
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter()

ADMINS_ONLY = "Only a workspace owner/admin can link it to GitHub."


class GitHubLinkResponse(BaseModel):
    linked: bool
    repo: str | None = None
    folder: str | None = None
    token_set: bool = False
    # The workspace's Code repository: the page that shows Publish.
    code_repo_id: str | None = None


class GitHubLinkRequest(BaseModel):
    repo: str = Field(..., min_length=1, max_length=300)
    folder: str = Field(..., min_length=1, max_length=500)
    # Empty or absent: keep the saved token.
    token: str | None = Field(default=None, max_length=500)


class PublishResponse(BaseModel):
    branch: str
    url: str | None
    commit_sha: str | None
    pull_request_url: str | None
    target_path: str


def get_publisher_factory() -> PublisherFactory:
    def build(repo: str, token: str) -> GitHubRepoPublisher:
        return GitHubRepoPublisher(repo=repo, token=token, base_branch=None)

    return build


def _service(db: AsyncSession, publisher: PublisherFactory) -> GitHubLinkService:
    return GitHubLinkService(GitHubLinkStoreDatabase(db), publisher)


def _author(user: User) -> ProjectAuthor:
    email = str(user.email or "")
    name = (user.name or "").strip() or email.split("@", 1)[0] or "abi-user"
    return ProjectAuthor(user_id=str(user.id), name=name, email=email)


async def _workspace(db: AsyncSession, workspace_id: str) -> WorkspaceModel:
    row = (
        await db.execute(select(WorkspaceModel).where(WorkspaceModel.id == workspace_id))
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Workspace not found.")
    return row


async def _code_repo(
    request: Request, db: AsyncSession, workspace_id: str
) -> tuple[Any, str | None]:
    """The source control service and the workspace's Code repository (None while
    it has none, or without git storage)."""
    try:
        sc = source_control(request)
        return sc, await find_workspace_repo(db, sc, workspace_id)
    except (HTTPException, ProjectError):
        return None, None


@router.get("", dependencies=[guard("ReadCode")])
async def get_github_link(
    workspace_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    publisher: PublisherFactory = Depends(get_publisher_factory),
) -> GitHubLinkResponse:
    link = await _service(db, publisher).read(workspace_id)
    if link is None:
        return GitHubLinkResponse(linked=False)
    _, code_repo_id = await _code_repo(request, db, workspace_id)
    return GitHubLinkResponse(
        linked=link.token_set,
        repo=link.repo,
        folder=link.folder,
        token_set=link.token_set,
        code_repo_id=code_repo_id,
    )


@router.put("", dependencies=[guard("SetDefaultRepo", denied=ADMINS_ONLY)])
async def put_github_link(
    workspace_id: str,
    body: GitHubLinkRequest,
    request: Request,
    current_user: User = Depends(get_current_user_required),
    db: AsyncSession = Depends(get_db),
    publisher: PublisherFactory = Depends(get_publisher_factory),
) -> GitHubLinkResponse:
    await _workspace(db, workspace_id)
    service = _service(db, publisher)

    async def link() -> Any:
        return await service.link(
            workspace_id, repo=body.repo, folder=body.folder, token=body.token
        )

    try:
        # A configuration change of the workspace's code settings, recorded first.
        saved = await audited_change(
            "settings.",
            "code",
            "link_github",
            workspace_id,
            link,
            user=current_user,
            detail=f"GitHub repository {body.repo.strip()}, folder {body.folder.strip()}",
        )
    except GitHubLinkError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except ProjectError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    _, code_repo_id = await _code_repo(request, db, workspace_id)
    return GitHubLinkResponse(
        linked=True,
        repo=saved.repo,
        folder=saved.folder,
        token_set=True,
        code_repo_id=code_repo_id,
    )


@router.delete("", dependencies=[guard("SetDefaultRepo", denied=ADMINS_ONLY)])
async def delete_github_link(
    workspace_id: str,
    current_user: User = Depends(get_current_user_required),
    db: AsyncSession = Depends(get_db),
    publisher: PublisherFactory = Depends(get_publisher_factory),
) -> GitHubLinkResponse:
    await _workspace(db, workspace_id)
    service = _service(db, publisher)

    async def unlink() -> None:
        await service.unlink(workspace_id)

    await audited_change(
        "settings.",
        "code",
        "unlink_github",
        workspace_id,
        unlink,
        user=current_user,
        detail="GitHub repository unlinked",
    )
    return GitHubLinkResponse(linked=False)


@router.post("/publish", dependencies=[guard("WriteCode")])
async def publish_to_github(
    workspace_id: str,
    request: Request,
    current_user: User = Depends(get_current_user_required),
    db: AsyncSession = Depends(get_db),
    publisher: PublisherFactory = Depends(get_publisher_factory),
) -> PublishResponse:
    workspace = await _workspace(db, workspace_id)
    sc, repo_id = await _code_repo(request, db, workspace_id)
    module = (
        GitProjectRepository(sc, repo_id, branch_prefix=lambda _ws: BRANCH_PREFIX)
        if sc is not None and repo_id
        else None
    )
    try:
        submission = await _service(db, publisher).publish(
            workspace_id,
            module=module,
            workspace_slug=workspace.slug,
            workspace_name=workspace.name,
            author=_author(current_user),
        )
    except (NotLinkedError, NothingToPublishError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ProjectError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    return PublishResponse(
        branch=submission.branch,
        url=submission.url,
        commit_sha=submission.commit_sha,
        pull_request_url=submission.pull_request_url,
        target_path=submission.target_path,
    )
