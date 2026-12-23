"""Where a workspace's decks live, on the git-backed project layer.

A deck lives in the workspace's Code repository, shaped like an ABI module:

* branch ``slides/<deck>``, published onto the default branch;
* its files under ``slides/<deck>/``: ``deck.json`` (the source, an opaque JSON
  document at this layer: its schema is the deck contract's), ``project.json``
  (title, archived, ...); a deck made before ``deck.json`` holds ``deck.html``;
* theme overrides, if any, under ``assets/slides/theme/``; never under
  ``ontologies/``, which a module loads as ontologies;
* no binaries: images and exports are in the workspace drive under
  ``operations/slides/<deck>/`` (``drive_assets``).

Decks made before (#2209) are branches of the platform repository
(``settings.coding_repo_id``): ``slides/<workspace>/<deck>``, or ``slides/<deck>``
when its ``project.json`` names the workspace. They are listed and read as legacy,
read-only: nothing writes to the platform repository any more.

Only the project layer's port is used here: routes never call source control.
"""

from __future__ import annotations

import json
import re
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.git_projects.port import (
    ProjectAuthor,
    ProjectChange,
    ProjectCommit,
    ProjectEntry,
    ProjectError,
    ProjectExistsError,
    ProjectFilesPort,
    ProjectKey,
    ProjectNotFoundError,
)

BRANCH_PREFIX = "slides/"
SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
DECK_JSON = "deck.json"
DECK_HTML = "deck.html"
PROJECT_JSON = "project.json"
ASSETS = "assets"
# Theme overrides of the workspace's decks, beside the decks in the module.
THEME_DIR = "assets/slides/theme"

_SEGMENT_RE = re.compile(r"[^a-zA-Z0-9._-]+")


class DeckError(ProjectError):
    """Base error of Slides decks."""


class DeckNotFoundError(DeckError, ProjectNotFoundError):
    pass


class DeckExistsError(DeckError, ProjectExistsError):
    pass


class DeckReadOnlyError(DeckError):
    """A legacy deck (platform repository) is read-only."""


class DeckDocumentError(DeckError):
    """``deck.json`` is not a JSON object."""


class DeckConflictError(DeckError):
    """The deck moved on since the version the write starts from (``base``): the
    write is refused, never merged. ``current`` is the deck's head now."""

    def __init__(self, slug: str, base: str, current: str | None) -> None:
        super().__init__(
            f"{slug} changed since version {base[:12]}: read it again "
            f"(now {str(current or '')[:12]}) and redo the change on it."
        )
        self.base = base
        self.current = current


# One writer at a time per deck branch in this process: the head is compared and the
# commit made under it, so two writes from the same base cannot both land.
_WRITE_LOCKS: dict[tuple[str, str], threading.Lock] = {}
_WRITE_LOCKS_GUARD = threading.Lock()


def _write_lock(repo_id: str | None, branch: str) -> threading.Lock:
    with _WRITE_LOCKS_GUARD:
        return _WRITE_LOCKS.setdefault((repo_id or "", branch), threading.Lock())


