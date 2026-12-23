"""A ``SlidesSession`` for tests: the Slides tools on git on disk, without the API.

session = LocalSlides(tmp_path)          # a sealed browser that measures clean
bind_slides_session(session)
slides_tools()  # ... act on the workspace's decks of ``session``
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from naas_abi_core.services.source_control.adapters.secondary.LocalGitAdapter import (
    LocalGitAdapter,
)
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)

from naas_abi.apps.nexus.slides.testing import CleanBrowser

# The module's tools/ folder is imported when the engine loads (ModuleToolLoader): the
# API's modules are imported only when a test uses this, or they would import the
# Nexus database before its settings are set, on the default PostgreSQL URL.
if TYPE_CHECKING:
    from naas_abi.apps.nexus.apps.api.app.services.slides.workspace import (
        SlidesWorkspace,
    )

REPO = "abi/team"


class LocalSlides:
    """A ``SlidesSession`` on git on disk: the workspace's repository is made by the
    first deck, IAM records what it was asked, pictures go to a dict."""

    def __init__(self, root: Path, browser: Any = None) -> None:
        self.sc = SourceControlService(LocalGitAdapter(repos_root=str(root / "git")))
        self.workspace_id = "ws-1"
        self.actor = SimpleNamespace(id="user-1", email="ada@example.com", name="Ada")
        self.browser = browser or CleanBrowser()
        self.asked: list[tuple[str, str]] = []
        self.pictures: dict[str, bytes] = {}
        self.made = False
        self._workspace: SlidesWorkspace | None = None

    def _decks(self, create: bool):
        from naas_abi.apps.nexus.apps.api.app.services.slides.factory import (
            slides_decks,
        )

        if create and not self.made:
            self.sc.ensure_repo(owner="abi", name="team")
            self.made = True
        return slides_decks(
            self.sc, self.workspace_id, REPO if self.made else None, platform_repo_id=""
        )

    def workspace(self) -> SlidesWorkspace:
        from naas_abi.apps.nexus.apps.api.app.services.git_projects.port import (
            ProjectAuthor,
        )
        from naas_abi.apps.nexus.apps.api.app.services.slides.workspace import (
            SlidesWorkspace,
        )

        if self._workspace is None:
            self._workspace = SlidesWorkspace(
                workspace_id=self.workspace_id,
                decks=self._decks,
                author=ProjectAuthor(
                    user_id="user-1", name="Ada", email="ada@example.com"
                ),
                browser=self.browser,
                authorize=lambda action, slug: self.asked.append((action, slug)),
            )
        return self._workspace

    def save_image(self, slug: str, filename: str, payload: bytes) -> str:
        path = f"operations/slides/{slug}/assets/{filename}"
        self.pictures[path] = payload
        return path

    def document(self, slug: str) -> dict[str, Any]:
        decks = self.workspace().decks()
        document = decks.read_document(decks.get(slug))
        assert document is not None
        return document

    def files(self, slug: str) -> set[str]:
        decks = self.workspace().decks()
        return {
            entry.name.rsplit("/", 1)[-1] for entry in decks.list_dir(decks.get(slug))
        }
