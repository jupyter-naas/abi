"""Wire a workspace's decks to the engine's source control and the workspace repo."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException, Request
from naas_abi.apps.nexus.apps.api.app.core.config import settings
from naas_abi.apps.nexus.apps.api.app.services.git_projects.adapters.secondary.source_control import (  # noqa: E501
    GitProjectRepository,
)
from naas_abi.apps.nexus.apps.api.app.services.git_projects.workspace_repo import (
    ensure_workspace_repo,
    find_workspace_repo,
)
from naas_abi.apps.nexus.apps.api.app.services.slides.decks import (
    BRANCH_PREFIX,
    DeckKey,
    DeckSource,
    LegacyDeckKey,
    SlidesDecks,
    workspace_segment,
)
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)
from sqlalchemy.ext.asyncio import AsyncSession

FORGEJO_NOT_CONFIGURED = "Forgejo is not configured. Slides needs git storage."


def source_control(request: Request) -> SourceControlService:
    service = getattr(request.app.state, "source_control", None)
    if service is not None:
        return service
    try:
        from naas_abi import ABIModule

        service = ABIModule.get_instance().engine.services.source_control
        request.app.state.source_control = service
        return service
    except Exception as exc:
        raise HTTPException(status_code=503, detail=FORGEJO_NOT_CONFIGURED) from exc


def slides_decks(
    sc: SourceControlService,
    workspace_id: str,
    repo_id: str | None,
    *,
    platform_repo_id: str | None = None,
) -> SlidesDecks:
    """The workspace's decks: its Code repository's, then the platform
    repository's legacy ones (``slides/<workspace>/<deck>``, then the unscoped
    ``slides/<deck>`` that name the workspace)."""
    sources: list[DeckSource] = []
    if repo_id:
        sources.append(
            DeckSource(
                repository=GitProjectRepository(
                    sc, repo_id, branch_prefix=lambda _ws: BRANCH_PREFIX
                ),
                key=DeckKey,
                legacy=False,
                repo_id=repo_id,
            )
        )
    platform = platform_repo_id if platform_repo_id is not None else settings.coding_repo_id
    if platform and platform != repo_id:
        segment = workspace_segment(workspace_id)

        def scoped(slug: str) -> Any:
            return LegacyDeckKey(slug, segment)

        def unscoped(slug: str) -> Any:
            return LegacyDeckKey(slug)

        sources.append(
            DeckSource(
                repository=GitProjectRepository(
                    sc, platform, branch_prefix=lambda _ws: f"{BRANCH_PREFIX}{segment}/"
                ),
                key=scoped,
                legacy=True,
                owners="unclaimed",
                repo_id=platform,
            )
        )
        sources.append(
            DeckSource(
                repository=GitProjectRepository(
                    sc, platform, branch_prefix=lambda _ws: BRANCH_PREFIX
                ),
                key=unscoped,
                legacy=True,
                owners="ours",
                repo_id=platform,
            )
        )
    return SlidesDecks(workspace_id, sources)


async def open_decks(
    request: Request,
    db: AsyncSession | None,
    workspace_id: str,
    *,
    create: bool = False,
) -> SlidesDecks:
    """The workspace's decks; with ``create``, its Code repository is made on
    first use (a new deck), else a workspace without one lists legacy decks only."""
    sc = source_control(request)
    resolve = ensure_workspace_repo if create else find_workspace_repo
    repo_id = await resolve(db, sc, workspace_id)
    return slides_decks(sc, workspace_id, repo_id)