def document_bytes(document: dict[str, Any]) -> bytes:
    """``deck.json`` as committed."""
    return (json.dumps(document, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def _document(data: bytes) -> dict[str, Any]:
    try:
        document = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise DeckDocumentError("deck.json is not valid JSON") from exc
    if not isinstance(document, dict):
        raise DeckDocumentError("deck.json is not a JSON object")
    return document


def workspace_segment(workspace_id: str) -> str:
    seg = _SEGMENT_RE.sub("-", (workspace_id or "").strip()).strip("-._")
    if not seg:
        raise DeckError("Invalid workspace_id")
    return seg


@dataclass(frozen=True)
class DeckKey:
    """A deck of the workspace's Code repository."""

    slug: str

    @property
    def branch(self) -> str:
        return f"{BRANCH_PREFIX}{self.slug}"

    @property
    def root(self) -> str:
        return f"{BRANCH_PREFIX}{self.slug}"

    @property
    def meta_path(self) -> str:
        return f"{self.root}/{PROJECT_JSON}"


@dataclass(frozen=True)
class LegacyDeckKey:
    """A deck of the platform repository: ``slides/<workspace>/<deck>``, or
    ``slides/<deck>`` (unscoped) when ``segment`` is None."""

    slug: str
    segment: str | None = None

    @property
    def branch(self) -> str:
        return self.root

    @property
    def root(self) -> str:
        if self.segment is None:
            return f"{BRANCH_PREFIX}{self.slug}"
        return f"{BRANCH_PREFIX}{self.segment}/{self.slug}"

    @property
    def meta_path(self) -> str:
        return f"{self.root}/{PROJECT_JSON}"


@dataclass(frozen=True)
class DeckSource:
    """Where decks are looked for: a repository, how it names a deck, and which
    ``project.json`` owners it accepts (``any``, ``unclaimed`` or ``ours``)."""

    repository: ProjectFilesPort[Any]
    key: Callable[[str], ProjectKey]
    legacy: bool
    owners: str = "any"
    repo_id: str | None = None


@dataclass
class Deck:
    slug: str
    key: ProjectKey
    source: DeckSource
    meta: dict[str, Any] = field(default_factory=dict)
    head: str | None = None

    @property
    def legacy(self) -> bool:
        return self.source.legacy

    @property
    def read_only(self) -> bool:
        return self.source.legacy

    @property
    def repo_id(self) -> str | None:
        return self.source.repo_id

    @property
    def branch(self) -> str:
        return self.key.branch

    @property
    def root(self) -> str:
        return self.key.root

    def path(self, name: str) -> str:
        """The repository path of a file of the deck."""
        return f"{self.key.root}/{name}"


def _owner(meta: dict[str, Any]) -> str | None:
    raw = meta.get("workspace_id")
    value = str(raw).strip() if raw is not None else ""
    return value or None


class SlidesDecks:
    """A workspace's decks: its Code repository's (read and write) first, then the
    platform repository's legacy ones (read-only)."""

    def __init__(self, workspace_id: str, sources: Iterable[DeckSource]) -> None:
        self.workspace_id = workspace_id
        self.sources = list(sources)

    @property
    def workspace(self) -> DeckSource | None:
        return next((s for s in self.sources if not s.legacy), None)

    def _accepts(self, source: DeckSource, meta: dict[str, Any]) -> bool:
        owner = _owner(meta)
        if source.owners == "ours":
            return owner == self.workspace_id
        if source.owners == "unclaimed":
            return owner is None or owner == self.workspace_id
        return True

    def list(self) -> list[Deck]:
        found: dict[str, Deck] = {}
        for source in self.sources:
            for slug, head in source.repository.list_projects(self.workspace_id):
                if slug in found or not SLUG_RE.match(slug):
                    continue
                key = source.key(slug)
                meta = source.repository.read_meta(key) or {}
                if self._accepts(source, meta):
                    found[slug] = Deck(slug=slug, key=key, source=source, meta=meta, head=head)
        return list(found.values())

    def find(self, slug: str) -> Deck | None:
        if not SLUG_RE.match(slug or ""):
            return None
        for source in self.sources:
            key = source.key(slug)
            head = source.repository.head(key)
            if head is None:
                continue
            meta = source.repository.read_meta(key) or {}
            if self._accepts(source, meta):
                return Deck(slug=slug, key=key, source=source, meta=meta, head=head)
        return None

    def get(self, slug: str) -> Deck:
        deck = self.find(slug)
        if deck is None:
            raise DeckNotFoundError(f"slides project {slug}")
        return deck

    # -- writes: the workspace's repository only -------------------------------------

    def _writable(self, deck: Deck) -> ProjectFilesPort[Any]:
        if deck.read_only:
            raise DeckReadOnlyError(
                f"{deck.slug} is a legacy deck of the platform repository: it is read-only."
            )
        return deck.source.repository

    def create(
        self,
        slug: str,
        *,
        files: dict[str, bytes],
        meta: dict[str, Any],
        message: str,
        author: ProjectAuthor,
    ) -> Deck:
        source = self.workspace
        if source is None:
            raise DeckError("This workspace has no Code repository.")
        if not SLUG_RE.match(slug or ""):
            raise DeckError("Slug must be lowercase kebab-case (a-z, 0-9, hyphens).")
        if self.find(slug) is not None:
            raise DeckExistsError(f"Slides project '{slug}' already exists")
        key = source.key(slug)
        try:
            source.repository.create(key)
        except ProjectExistsError as exc:
            raise DeckExistsError(f"Slides project '{slug}' already exists") from exc
        head = source.repository.commit(
            key, writes=files, deletes=[], meta=meta, message=message, author=author
        )
        return Deck(slug=slug, key=key, source=source, meta=dict(meta), head=head)

    def commit(
        self,
        deck: Deck,
        *,
        writes: dict[str, bytes],
        message: str,
        author: ProjectAuthor,
        deletes: list[str] | None = None,
        meta: dict[str, Any] | None = None,
        base: str | None = None,
    ) -> str:
        """One commit on the deck's branch. With ``base``, only when the deck's head is
        still ``base`` (the version the caller read): else ``DeckConflictError``."""
        repository = self._writable(deck)
        with _write_lock(deck.repo_id, deck.branch):
            if base is not None:
                current = repository.head(deck.key)
                if current != base:
                    raise DeckConflictError(deck.slug, base, current)
            sha = repository.commit(
                deck.key,
                writes=writes,
                deletes=list(deletes or []),
                meta=meta,
                message=message,
                author=author,
            )
        deck.head = sha
        if meta is not None:
            deck.meta = dict(meta)
        return sha

    def publish(self, deck: Deck, *, author: ProjectAuthor) -> str:
        """The deck as saved, onto the default branch of the workspace's repository."""
        repository = self._writable(deck)
        return repository.publish(
            deck.key, message=f"feat(slides): publish {deck.slug}", author=author
        )

    # -- reads -------------------------------------------------------------------------

    def read(self, deck: Deck, name: str) -> bytes | None:
        return deck.source.repository.read_file(deck.key, name)

    def read_text(self, deck: Deck, name: str) -> str | None:
        data = self.read(deck, name)
        if data is None:
            return None
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise DeckDocumentError(f"{name} is not UTF-8 text") from exc

    def read_document(self, deck: Deck) -> dict[str, Any] | None:
        """``deck.json``, or None for a deck that has none (made before it)."""
        data = self.read(deck, DECK_JSON)
        return _document(data) if data is not None else None

    def read_document_at(self, deck: Deck, ref: str) -> dict[str, Any] | None:
        """``deck.json`` as it was at commit ``ref``; None when it had none."""
        data = deck.source.repository.read_version(deck.key, DECK_JSON, ref)
        return _document(data) if data is not None else None

    def write_document(
        self,
        deck: Deck,
        document: dict[str, Any],
        *,
        message: str,
        author: ProjectAuthor,
        meta: dict[str, Any] | None = None,
        base: str | None = None,
        deletes: list[str] | None = None,
    ) -> str:
        """Commit ``deck.json`` (any JSON object: the deck contract checks it), on
        ``base`` when given (see ``commit``)."""
        if not isinstance(document, dict):
            raise DeckDocumentError("deck.json is not a JSON object")
        return self.commit(
            deck,
            writes={DECK_JSON: document_bytes(document)},
            message=message,
            author=author,
            meta=meta,
            base=base,
            deletes=deletes,
        )

    def list_dir(self, deck: Deck, path: str = "") -> list[ProjectEntry]:
        return deck.source.repository.list_dir(deck.key, path)

    def history(self, deck: Deck, limit: int = 20) -> list[ProjectCommit]:
        return deck.source.repository.history(deck.key, limit)

    def diff(self, deck: Deck, base: str, head: str) -> list[ProjectChange]:
        return deck.source.repository.diff(deck.key, base, head)
