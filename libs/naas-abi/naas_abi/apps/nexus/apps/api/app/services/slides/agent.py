"""The Slides agent's tools on the write path, bound at the chat boundary.

    bind_agent_slides(request, user, workspace_id)    # in the chat stream, per turn

The tools (``naas_abi/tools/slides_tools.py``) run on the agent's thread; what needs
the event loop (the workspace's Code repository, made on the first deck; the
workspace's theme; IAM; the drive) runs on the API's loop through ``LoopBridge``,
each call with its own database session. The agent acts for the signed-in user:
every operation is checked in IAM as that user (``CreateProject``,
``EditProject``, ``SaveProject``, ``PublishProject``…), like the routes.

``export_deck`` goes through the export port (``slides/export_port.py``): the API
registers ``WorkspaceDeckExporter`` when it starts (``register_deck_exporter``), which
runs the export route's service (``deck_export_service``) on the API's loop, as the
user, into the deck's workspace drive.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

from fastapi import HTTPException
from naas_abi.apps.nexus.apps.api.app.services.iam import authz
from naas_abi.apps.nexus.apps.api.app.services.slides import drive_assets
from naas_abi.apps.nexus.apps.api.app.services.slides.decks import DeckError, SlidesDecks
from naas_abi.apps.nexus.apps.api.app.services.slides.factory import (
    LoopBridge,
    author_of,
    files_service,
    object_storage,
    open_decks,
    picture_loader,
)
from naas_abi.apps.nexus.apps.api.app.services.slides.workspace import SlidesWorkspace
from naas_abi.apps.nexus.slides.export_port import (
    DeckExportPort,
    DeckRef,
    ExportFormat,
    set_deck_exporter,
)
from naas_abi.apps.nexus.slides.port import SealedBrowserPort

_KIND = "slides"


class DeckAccessDenied(DeckError):
    """IAM refuses the user this operation on the deck."""


def _default_sessions() -> Any:
    from naas_abi.apps.nexus.apps.api.app.core.database import AsyncSessionLocal

    return AsyncSessionLocal


class AgentSlides:
    """The workspace's decks for the agent of one chat turn (``SlidesSession``)."""

    def __init__(
        self,
        *,
        app: Any,
        user: Any,
        workspace_id: str,
        loop: asyncio.AbstractEventLoop,
        sessions: Callable[[], Any] | None = None,
        browser: SealedBrowserPort | None = None,
    ) -> None:
        self.app = app
        self.actor = user
        self.workspace_id = workspace_id
        self.bridge = LoopBridge(loop)
        self._sessions = sessions or _default_sessions()
        self._browser = browser
        self._workspace: SlidesWorkspace | None = None

    # -- what runs on the loop ----------------------------------------------------------

    async def _open(self, create: bool) -> SlidesDecks:
        async with self._sessions() as db:
            return await open_decks(
                SimpleNamespace(app=self.app), db, self.workspace_id, create=create
            )  # type: ignore[arg-type]

    async def _theme(self) -> Any:
        from naas_abi.apps.nexus.apps.api.app.services.slides.theme import (
            resolve_workspace_theme,
        )

        async with self._sessions() as db:
            return await resolve_workspace_theme(db, self.workspace_id)

    async def _require(self, action: str, slug: str) -> None:
        await authz.require(
            action,
            user=self.actor,
            workspace=self.workspace_id,
            id=(_KIND, slug),
            feature=_KIND,
        )

    def authorize(self, action: str, slug: str) -> None:
        try:
            self.bridge.run(self._require(action, slug))
        except HTTPException as exc:
            raise DeckAccessDenied(str(exc.detail)) from exc

    # -- SlidesSession -------------------------------------------------------------------

    def workspace(self) -> SlidesWorkspace:
        if self._workspace is None:
            from naas_abi.apps.nexus.apps.api.app.services.slides.deck_check import (
                default_browser,
            )
            from naas_abi.apps.nexus.apps.api.app.services.slides.theme import (
                theme_logo_pictures,
            )

            browser = self._browser or getattr(self.app.state, "slides_browser", None)
            theme = self.bridge.run(self._theme())
            self._workspace = SlidesWorkspace(
                workspace_id=self.workspace_id,
                decks=lambda create: self.bridge.run(self._open(create)),
                author=author_of(self.actor),
                browser=browser or default_browser(),
                theme=theme,
                assets=picture_loader(
                    self.bridge,
                    self.actor,
                    self.workspace_id,
                    lambda: files_service(self.app),
                    lambda: theme_logo_pictures(lambda: object_storage(self.app), theme),
                ),
                authorize=self.authorize,
            )
        return self._workspace

    def save_image(self, slug: str, filename: str, payload: bytes) -> str:
        self.authorize("EditProject", slug)
        self.bridge.run(
            drive_assets.save_deck_asset(
                self.actor, self.workspace_id, slug, filename, payload, files_service(self.app)
            )
        )
        return drive_assets.deck_drive_path(slug, "assets", filename)


def bind_agent_slides(app: Any, user: Any, workspace_id: str | None) -> AgentSlides | None:
    """Bind the Slides tools of this chat turn to the workspace, for ``user``; none
    without a workspace. Call it on the event loop, before the agent's thread starts.
    Without ``app`` the engine's services are used (source control, the drive) and
    the process's Chromium pool."""
    from naas_abi.tools.slides_tools import bind_slides_session

    if not workspace_id:
        bind_slides_session(None)
        return None
    session = AgentSlides(
        app=app if app is not None else SimpleNamespace(state=SimpleNamespace()),
        user=user,
        workspace_id=str(workspace_id),
        loop=asyncio.get_running_loop(),
    )
    bind_slides_session(session)
    return session


class WorkspaceDeckExporter(DeckExportPort):
    """The export port on the export route's service: ``ExportProject`` on the deck,
    then the export made and kept in its workspace drive, as ``deck.actor``. Called
    from the agent's thread, run on the API's loop."""

    # A PPTX goes through Chromium and the LibreOffice parity gate: more than a save.
    TIMEOUT = 300.0

    def __init__(
        self,
        app: Any,
        loop: asyncio.AbstractEventLoop,
        sessions: Callable[[], Any] | None = None,
    ) -> None:
        self.app = app
        self.bridge = LoopBridge(loop, timeout=self.TIMEOUT)
        self._sessions = sessions or _default_sessions()

    async def _export(self, deck: DeckRef, format: ExportFormat) -> str:
        from naas_abi.apps.nexus.apps.api.app.services.slides.adapters.primary.slides__primary_adapter__FastAPI import (  # noqa: E501
            deck_export_service,
        )

        await authz.require(
            "ExportProject",
            user=deck.actor,
            workspace=deck.workspace_id,
            id=(_KIND, deck.slug),
            feature=_KIND,
        )
        async with self._sessions() as db:
            service = deck_export_service(
                SimpleNamespace(app=self.app),  # type: ignore[arg-type]
                db,
                deck.actor,  # type: ignore[arg-type]
                deck.workspace_id,
                commit=deck.commit,
            )
            return await service.export(deck.slug, format)

    def export(self, deck: DeckRef, format: ExportFormat) -> str:
        return self.bridge.run(self._export(deck, format))


def register_deck_exporter(app: Any) -> None:
    """Wire the export port to this API (its start, on its loop)."""
    set_deck_exporter(WorkspaceDeckExporter(app, asyncio.get_running_loop()))


__all__ = [
    "AgentSlides",
    "DeckAccessDenied",
    "WorkspaceDeckExporter",
    "bind_agent_slides",
    "register_deck_exporter",
]
