"""Wire a workspace's decks to the engine's source control and the workspace repo, and
the write path (``workspace.SlidesWorkspace``) to the event loop."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine, Mapping
from types import SimpleNamespace
from typing import Any, TypeVar

from fastapi import HTTPException, Request
from naas_abi.apps.nexus.apps.api.app.core.config import settings
from naas_abi.apps.nexus.apps.api.app.services.git_projects.adapters.secondary.source_control import (  # noqa: E501
    GitProjectRepository,
)
from naas_abi.apps.nexus.apps.api.app.services.git_projects.port import ProjectAuthor
from naas_abi.apps.nexus.apps.api.app.services.git_projects.workspace_repo import (
    ensure_workspace_repo,
    find_workspace_repo,
)
from naas_abi.apps.nexus.apps.api.app.services.slides import drive_assets
from naas_abi.apps.nexus.apps.api.app.services.slides.decks import (
    BRANCH_PREFIX,
    DeckKey,
    DeckSource,
    LegacyDeckKey,
    SlidesDecks,
    workspace_segment,
)
from naas_abi.apps.nexus.apps.api.app.services.slides.workspace import SlidesWorkspace
from naas_abi.apps.nexus.slides.render import sealed_assets
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)
from sqlalchemy.ext.asyncio import AsyncSession

T = TypeVar("T")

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


class LoopBridge:
    """Run a coroutine on the API's event loop from a worker thread (a route's
    ``run_in_threadpool``, the agent's thread) and wait for its result."""

    def __init__(self, loop: asyncio.AbstractEventLoop, timeout: float = 120.0) -> None:
        self.loop = loop
        self.timeout = timeout

    def run(self, coroutine: Coroutine[Any, Any, T]) -> T:
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is self.loop:
            coroutine.close()
            raise RuntimeError("LoopBridge.run is called off the event loop, from a thread")
        return asyncio.run_coroutine_threadsafe(coroutine, self.loop).result(self.timeout)


def author_of(user: Any) -> ProjectAuthor:
    """Who a commit is by: the signed-in user (Nexus writes as itself)."""
    email = str(getattr(user, "email", "") or "")
    name = (getattr(user, "name", "") or "").strip() or email.split("@", 1)[0] or "abi-user"
    return ProjectAuthor(user_id=str(getattr(user, "id", "") or ""), name=name, email=email)


def files_service(app: Any) -> Any:
    """The Files service of the workspace drive (a deck's pictures)."""
    from naas_abi.apps.nexus.apps.api.app.services.files.adapters.primary.files__primary_adapter__dependencies import (  # noqa: E501
        get_files_service,
        get_object_storage,
    )

    return get_files_service(get_object_storage(SimpleNamespace(app=app)))


def object_storage(app: Any) -> Any:
    """The object storage the organizations' logos are kept in."""
    from naas_abi.apps.nexus.apps.api.app.services.files.adapters.primary.files__primary_adapter__dependencies import (  # noqa: E501
        get_object_storage,
    )

    return get_object_storage(SimpleNamespace(app=app))


def picture_loader(
    bridge: LoopBridge,
    user: Any,
    workspace_id: str,
    files: Callable[[], Any],
    logos: Callable[[], Mapping[str, str]] = dict,
) -> Callable[[Any], Any]:
    """The pictures of documents, read from the workspace drive as ``user``, and the
    theme's logos (``logos``: ``theme_logo_pictures``, read once, when a render first
    needs them): a render fetches nothing, so the chrome's logo is a ``data:`` URI too."""
    read: list[Mapping[str, str]] = []

    def theme_logos() -> Mapping[str, str]:
        if not read:
            read.append(logos())
        return read[0]

    def load(documents: Any) -> Any:
        found_logos = theme_logos()
        if not drive_assets.picture_sources(documents):
            if not found_logos:
                return sealed_assets
            return lambda src: src if src.startswith("data:") else found_logos.get(src)
        found = bridge.run(drive_assets.deck_assets(user, workspace_id, files(), documents))
        return lambda src: (
            src if src.startswith("data:") else found.get(src) or found_logos.get(src)
        )

    return load


async def open_workspace(
    request: Request,
    db: AsyncSession | None,
    user: Any,
    workspace_id: str,
) -> SlidesWorkspace:
    """The workspace's decks for the routes (which authorize themselves): read now,
    its Code repository made on the first deck."""
    from naas_abi.apps.nexus.apps.api.app.services.slides.deck_check import slides_browser
    from naas_abi.apps.nexus.apps.api.app.services.slides.theme import (
        resolve_workspace_theme,
        theme_logo_pictures,
    )

    found = await open_decks(request, db, workspace_id)
    bridge = LoopBridge(asyncio.get_running_loop())
    theme = await resolve_workspace_theme(db, workspace_id) if db is not None else None

    def decks(create: bool) -> SlidesDecks:
        if not create or found.workspace is not None:
            return found
        return bridge.run(open_decks(request, db, workspace_id, create=True))

    return SlidesWorkspace(
        workspace_id=workspace_id,
        decks=decks,
        author=author_of(user),
        browser=slides_browser(request),
        theme=theme,
        assets=picture_loader(
            bridge,
            user,
            workspace_id,
            lambda: files_service(request.app),
            lambda: theme_logo_pictures(lambda: object_storage(request.app), theme),
        ),
    )
