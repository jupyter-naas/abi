"""The one write path of a workspace's decks: the agent, the editor and the CLI.

Every write of a ``deck.json`` goes through ``SlidesWorkspace.save``:

1. the agenda is set to the sections (``render.sync_agenda``);
2. schema, then structure, then render (``deck_check.check_deck``, the deck's
   template and theme, its pictures resolved from the drive), only the slides that
   changed since ``base`` measured again, and only when ``base`` was itself saved
   here on the same theme measurements and layouts (its ``render_check`` stamp in
   ``project.json``); otherwise the whole deck;
3. one commit, only if the deck's head is still ``base`` (the version the writer
   read). Otherwise ``DeckConflictError``: two writes from the same base never both
   land, the second is refused, never merged.

A failing check raises ``DeckRejected`` with the report; nothing is committed. A deck
without ``deck.json`` (made before layouts, or a legacy deck of the platform
repository) is read-only: ``DeckReadOnlyError``.

``deck.html`` is derived, never stored: ``render_html`` draws it from ``deck.json`` and
the workspace's theme on every read, so a branding change shows at the next read and
there is one source of truth. A ``deck.html`` a deck still carries from before is
removed by its next write.

The class is synchronous: routes run it off the event loop (``run_in_threadpool``), the
agent's tools on the agent's thread. What it needs from the event loop (making the
workspace's repository, reading pictures from the drive, IAM) comes through the
callables it is given.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.git_projects.port import ProjectAuthor
from naas_abi.apps.nexus.apps.api.app.services.slides.deck_check import (
    REFUSED,
    check_deck,
    deck_contract,
    layout_dirs,
    render_stamp,
)
from naas_abi.apps.nexus.apps.api.app.services.slides.decks import (
    DECK_HTML,
    DECK_JSON,
    SLUG_RE,
    Deck,
    DeckError,
    DeckExistsError,
    DeckReadOnlyError,
    SlidesDecks,
    document_bytes,
)
from naas_abi.apps.nexus.apps.api.app.services.slides.templates import (
    DEFAULT_TEMPLATE_ID,
    SlidesTemplate,
    UnknownTemplateError,
    default_template_id,
    find_template,
    on_theme,
    starter_deck,
)
from naas_abi.apps.nexus.slides.contract import DeckContract
from naas_abi.apps.nexus.slides.gallery import gallery_assets, layout_samples
from naas_abi.apps.nexus.slides.operations import layout_brief, layout_catalogue, outline
from naas_abi.apps.nexus.slides.port import SealedBrowserPort
from naas_abi.apps.nexus.slides.render import (
    AssetResolver,
    RenderOptions,
    render_deck_html,
    sealed_assets,
    sync_agenda,
)
from naas_abi.apps.nexus.slides.report import Report
from naas_abi.apps.nexus.slides.theme import Theme

logger = logging.getLogger(__name__)

_KIND = "slides"
# ``project.json``: what the last checked save was measured on (``render_stamp``).
RENDER_STAMP = "render_check"
NOT_LAYOUTS = (
    "This deck was made before layouts (deck.html): it is read-only. "
    "Create a new deck to edit it on layouts."
)

# Pictures of the documents (the deck, its base) to a resolver: drive path -> data: URI.
AssetLoader = Callable[[Sequence[Mapping[str, Any] | None]], AssetResolver]
# The workspace's decks; True makes its Code repository when it has none.
DecksProvider = Callable[[bool], SlidesDecks]
# An IAM check for the user the workspace acts for: (action, deck slug or "-").
Authorize = Callable[[str, str], None]


class DeckRejected(DeckError):
    """The deck fails its checks: nothing was saved. ``report`` says why."""

    def __init__(self, report: Report) -> None:
        super().__init__(f"{REFUSED.format(count=len(report.violations))}\n{report.text()}")
        self.report = report

    def detail(self) -> dict[str, Any]:
        return {
            "message": REFUSED.format(count=len(self.report.violations)),
            "report": self.report.to_dict(),
        }


@dataclass
class Saved:
    deck: Deck
    document: dict[str, Any]
    commit_sha: str
    extra: dict[str, Any] = field(default_factory=dict)


def _now() -> str:
    return datetime.now(UTC).isoformat()


def slugify(title: str, limit: int = 60) -> str:
    """Kebab-case slug from a title, accents folded ("Matériaux" -> "materiaux")."""
    folded = unicodedata.normalize("NFKD", (title or "").strip().lower())
    raw = "".join(ch for ch in folded if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", "-", raw).strip("-")[:limit].strip("-")


def _no_check(action: str, slug: str) -> None:
    del action, slug


def _no_pictures(documents: Sequence[Mapping[str, Any] | None]) -> AssetResolver:
    del documents
    return sealed_assets


class SlidesWorkspace:
    """A workspace's decks, read and written for one user."""

    def __init__(
        self,
        *,
        workspace_id: str,
        decks: DecksProvider,
        author: ProjectAuthor,
        browser: SealedBrowserPort,
        theme: Theme | None = None,
        assets: AssetLoader = _no_pictures,
        authorize: Authorize = _no_check,
    ) -> None:
        self.workspace_id = workspace_id
        self._decks = decks
        self._opened: SlidesDecks | None = None
        self.author = author
        self.browser = browser
        self.theme = theme
        self.assets = assets
        self.authorize = authorize

    # -- the decks ----------------------------------------------------------------------

    def decks(self, *, create: bool = False) -> SlidesDecks:
        if self._opened is None or (create and self._opened.workspace is None):
            self._opened = self._decks(create)
        return self._opened

    def get(self, slug: str, *, action: str = "GetProject") -> Deck:
        self.authorize(action, slug)
        return self.decks().get(slug)

    def list(self) -> list[Deck]:
        self.authorize("ListProjects", "-")
        return self.decks().list()

    def template(self, template_id: str | None = None) -> SlidesTemplate:
        """A template on the workspace's theme (ABI's default; any other keeps its own)."""
        wanted = (template_id or "").strip() or default_template_id()
        try:
            found = find_template(wanted)
        except UnknownTemplateError:
            logger.warning("Slides template %r is unknown: the default applies", wanted)
            found = find_template(DEFAULT_TEMPLATE_ID)
        return on_theme(found, self.theme)

    def template_of(self, deck: Deck) -> SlidesTemplate:
        return self.template(str(deck.meta.get("template_id") or ""))

    def contract(self, deck: Deck | None = None) -> DeckContract:
        """Levels 1 and 2 of a deck's template: its catalog and capacities."""
        template = self.template_of(deck) if deck is not None else self.template()
        return deck_contract(template.theme, layout_dirs(template), self.browser)

    def layouts(self, deck: Deck | None = None) -> list[dict[str, Any]]:
        """The layouts a deck may use, with their slots and the theme's capacities."""
        contract = self.contract(deck)
        return layout_catalogue(contract.catalog, contract.capacities)

    def layout_brief(self, deck: Deck | None = None) -> dict[str, Any]:
        """The same, a few lines per layout: what a model reads (``list_layouts``)."""
        contract = self.contract(deck)
        return layout_brief(contract.catalog, contract.capacities)

    def document(self, deck: Deck) -> dict[str, Any]:
        """``deck.json``; a deck without one is read-only."""
        document = self.decks().read_document(deck)
        if document is None:
            raise DeckReadOnlyError(NOT_LAYOUTS)
        return document

    def outline(self, deck: Deck, document: Mapping[str, Any]) -> list[dict[str, Any]]:
        return outline(document, self.contract(deck).catalog)

    def render_html(self, deck: Deck, document: Mapping[str, Any], *, editing: bool = False) -> str:
        """``deck.html``: the render of ``deck.json`` on the deck's template and theme.
        ``editing``: the editor's preview, every slot drawn, empty ones as empty boxes
        (a draft is rendered as it is: its checks are the save's)."""
        template = self.template_of(deck)
        return render_deck_html(
            document,
            template.theme,
            layout_dirs=layout_dirs(template),
            assets=self.assets([document]),
            options=RenderOptions(editing=editing),
        )

    def layout_gallery(self, deck: Deck | None = None) -> dict[str, Any]:
        """The editor's Insert gallery: the catalogue, and one sample slide per layout
        rendered on the deck's theme (``html``; its slides' ids are the layouts')."""
        template = self.template_of(deck) if deck is not None else self.template()
        contract = deck_contract(template.theme, layout_dirs(template), self.browser)
        samples = layout_samples(contract.catalog, contract.capacities)
        # The samples' pictures, and the theme's logos for the chrome.
        theme_assets = self.assets([])
        html = render_deck_html(
            {**samples, "theme": template.theme_id},
            template.theme,
            catalog=contract.catalog,
            layout_dirs=layout_dirs(template),
            assets=lambda src: gallery_assets(src) or theme_assets(src),
        )
        return {
            "layouts": layout_catalogue(contract.catalog, contract.capacities),
            "html": html,
        }

    # -- the checks -------------------------------------------------------------------

    def check(
        self,
        deck: Deck | None,
        document: Mapping[str, Any],
        *,
        base: Mapping[str, Any] | None = None,
        template: SlidesTemplate | None = None,
    ) -> Report:
        """Levels 1 to 3 of ``document`` (raises ``BrowserUnavailable`` without
        Chromium, unless ``slides_render_check: optional``)."""
        template = template or (self.template_of(deck) if deck is not None else self.template())
        return check_deck(
            document,
            template,
            browser=self.browser,
            base=base,
            assets=self.assets([document, base]),
        )

    # -- the write path ---------------------------------------------------------------

    def _meta(self, deck: Deck, **changes: Any) -> dict[str, Any]:
        meta = dict(deck.meta)
        meta.update(changes)
        meta["slug"] = meta.get("slug") or deck.slug
        meta["workspace_id"] = self.workspace_id
        meta["updated_at"] = _now()
        return meta

    def save(
        self,
        deck: Deck,
        document: Mapping[str, Any],
        *,
        message: str,
        base: str | None = None,
        template: SlidesTemplate | None = None,
        **meta_changes: Any,
    ) -> Saved:
        """Check ``document`` and commit it on ``base`` (the deck's head when None)."""
        self.authorize("SaveProject", deck.slug)
        decks = self.decks()
        if deck.read_only:
            raise DeckReadOnlyError(deck.slug)
        base = base or deck.head
        saved = decks.read_document_at(deck, base) if base else None
        if saved is None and decks.read_document(deck) is None:
            raise DeckReadOnlyError(NOT_LAYOUTS)
        template = template or self.template_of(deck)
        catalog = deck_contract(template.theme, layout_dirs(template), self.browser).catalog
        document = sync_agenda(dict(document), catalog)
        report = self.check(
            deck, document, base=self._measured(deck, base, saved, template), template=template
        )
        if not report.ok:
            raise DeckRejected(report)
        stale = [DECK_HTML] if decks.read(deck, DECK_HTML) is not None else []
        meta_changes[RENDER_STAMP] = render_stamp(document, template)
        sha = decks.write_document(
            deck,
            document,
            message=message,
            author=self.author,
            meta=self._meta(deck, **meta_changes),
            base=base,
            deletes=stale,
        )
        return Saved(deck=deck, document=document, commit_sha=sha)

    @staticmethod
    def _measured(
        deck: Deck, base: str, saved: Mapping[str, Any] | None, template: SlidesTemplate
    ) -> Mapping[str, Any] | None:
        """``saved`` (``deck.json`` at ``base``) when the render check may skip its
        unchanged slides: it was saved through here, on the head whose ``project.json``
        this is, with the stamp it would have now. Else None: the whole deck is
        measured."""
        if saved is None or base != deck.head:
            return None
        stamp = deck.meta.get(RENDER_STAMP)
        return saved if stamp and stamp == render_stamp(saved, template) else None

    def apply(
        self,
        slug: str,
        operation: Callable[[dict[str, Any], DeckContract], tuple[dict[str, Any], dict[str, Any]]],
        *,
        message: str,
        base: str | None = None,
    ) -> Saved:
        """Read the deck, apply ``operation`` (deck, contract -> new deck, what to report)
        and save the result on the version read (or on ``base``)."""
        deck = self.get(slug, action="EditProject")
        if deck.read_only:
            raise DeckReadOnlyError(deck.slug)
        document = self.document(deck)
        updated, extra = operation(document, self.contract(deck))
        saved = self.save(deck, updated, message=message, base=base or deck.head)
        saved.extra = extra
        return saved

    def create(
        self,
        title: str,
        *,
        slug: str | None = None,
        template_id: str | None = None,
        slides: Sequence[Mapping[str, Any]] = (),
    ) -> Saved:
        """A new deck: its cover holding ``title`` on the template, then ``slides`` (the
        editor's starter sequence: agenda, section, content, closing), checked first
        (the cover's title must fit), then one commit. ``slug`` must be free; without
        one it comes from the title (``-2``, ``-3``… when taken)."""
        self.authorize("CreateProject", "-")
        title = (title or "").strip()
        template = self.template(template_id)
        document = starter_deck(title, template, slides)
        catalog = deck_contract(template.theme, layout_dirs(template), self.browser).catalog
        document = sync_agenda(document, catalog)
        report = self.check(None, document, template=template)
        if not report.ok:
            raise DeckRejected(report)
        decks = self.decks(create=True)
        if slug:
            if not SLUG_RE.match(slug):
                raise DeckError("Slug must be lowercase kebab-case (a-z, 0-9, hyphens).")
            if decks.find(slug) is not None:
                raise DeckExistsError(f"Slides project '{slug}' already exists")
        else:
            slug = self._free_slug(decks, slugify(title) or "deck")
        meta = {
            "slug": slug,
            "workspace_id": self.workspace_id,
            "title": title,
            "template_id": template.id,
            "theme": template.theme_id,
            "archived": False,
            "updated_at": _now(),
            "created_by": self.author.user_id,
            RENDER_STAMP: render_stamp(document, template),
        }
        deck = decks.create(
            slug,
            files={DECK_JSON: document_bytes(document)},
            meta=meta,
            message=f"feat(slides): create {slug} from {template.id}",
            author=self.author,
        )
        return Saved(deck=deck, document=document, commit_sha=deck.head or "")

    @staticmethod
    def _free_slug(decks: SlidesDecks, base: str) -> str:
        taken = {deck.slug for deck in decks.list()}
        if base not in taken and decks.find(base) is None:
            return base
        for suffix in range(2, 1000):
            candidate = f"{base[:56]}-{suffix}"
            if candidate not in taken and decks.find(candidate) is None:
                return candidate
        raise DeckExistsError("No free slug for this title")

    def rename(self, slug: str, title: str) -> Deck:
        """The deck's title (metadata; the cover's title is a slot), on the head read:
        ``DeckConflictError`` when the deck moved on, so another write of its metadata
        is never overwritten."""
        deck = self.get(slug, action="UpdateProject")
        self.decks().commit(
            deck,
            writes={},
            meta=self._meta(deck, title=title.strip()),
            message=f"chore(slides): rename {slug}",
            author=self.author,
            base=deck.head,
        )
        return deck

    def publish(self, slug: str) -> str:
        """The deck as saved, onto the default branch of the workspace's repository
        (what a workspace's GitHub link publishes)."""
        deck = self.get(slug, action="PublishProject")
        return self.decks().publish(deck, author=self.author)


__all__ = [
    "NOT_LAYOUTS",
    "RENDER_STAMP",
    "DeckRejected",
    "Saved",
    "SlidesWorkspace",
    "slugify",
]
