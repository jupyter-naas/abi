"""Slides FastAPI primary adapter.

Business-facing slide decks in the workspace's Code repository: one branch per
deck (``slides/<deck>``), its files under ``slides/<deck>/`` (``decks.py``). A deck is
``deck.json`` (layouts and slot values); every write goes through the one write path
(``workspace.SlidesWorkspace``): schema, structure and render checks, then one commit
on the version the writer read (``base``), else 409. ``deck.html`` is derived from it
on every read, never stored. Decks without ``deck.json`` (made before layouts) and
decks of the platform repository (before #2209) are read-only, with their HTML.

Images are in the workspace drive under ``operations/slides/<deck>/assets/``
(``drive_assets.py``). The routes go through the git-backed project layer
(``services/git_projects``) and never call source control themselves; no Coder
workspace is provisioned for a deck.
"""

from __future__ import annotations

import asyncio
import logging
import mimetypes
import re
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
    User,
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.core.bounded_work import BoundedWork
from naas_abi.apps.nexus.apps.api.app.core.database import get_db
from naas_abi.apps.nexus.apps.api.app.services.git_projects.port import (
    ProjectAuthor,
    ProjectCommit,
)
from naas_abi.apps.nexus.apps.api.app.services.git_projects.workspace_repo import (
    WorkspaceRepoUnavailableError,
)
from naas_abi.apps.nexus.apps.api.app.services.iam import authz
from naas_abi.apps.nexus.apps.api.app.services.iam.guards import declares
from naas_abi.apps.nexus.apps.api.app.services.iam.office_guards import (
    project_guard,
    readable_projects,
)
from naas_abi.apps.nexus.apps.api.app.services.slides import drive_assets
from naas_abi.apps.nexus.apps.api.app.services.slides.deck_check import RENDER_UNAVAILABLE
from naas_abi.apps.nexus.apps.api.app.services.slides.decks import (
    ASSETS,
    DECK_HTML,
    DECK_JSON,
    Deck,
    DeckConflictError,
    DeckDocumentError,
    DeckError,
    DeckExistsError,
    DeckNotFoundError,
    DeckReadOnlyError,
    SlidesDecks,
)
from naas_abi.apps.nexus.apps.api.app.services.slides.exports import (
    LONG_DECK_SLIDES,
    DeckExportService,
    ExportError,
    SealedOfficeRenderer,
    StoredExport,
    WorkspaceDeckExports,
)
from naas_abi.apps.nexus.apps.api.app.services.slides.factory import (
    FORGEJO_NOT_CONFIGURED,
    author_of,
    files_service,
    open_decks,
    open_workspace,
)
from naas_abi.apps.nexus.apps.api.app.services.slides.templates import (
    SlidesTemplate,
    UnknownTemplateError,
    default_template_id,
    find_template,
    on_theme,
    picker_templates,
)
from naas_abi.apps.nexus.apps.api.app.services.slides.theme import resolve_workspace_theme
from naas_abi.apps.nexus.apps.api.app.services.slides.workspace import (
    NOT_LAYOUTS,
    DeckRejected,
    SlidesWorkspace,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.recorder import (
    record_activity,
    recorded,
    settings_summary,
)
from naas_abi.apps.nexus.slides import operations
from naas_abi.apps.nexus.slides.browser import BrowserUnavailable
from naas_abi.apps.nexus.slides.export.service import DeckExporter
from naas_abi.apps.nexus.slides.operations import DeckOperationError
from naas_abi.apps.nexus.slides.theme import theme_fingerprint
from naas_abi_core.services.source_control.names import commit_ok
from naas_abi_core.services.source_control.SourceControlPorts import (
    RepoNotFoundError,
    SourceControlError,
    ValidationError,
)
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

router = APIRouter(dependencies=[Depends(get_current_user_required)])

# The kind of project this router serves: the feature and the id prefix IAM decides on.
_KIND = "slides"

_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
# Room for a namespace and a separator on top of a kebab stem.
_TEMPLATE_ID_MAX_LEN = 96

_REPO_ID_RE = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$")
_FORGEJO_UNREACHABLE = "Forgejo is not reachable. Slides needs git storage."
_READ_ONLY = (
    "This deck was made before decks moved to the workspace's Code repository: it is read-only."
)
_NO_HTML = (
    "This deck is deck.json, on layouts: its HTML is derived, never written. Save its "
    "slot values with PUT /api/slides/projects/{slug}/document."
)


def _is_repo_id_message(text: str) -> bool:
    """True when the exception is just owner/name (InMemory RepoNotFoundError)."""
    return bool(_REPO_ID_RE.fullmatch((text or "").strip()))


def _repo_missing_detail(repo_id: str) -> str:
    return f"Git repo '{repo_id}' is missing. Forgejo is not configured, or it was removed."


def _is_forgejo_unreachable(exc: BaseException | str) -> bool:
    text = str(exc or "").lower()
    return any(
        marker in text
        for marker in (
            "connection refused",
            "failed to establish",
            "name or service not known",
            "nodename nor servname",
            "timed out",
            "timeout",
            "connection reset",
            "max retries",
            "temporarily unavailable",
            "network is unreachable",
            "connectionerror",
            "connecterror",
        )
    )


def _is_git_write_race(exc: BaseException | str) -> bool:
    text = str(exc or "").lower()
    return any(
        marker in text
        for marker in (
            "pushrejected",
            "cannot lock ref",
            "but expected",
            "sha does not match",
        )
    )


def _friendly_git_detail(exc: BaseException) -> str:
    """Human detail for Forgejo failures; never dump raw forge JSON."""
    if _is_git_write_race(exc):
        return "Git write raced on the deck branch; retrying is safe"
    if _is_forgejo_unreachable(exc):
        return _FORGEJO_UNREACHABLE
    text = str(exc or "").strip()
    repo_hint = text.split(":", 1)[0].strip() if text else ""
    if _is_repo_id_message(text) or (
        isinstance(exc, RepoNotFoundError) and _is_repo_id_message(repo_hint)
    ):
        return _repo_missing_detail(repo_hint or text)
    if len(text) > 180 or text.startswith("{") or "forgejo api request failed" in text.lower():
        return "Git setup temporarily unavailable"
    return text or "Git setup temporarily unavailable"


def _source_control_http_error(exc: BaseException) -> HTTPException:
    """Map forge failures: missing/down git is 503; transient writes stay 502."""
    text = str(exc or "").strip()
    repo_hint = text.split(":", 1)[0].strip() if text else ""
    if isinstance(exc, RepoNotFoundError) and _is_repo_id_message(repo_hint):
        return HTTPException(status_code=503, detail=_repo_missing_detail(repo_hint))
    if _is_repo_id_message(text):
        return HTTPException(status_code=503, detail=_repo_missing_detail(text))
    if _is_forgejo_unreachable(exc):
        return HTTPException(status_code=503, detail=_FORGEJO_UNREACHABLE)
    return HTTPException(status_code=502, detail=_friendly_git_detail(exc))


def _deck_http_error(exc: BaseException) -> HTTPException:
    """The HTTP answer to a failure of the deck layer or of git under it."""
    if isinstance(exc, HTTPException):
        return exc
    if isinstance(exc, DeckRejected):
        return HTTPException(status_code=422, detail=exc.detail())
    if isinstance(exc, DeckConflictError):
        return HTTPException(
            status_code=409, detail={"message": str(exc), "base": exc.current, "conflict": True}
        )
    if isinstance(exc, BrowserUnavailable):
        return HTTPException(status_code=503, detail=RENDER_UNAVAILABLE.format(reason=exc))
    if isinstance(exc, DeckOperationError):
        return HTTPException(status_code=409 if "last one" in str(exc) else 422, detail=str(exc))
    if isinstance(exc, DeckReadOnlyError) and str(exc) == NOT_LAYOUTS:
        return HTTPException(status_code=409, detail=NOT_LAYOUTS)
    if isinstance(exc, DeckNotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, (DeckExistsError, DeckReadOnlyError)):
        return HTTPException(
            status_code=409, detail=_READ_ONLY if isinstance(exc, DeckReadOnlyError) else str(exc)
        )
    if isinstance(exc, WorkspaceRepoUnavailableError):
        return HTTPException(status_code=503, detail=str(exc) or FORGEJO_NOT_CONFIGURED)
    if isinstance(exc, (DeckDocumentError, ValidationError)):
        return HTTPException(status_code=422, detail=str(exc))
    if isinstance(exc, DeckError):
        return HTTPException(status_code=422, detail=str(exc))
    if isinstance(exc, RepoNotFoundError) and not _is_repo_id_message(
        str(exc).split(":", 1)[0].strip()
    ):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, SourceControlError):
        return _source_control_http_error(exc)
    if isinstance(exc, (OSError, TimeoutError)):
        return HTTPException(status_code=503, detail=_FORGEJO_UNREACHABLE)
    raise exc


_DECK_FAILURES = (
    DeckError,
    DeckOperationError,
    BrowserUnavailable,
    WorkspaceRepoUnavailableError,
    SourceControlError,
    OSError,
    TimeoutError,
)


async def _decks(
    request: Request, db: AsyncSession | None, workspace_id: str, *, create: bool = False
) -> SlidesDecks:
    try:
        return await open_decks(request, db, workspace_id, create=create)
    except _DECK_FAILURES as exc:
        raise _deck_http_error(exc) from exc


async def _in_thread(call: Any, *args: Any, **kwargs: Any) -> Any:
    """Run a deck call off the event loop; its failures as HTTP answers."""
    try:
        return await run_in_threadpool(call, *args, **kwargs)
    except _DECK_FAILURES as exc:
        raise _deck_http_error(exc) from exc


_CONVENTIONAL_COMMIT_RE = re.compile(
    r"^(feat|fix|chore|style|refactor|docs|perf)(\([a-z0-9_.-]+\))?!?: .+"
)


def _conventional_message(message: str, *, default_type: str = "chore") -> str:
    """Coerce a commit message into Conventional Commits for a real deck history."""
    text = (message or "").strip() or "update slides deck"
    if _CONVENTIONAL_COMMIT_RE.match(text):
        return text
    return f"{default_type}(slides): {text}"


_CONVENTIONAL_TYPE_RE = re.compile(
    r"^(feat|fix|chore|style|refactor|docs|perf)(\([a-z0-9_.-]+\))?(?P<breaking>!)?: "
)

# Not paginated: the project layer has no total-commit-count API, so this
# reflects at most the most recent 250 commits. A deck with more history
# than that undercounts its earliest bumps.
_VERSION_COMMIT_SCAN_LIMIT = 250


def _versions_from_commits(commits: list[ProjectCommit]) -> dict[str, str]:
    """Cumulative 0.x semver as of each commit (newest-first input), by sha.

    A deck never has a "stable public API" milestone the way a library does,
    so it stays on major 0 forever: a breaking (``!``) or ``feat`` commit
    bumps minor, ``fix``/``perf`` bumps patch, everything else (chore, style,
    refactor, docs...) does not bump. Commits predating this convention (no
    recognizable type) carry the running total forward unchanged rather than
    being guessed at, so every commit — including scaffolding commits from
    repo creation — tracks the version as of that point in history.
    """
    minor = patch = 0
    versions: dict[str, str] = {}
    for commit in reversed(commits):  # oldest first
        match = _CONVENTIONAL_TYPE_RE.match(commit.message or "")
        if match:
            commit_type = match.group(1)
            if match.group("breaking") or commit_type == "feat":
                minor += 1
                patch = 0
            elif commit_type in ("fix", "perf"):
                patch += 1
        versions[commit.sha] = f"0.{minor}.{patch}"
    return versions


def _semver_from_commits(commits: list[ProjectCommit]) -> str:
    """The deck's current version: the newest commit's cumulative semver."""
    if not commits:
        return "0.0.0"
    return _versions_from_commits(commits)[commits[0].sha]


def _author(user: User) -> ProjectAuthor:
    return author_of(user)


_ASSET_FILENAME_RE = drive_assets.ASSET_NAME_RE
_SKIP_ASSET_NAMES = {".gitkeep", "README.md"}


def _count_embedded_images(html: str) -> int:
    return len(re.findall(r"data:image/[^;]+;base64,", html or ""))


def _assets_note(*, copied: int, embedded: int) -> str | None:
    if copied:
        return f"{copied} template images copied from the catalog into the deck's drive folder"
    if embedded:
        return "No image files; template images remain as data-URLs in deck.html"
    return None


def _get_files_service(request: Request) -> Any:
    """The Files service, built only when a deck's images are read or written."""
    return files_service(request.app)


def _deck_meta(deck: Deck, workspace_id: str, **changes: Any) -> dict[str, Any]:
    """``project.json`` of a deck with ``changes``, always naming the workspace."""
    meta = dict(deck.meta)
    meta.update(changes)
    meta["slug"] = meta.get("slug") or deck.slug
    meta["workspace_id"] = workspace_id
    meta["updated_at"] = datetime.now(UTC).isoformat()
    return meta


def _read_deck_html(decks: SlidesDecks, deck: Deck) -> str:
    """A legacy deck's stored HTML (a deck on layouts has none: it is rendered)."""
    html = decks.read_text(deck, DECK_HTML)
    if html is None:
        raise DeckNotFoundError(f"slides project {deck.slug} has no deck.html")
    return html


def _slugify(title: str) -> str:
    raw = re.sub(r"[^a-z0-9]+", "-", title.strip().lower()).strip("-")
    return raw[:48] or "deck"


def _template(template_id: str) -> SlidesTemplate:
    try:
        return find_template(template_id)
    except UnknownTemplateError:
        raise HTTPException(
            status_code=422, detail=f"Unknown template_id '{template_id}'."
        ) from None


class ProjectCreateRequest(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=100)
    # The deck's name (metadata): the cover holds it too, so it must fit the cover's
    # title slot, or the deck is refused with the report (422).
    title: str = Field(..., min_length=1, max_length=120)
    slug: str | None = Field(default=None, max_length=64)
    # Empty: the configured default (slides_default_template_id, else abi/default).
    template_id: str | None = Field(default=None, max_length=_TEMPLATE_ID_MAX_LEN)
    # The slides after the cover, each {"layout", "slots"}: the editor's starter
    # sequence (agenda, section, content, closing), checked with the cover (#2207).
    slides: list[dict[str, Any]] = Field(default_factory=list, max_length=20)


class ProjectResponse(BaseModel):
    slug: str
    title: str
    branch: str
    deck_path: str
    template_id: str = ""
    updated_at: str | None = None
    commit_sha: str | None = None
    archived: bool = False
    # The repository the deck lives in: the workspace's Code repository, or the
    # platform's for a legacy deck, which is read-only.
    repo_id: str | None = None
    legacy: bool = False
    read_only: bool = False


class ProjectUpdateRequest(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=100)
    title: str | None = Field(default=None, min_length=1, max_length=120)
    archived: bool | None = None


class DeckResponse(BaseModel):
    slug: str
    path: str
    html: str
    commit_sha: str | None = None
    # Where the deck was read from: its git repository ("forgejo", also for
    # local git). The Coder sidecar is gone (#2209).
    source: str | None = None
    # A deck on layouts (deck.json): html is its render. Else its stored HTML,
    # read-only.
    read_only: bool = False


class DeckDocumentResponse(BaseModel):
    slug: str
    path: str
    # deck.json: {"version", "theme", "slides": [{"id", "layout", "slots", "notes"?}]}.
    document: dict[str, Any]
    # The version read: pass it back as ``base`` to save on it.
    commit_sha: str | None = None
    read_only: bool = False


class DeckDocumentRequest(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=100)
    document: dict[str, Any]
    # The version the change starts from (``commit_sha`` of the read): a save on an
    # older version is refused with 409, never merged.
    base: str = Field(..., min_length=7, max_length=64)
    message: str = Field(default="chore(slides): edit the deck", max_length=200)


class PublishRequest(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=100)


class PublishResponse(BaseModel):
    slug: str
    # The default branch's head after publishing.
    commit_sha: str


class DeckUpdateRequest(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=100)
    html: str = Field(..., min_length=1)
    message: str = Field(default="chore(deck): update slides deck", max_length=200)
    template_id: str | None = Field(default=None, max_length=_TEMPLATE_ID_MAX_LEN)


class ApplyTemplateRequest(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=100)
    template_id: str = Field(..., min_length=1, max_length=_TEMPLATE_ID_MAX_LEN)


class CommitResponse(BaseModel):
    sha: str
    message: str
    author: str
    date: str | None = None
    # Cumulative 0.x semver as of this commit (see _versions_from_commits).
    version: str


class DeckDiffFileResponse(BaseModel):
    path: str
    status: str
    additions: int
    deletions: int
    old_path: str | None = None


class SlideChangeResponse(BaseModel):
    id: str
    # added | removed | changed | moved
    change: str
    index: int | None = None


class DeckDiffResponse(BaseModel):
    base: str
    head: str
    files: list[DeckDiffFileResponse]
    # Per slide, from deck.json at base and head (empty for a deck without one).
    slides: list[SlideChangeResponse] = Field(default_factory=list)


class DeckVersionResponse(BaseModel):
    version: str
    commit_count: int


class TreeEntryResponse(BaseModel):
    name: str
    path: str
    type: str  # file | dir
    size: int = 0


class ProjectTreeResponse(BaseModel):
    slug: str
    root: str
    entries: list[TreeEntryResponse]
    assets: list[TreeEntryResponse] = Field(default_factory=list)
    embedded_images: int = 0
    assets_note: str | None = None


def _project(deck: Deck) -> ProjectResponse:
    meta = deck.meta
    return ProjectResponse(
        slug=deck.slug,
        title=str(meta.get("title") or deck.slug.replace("-", " ").title()),
        branch=deck.branch,
        # A deck on layouts carries its theme in project.json (#2204).
        deck_path=deck.path(DECK_JSON if deck.meta.get("theme") else DECK_HTML),
        template_id=str(meta.get("template_id") or ""),
        updated_at=meta.get("updated_at"),
        commit_sha=deck.head,
        archived=bool(meta.get("archived")),
        repo_id=deck.repo_id,
        legacy=deck.legacy,
        read_only=deck.read_only or not meta.get("theme"),
    )


async def _workspace(
    request: Request, db: AsyncSession | None, user: User, workspace_id: str
) -> SlidesWorkspace:
    try:
        return await open_workspace(request, db, user, workspace_id)
    except _DECK_FAILURES as exc:
        raise _deck_http_error(exc) from exc


@router.get(
    "/projects",
    response_model=list[ProjectResponse],
    dependencies=[project_guard("ListProjects", _KIND, id=(), literal="-")],
)
async def list_projects(
    workspace_id: str,
    request: Request,
    current_user: User = Depends(get_current_user_required),
    db: AsyncSession = Depends(get_db),
) -> list[ProjectResponse]:
    decks = await _decks(request, db, workspace_id)
    listed = await _in_thread(decks.list)
    projects = [_project(deck) for deck in listed]
    projects.sort(key=lambda p: (p.updated_at or "", p.slug), reverse=True)
    return await readable_projects(
        projects, kind=_KIND, workspace_id=workspace_id, user=current_user
    )


@router.post(
    "/projects",
    response_model=ProjectResponse,
    dependencies=[declares("CreateProject")],
)
async def create_project(
    body: ProjectCreateRequest,
    request: Request,
    current_user: User = Depends(get_current_user_required),
    db: AsyncSession = Depends(get_db),
) -> ProjectResponse:
    """A new deck in the workspace's Code repository, made on the first deck: its
    cover holds the title, checked like any save (422 with the report when the title
    does not fit the cover), then one commit."""
    await authz.require(
        "CreateProject",
        user=current_user,
        workspace=body.workspace_id,
        id=(_KIND, "-"),
        feature=_KIND,
    )
    slug = body.slug or _slugify(body.title)
    if not _SLUG_RE.match(slug):
        raise HTTPException(
            status_code=422,
            detail="Slug must be lowercase kebab-case (a-z, 0-9, hyphens).",
        )
    template_id = body.template_id or default_template_id()
    _template(template_id)
    workspace = await _workspace(request, db, current_user, body.workspace_id)
    saved = await _in_thread(
        workspace.create, body.title, slug=slug, template_id=template_id, slides=body.slides
    )
    await record_activity(body.workspace_id, "created", _KIND, slug, body.title, label=body.title)
    return _project(saved.deck)


async def _workspace_deck(
    request: Request, db: AsyncSession | None, user: User, workspace_id: str, slug: str
) -> tuple[SlidesWorkspace, Deck]:
    if not _SLUG_RE.match(slug):
        raise HTTPException(status_code=422, detail="Invalid slug")
    workspace = await _workspace(request, db, user, workspace_id)
    return workspace, await _in_thread(workspace.decks().get, slug)


async def _deck(
    request: Request, db: AsyncSession | None, workspace_id: str, slug: str
) -> tuple[SlidesDecks, Deck]:
    if not _SLUG_RE.match(slug):
        raise HTTPException(status_code=422, detail="Invalid slug")
    decks = await _decks(request, db, workspace_id)
    return decks, await _in_thread(decks.get, slug)


@router.get(
    "/projects/{slug}",
    response_model=ProjectResponse,
    dependencies=[project_guard("GetProject", _KIND)],
)
async def get_project(
    slug: str,
    workspace_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> ProjectResponse:
    _, deck = await _deck(request, db, workspace_id, slug)
    return _project(deck)


@router.patch(
    "/projects/{slug}",
    response_model=ProjectResponse,
    dependencies=[declares("UpdateProject")],
)
async def update_project(
    slug: str,
    body: ProjectUpdateRequest,
    request: Request,
    current_user: User = Depends(get_current_user_required),
    db: AsyncSession = Depends(get_db),
) -> ProjectResponse:
    """Rename (title) and/or archive a deck. Slug and git folder stay put.
    ``project.json`` is written on the head read, as ``deck.json`` is: 409 when the
    deck moved on meanwhile (another write of its metadata is never overwritten)."""
    await authz.require(
        "UpdateProject",
        user=current_user,
        workspace=body.workspace_id,
        id=(_KIND, slug),
        feature=_KIND,
    )
    if not _SLUG_RE.match(slug):
        raise HTTPException(status_code=422, detail="Invalid slug")
    if body.title is None and body.archived is None:
        raise HTTPException(status_code=422, detail="Provide title and/or archived")
    decks, deck = await _deck(request, db, body.workspace_id, slug)
    changes: dict[str, Any] = {}
    if body.title is not None:
        changes["title"] = body.title.strip()
    if body.archived is not None:
        changes["archived"] = bool(body.archived)
    meta = _deck_meta(deck, body.workspace_id, **changes)
    await _in_thread(
        decks.commit,
        deck,
        writes={},
        meta=meta,
        message=f"chore(slides): update {slug} project settings",
        author=_author(current_user),
        base=deck.head,
    )
    return await recorded(
        _project(deck),
        body.workspace_id,
        "updated",
        _KIND,
        slug,
        settings_summary(title=body.title, archived=body.archived),
        label=body.title or "",
    )


@router.get(
    "/projects/{slug}/deck",
    response_model=DeckResponse,
    dependencies=[project_guard("GetProject", _KIND)],
)
async def get_deck(
    slug: str,
    workspace_id: str,
    request: Request,
    editing: bool = False,
    current_user: User = Depends(get_current_user_required),
    db: AsyncSession = Depends(get_db),
) -> DeckResponse:
    """The deck's HTML: the render of ``deck.json`` on the workspace's theme, its
    pictures from the drive; a deck without one, its stored HTML (read-only).
    ``editing``: the editor's preview, with its empty slots drawn as empty boxes."""
    workspace, deck = await _workspace_deck(request, db, current_user, workspace_id, slug)

    def _html() -> tuple[str, bool]:
        decks = workspace.decks()
        document = None if deck.legacy else decks.read_document(deck)
        if document is None:
            return _read_deck_html(decks, deck), True
        return workspace.render_html(deck, document, editing=editing), False

    html, read_only = await _in_thread(_html)
    return DeckResponse(
        slug=slug,
        path=deck.path(DECK_HTML),
        html=html,
        commit_sha=deck.head,
        source="forgejo",
        read_only=read_only,
    )


@router.get(
    "/projects/{slug}/document",
    response_model=DeckDocumentResponse,
    dependencies=[project_guard("GetProject", _KIND)],
)
async def get_document(
    slug: str,
    workspace_id: str,
    request: Request,
    ref: str | None = None,
    db: AsyncSession = Depends(get_db),
) -> DeckDocumentResponse:
    """``deck.json`` as saved (``commit_sha`` is the ``base`` of the next save), or as
    it was at commit ``ref``. A deck without one answers 409: it is read-only."""
    if ref is not None and not commit_ok(ref):
        raise HTTPException(status_code=422, detail="ref is a commit id")
    decks, deck = await _deck(request, db, workspace_id, slug)

    def _read() -> dict[str, Any] | None:
        if deck.legacy:
            return None
        return decks.read_document_at(deck, ref) if ref else decks.read_document(deck)

    document = await _in_thread(_read)
    if document is None:
        raise HTTPException(status_code=409, detail=NOT_LAYOUTS)
    return DeckDocumentResponse(
        slug=slug,
        path=deck.path(DECK_JSON),
        document=document,
        commit_sha=ref or deck.head,
        read_only=deck.read_only,
    )


@router.put(
    "/projects/{slug}/document",
    response_model=DeckDocumentResponse,
    dependencies=[declares("SaveProject")],
)
async def put_document(
    slug: str,
    body: DeckDocumentRequest,
    request: Request,
    current_user: User = Depends(get_current_user_required),
    db: AsyncSession = Depends(get_db),
) -> DeckDocumentResponse:
    """Save ``deck.json`` (the editor, the CLI): the one write path, on ``base``.
    422 with the report when a check fails, 409 with the current ``base`` when the
    deck moved on since ``base``, 503 without Chromium. The agenda is kept in step
    with the sections, so the saved document is returned."""
    await authz.require(
        "SaveProject",
        user=current_user,
        workspace=body.workspace_id,
        id=(_KIND, slug),
        feature=_KIND,
    )
    if not commit_ok(body.base):
        raise HTTPException(status_code=422, detail="base is a commit id")
    workspace, deck = await _workspace_deck(request, db, current_user, body.workspace_id, slug)
    saved = await _in_thread(
        workspace.save,
        deck,
        body.document,
        message=_conventional_message(body.message),
        base=body.base,
    )
    return await recorded(
        DeckDocumentResponse(
            slug=slug,
            path=deck.path(DECK_JSON),
            document=saved.document,
            commit_sha=saved.commit_sha,
        ),
        body.workspace_id,
        "updated",
        _KIND,
        slug,
        "Edited",
    )


@router.post(
    "/projects/{slug}/publish",
    response_model=PublishResponse,
    dependencies=[declares("PublishProject")],
)
async def publish_project(
    slug: str,
    body: PublishRequest,
    request: Request,
    current_user: User = Depends(get_current_user_required),
    db: AsyncSession = Depends(get_db),
) -> PublishResponse:
    """The deck as saved, onto the default branch of the workspace's repository: what
    the workspace's GitHub link publishes (#2210)."""
    await authz.require(
        "PublishProject",
        user=current_user,
        workspace=body.workspace_id,
        id=(_KIND, slug),
        feature=_KIND,
    )
    workspace = await _workspace(request, db, current_user, body.workspace_id)
    sha = await _in_thread(workspace.publish, slug)
    return await recorded(
        PublishResponse(slug=slug, commit_sha=sha),
        body.workspace_id,
        "updated",
        _KIND,
        slug,
        "Published",
    )


class DeckPreviewRequest(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=100)
    document: dict[str, Any]


class DeckPreviewResponse(BaseModel):
    slug: str
    html: str


@router.post(
    "/projects/{slug}/preview",
    response_model=DeckPreviewResponse,
    dependencies=[declares("EditProject")],
)
async def preview_document(
    slug: str,
    body: DeckPreviewRequest,
    request: Request,
    current_user: User = Depends(get_current_user_required),
    db: AsyncSession = Depends(get_db),
) -> DeckPreviewResponse:
    """The editor's draft, rendered as it is (its checks are the save's): what an
    added item, a new arrangement or a new picture looks like before it is saved.
    Nothing is checked or committed (#2207)."""
    await authz.require(
        "EditProject",
        user=current_user,
        workspace=body.workspace_id,
        id=(_KIND, slug),
        feature=_KIND,
    )
    workspace, deck = await _workspace_deck(request, db, current_user, body.workspace_id, slug)
    if deck.read_only:
        raise HTTPException(status_code=409, detail=_READ_ONLY)
    html = await _in_thread(workspace.render_html, deck, body.document, editing=True)
    return DeckPreviewResponse(slug=slug, html=html)


class LayoutGalleryResponse(BaseModel):
    # The deck's layouts with their slots, fields, presets and the theme's capacities.
    layouts: list[dict[str, Any]]
    # One sample slide per layout on the deck's theme; each slide's id is its layout's.
    html: str


@router.get(
    "/projects/{slug}/layouts",
    response_model=LayoutGalleryResponse,
    dependencies=[project_guard("GetProject", _KIND)],
)
async def get_layouts(
    slug: str,
    workspace_id: str,
    request: Request,
    current_user: User = Depends(get_current_user_required),
    db: AsyncSession = Depends(get_db),
) -> LayoutGalleryResponse:
    """The layouts the deck may use (its template's), and their samples: the editor's
    Insert gallery and the slot capacities it counts against (#2207)."""
    workspace, deck = await _workspace_deck(request, db, current_user, workspace_id, slug)
    gallery = await _in_thread(workspace.layout_gallery, deck)
    return LayoutGalleryResponse(**gallery)


class AssetUploadResponse(BaseModel):
    name: str
    # The picture's path in the workspace drive: an image slot's ``src``.
    path: str
    size: int = 0


@router.post(
    "/projects/{slug}/assets",
    response_model=AssetUploadResponse,
    dependencies=[declares("EditProject")],
)
async def upload_project_asset(
    slug: str,
    request: Request,
    workspace_id: str = Form(..., min_length=1, max_length=100),
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user_required),
    db: AsyncSession = Depends(get_db),
) -> AssetUploadResponse:
    """A picture for the deck, into ``operations/slides/<deck>/assets/`` in the
    workspace drive (the Files rules: ``PutFile``); an image slot names its path."""
    await authz.require(
        "EditProject",
        user=current_user,
        workspace=workspace_id,
        id=(_KIND, slug),
        feature=_KIND,
    )
    _, deck = await _deck(request, db, workspace_id, slug)
    if deck.read_only:
        raise HTTPException(status_code=409, detail=_READ_ONLY)
    name = _asset_name(file.filename or "")
    media = (mimetypes.guess_type(name)[0] or "").lower()
    if media not in drive_assets.PICTURE_TYPES:
        raise HTTPException(
            status_code=422, detail="A deck's picture is a PNG, JPEG, GIF, WebP, SVG or AVIF file."
        )
    content = await file.read(drive_assets.MAX_PICTURE_BYTES + 1)
    if len(content) > drive_assets.MAX_PICTURE_BYTES:
        raise HTTPException(status_code=413, detail="A deck's picture is 8 MB at most.")
    await drive_assets.save_deck_asset(
        current_user, workspace_id, slug, name, content, _get_files_service(request)
    )
    return await recorded(
        AssetUploadResponse(
            name=name,
            path=drive_assets.deck_drive_path(slug, ASSETS, name),
            size=len(content),
        ),
        workspace_id,
        "updated",
        _KIND,
        slug,
        "Added a picture",
    )


def _asset_name(filename: str) -> str:
    """A file name the drive folder takes: its base name, other characters as ``-``."""
    base = filename.replace("\\", "/").rsplit("/", 1)[-1].strip()
    stem, dot, ext = base.rpartition(".")
    if not dot:
        stem, ext = base, ""
    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", stem).strip("-._")[:100] or "picture"
    ext = re.sub(r"[^A-Za-z0-9]+", "", ext)[:10].lower()
    return f"{stem}.{ext}" if ext else stem


@router.get(
    "/projects/{slug}/assets/{filename}",
    dependencies=[project_guard("GetProject", _KIND)],
)
async def get_project_asset(
    slug: str,
    filename: str,
    workspace_id: str,
    request: Request,
    current_user: User = Depends(get_current_user_required),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """An image of the deck (preview, export): from the workspace drive, or from
    the legacy deck's ``assets/`` folder in git."""
    if not _ASSET_FILENAME_RE.match(filename) or ".." in filename:
        raise HTTPException(status_code=422, detail="Invalid asset filename")
    decks, deck = await _deck(request, db, workspace_id, slug)
    if deck.legacy:
        payload = await _in_thread(decks.read, deck, f"{ASSETS}/{filename}")
    else:
        payload = await drive_assets.read_deck_asset(
            current_user, workspace_id, slug, filename, _get_files_service(request)
        )
    if not payload:
        raise HTTPException(status_code=404, detail=f"slides asset {filename}")
    media = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    return Response(content=payload, media_type=media)


@router.put(
    "/projects/{slug}/deck",
    response_model=DeckResponse,
    dependencies=[declares("SaveProject")],
)
async def put_deck(
    slug: str,
    body: DeckUpdateRequest,
    request: Request,
    current_user: User = Depends(get_current_user_required),
    db: AsyncSession = Depends(get_db),
) -> DeckResponse:
    """Raw HTML is never saved: a deck on layouts is written as ``deck.json``
    (``PUT /document``), a deck made before is read-only. Always 409."""
    await authz.require(
        "SaveProject",
        user=current_user,
        workspace=body.workspace_id,
        id=(_KIND, slug),
        feature=_KIND,
    )
    decks, deck = await _deck(request, db, body.workspace_id, slug)
    if deck.read_only:
        raise _deck_http_error(DeckReadOnlyError(slug))
    has_document = await _in_thread(decks.read, deck, DECK_JSON)
    raise HTTPException(status_code=409, detail=_NO_HTML if has_document else NOT_LAYOUTS)


@router.post(
    "/projects/{slug}/apply-template",
    response_model=DeckResponse,
    dependencies=[declares("ApplyProjectTemplate")],
)
async def apply_template(
    slug: str,
    body: ApplyTemplateRequest,
    request: Request,
    current_user: User = Depends(get_current_user_required),
    db: AsyncSession = Depends(get_db),
) -> DeckResponse:
    """Put the deck on a template's theme: ``deck.json`` keeps its slides, through the
    write path (422 with the report when it does not fit the new theme). A deck made
    before ``deck.json`` has no theme to change: 409."""
    await authz.require(
        "ApplyProjectTemplate",
        user=current_user,
        workspace=body.workspace_id,
        id=(_KIND, slug),
        feature=_KIND,
    )
    found = _template(body.template_id)
    workspace, deck = await _workspace_deck(request, db, current_user, body.workspace_id, slug)
    # On the workspace's theme, as the workspace read it (``open_workspace``).
    template = on_theme(found, workspace.theme)
    if deck.read_only:
        raise _deck_http_error(DeckReadOnlyError(slug))

    def _apply() -> str:
        document = workspace.document(deck)
        themed = {**document, "theme": template.theme_id}
        saved = workspace.save(
            deck,
            themed,
            message=f"feat(slides): apply template {template.id}",
            template=template,
            template_id=template.id,
            theme=template.theme_id,
        )
        return workspace.render_html(deck, saved.document)

    html = await _in_thread(_apply)
    return await recorded(
        DeckResponse(
            slug=slug,
            path=deck.path(DECK_HTML),
            html=html,
            commit_sha=deck.head,
            source="forgejo",
        ),
        body.workspace_id,
        "updated",
        _KIND,
        slug,
        f"Applied the {template.name} template",
    )


@router.get(
    "/projects/{slug}/history",
    response_model=list[CommitResponse],
    dependencies=[project_guard("GetProject", _KIND)],
)
async def list_history(
    slug: str,
    workspace_id: str,
    request: Request,
    limit: int = 20,
    db: AsyncSession = Depends(get_db),
) -> list[CommitResponse]:
    decks, deck = await _deck(request, db, workspace_id, slug)
    # Scan the same depth as /version so every returned commit's version
    # reflects the true running total, not just what's within `limit`.
    scanned = await _in_thread(decks.history, deck, _VERSION_COMMIT_SCAN_LIMIT)
    versions = _versions_from_commits(scanned)
    visible = scanned[: max(1, min(limit, 50))]
    return [
        CommitResponse(
            sha=c.sha, message=c.message, author=c.author, date=c.date, version=versions[c.sha]
        )
        for c in visible
    ]


@router.get(
    "/projects/{slug}/history/diff",
    response_model=DeckDiffResponse,
    dependencies=[project_guard("GetProject", _KIND)],
)
async def get_history_diff(
    slug: str,
    workspace_id: str,
    base: str,
    request: Request,
    head: str | None = None,
    db: AsyncSession = Depends(get_db),
) -> DeckDiffResponse:
    """What changed between two commits on the deck branch: its files (the Files
    panel) and, from ``deck.json`` at both, its slides (added, removed, changed,
    moved).

    ``base`` is the commit the caller wants to diff against (its own baseline,
    e.g. the branch head when the chat session opened this deck). ``head``
    defaults to the current branch tip. Only the deck's own files are reported.
    """
    # Commits by id only: base and head go into the forge's compare URL.
    if not commit_ok(base) or (head and not commit_ok(head)):
        raise HTTPException(status_code=422, detail="base and head are commit ids")
    decks, deck = await _deck(request, db, workspace_id, slug)
    resolved_head = head or deck.head
    if not resolved_head:
        raise HTTPException(status_code=404, detail=f"slides project {slug}")

    def _diff() -> tuple[list[Any], list[dict[str, Any]]]:
        changes = decks.diff(deck, base, resolved_head)
        if deck.legacy or not any(c.path == deck.path(DECK_JSON) for c in changes):
            return changes, []
        return changes, operations.slide_changes(
            decks.read_document_at(deck, base), decks.read_document_at(deck, resolved_head)
        )

    changes, slides = await _in_thread(_diff)
    return DeckDiffResponse(
        base=base,
        head=resolved_head,
        files=[
            DeckDiffFileResponse(
                path=c.path,
                status=c.status,
                additions=c.additions,
                deletions=c.deletions,
                old_path=c.old_path,
            )
            for c in changes
        ],
        slides=[SlideChangeResponse(**row) for row in slides],
    )


@router.get(
    "/projects/{slug}/version",
    response_model=DeckVersionResponse,
    dependencies=[project_guard("GetProject", _KIND)],
)
async def get_deck_version(
    slug: str,
    workspace_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> DeckVersionResponse:
    """0.x semver derived from Conventional Commits history; see `_semver_from_commits`."""
    decks, deck = await _deck(request, db, workspace_id, slug)
    commits = await _in_thread(decks.history, deck, _VERSION_COMMIT_SCAN_LIMIT)
    return DeckVersionResponse(version=_semver_from_commits(commits), commit_count=len(commits))


@router.get(
    "/projects/{slug}/tree",
    response_model=ProjectTreeResponse,
    dependencies=[project_guard("GetProject", _KIND)],
)
async def get_project_tree(
    slug: str,
    workspace_id: str,
    request: Request,
    current_user: User = Depends(get_current_user_required),
    db: AsyncSession = Depends(get_db),
) -> ProjectTreeResponse:
    """The deck's folder (``deck.json``, ``project.json``…) for the sidebar tree,
    and its images (the drive's, or a legacy deck's ``assets/``)."""
    decks, deck = await _deck(request, db, workspace_id, slug)

    def _entries() -> tuple[list[TreeEntryResponse], list[TreeEntryResponse], int]:
        entries = [
            TreeEntryResponse(name=e.name, path=deck.path(e.path), type=e.type, size=e.size)
            for e in decks.list_dir(deck)
        ]
        names = {e.name for e in entries}
        if deck.legacy and DECK_HTML not in names:
            entries.append(
                TreeEntryResponse(name=DECK_HTML, path=deck.path(DECK_HTML), type="file")
            )
        assets: list[TreeEntryResponse] = []
        if deck.legacy:
            assets = [
                TreeEntryResponse(name=e.name, path=deck.path(e.path), type=e.type, size=e.size)
                for e in decks.list_dir(deck, ASSETS)
                if e.name not in _SKIP_ASSET_NAMES
            ]
        embedded = 0
        try:
            embedded = int(deck.meta.get("embedded_images") or 0)
        except (TypeError, ValueError):
            embedded = 0
        if not embedded and DECK_HTML in names:
            embedded = _count_embedded_images(decks.read_text(deck, DECK_HTML) or "")
        return entries, assets, embedded

    entries, assets, embedded = await _in_thread(_entries)
    if not deck.legacy:
        folder = drive_assets.deck_drive_path(slug, ASSETS)
        try:
            files = await drive_assets.list_deck_assets(
                current_user, workspace_id, slug, _get_files_service(request)
            )
        except HTTPException as exc:
            if exc.status_code not in (403, 404, 500):
                raise
            files = []
        assets = [
            TreeEntryResponse(
                name=f.name, path=f"{folder}/{f.name}", type="file", size=int(f.size or 0)
            )
            for f in files
        ]
    if assets and ASSETS not in {e.name for e in entries}:
        entries.append(
            TreeEntryResponse(
                name=ASSETS,
                path=deck.path(ASSETS)
                if deck.legacy
                else drive_assets.deck_drive_path(slug, ASSETS),
                type="dir",
            )
        )
    entries.sort(key=lambda e: (0 if e.type == "dir" else 1, e.name))
    assets.sort(key=lambda e: e.name)
    return ProjectTreeResponse(
        slug=slug,
        root=deck.root,
        entries=entries,
        assets=assets,
        embedded_images=embedded,
        assets_note=deck.meta.get("assets_note")
        or _assets_note(copied=len(assets), embedded=embedded),
    )


class SlideOutlineItem(BaseModel):
    index: int
    id: str | None = None
    eyebrow: str = ""
    title: str = ""
    layout: str = ""


class SlideInsertRequest(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=100)
    after_index: int = -1
    # A layout id of the catalog; the old names (content, section-divider) still map.
    layout: str = Field(default="one-column", max_length=32)
    title: str = Field(default="", max_length=200)
    # The rest of the new slide's slot values, by slot name.
    slots: dict[str, Any] = Field(default_factory=dict)


class SlideIndexRequest(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=100)
    index: int


class SlideReorderRequest(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=100)
    from_index: int | None = None
    to_index: int | None = None
    order: list[int] | None = None


class SlideMutationResponse(BaseModel):
    ok: bool = True
    slug: str
    section_index: int
    section_count: int
    ids: list[str | None] = Field(default_factory=list)
    slides: list[SlideOutlineItem] = Field(default_factory=list)
    html: str | None = None
    commit_sha: str | None = None
    source: str | None = None
    # deck.json as saved: the editor's next base is ``commit_sha``.
    document: dict[str, Any] | None = None
    # A layout change: {"moved": {old slot: new slot}, "dropped": [slots]}.
    change: dict[str, Any] | None = None


class SlidesListResponse(BaseModel):
    ok: bool = True
    slug: str
    section_count: int
    ids: list[str | None] = Field(default_factory=list)
    slides: list[SlideOutlineItem] = Field(default_factory=list)
    read_only: bool = False


class TemplateAssetItem(BaseModel):
    name: str
    kind: str = "embedded"


class SeedTemplateResponse(BaseModel):
    id: str
    # Namespace the id is prefixed with, and the tree it was read from.
    source: str = ""
    origin: str = ""
    name: str
    description: str = ""
    preview_bg: str = "#f4f4f4"
    preview_panel: str = "#ffffff"
    preview_accent: str = "#0072ce"
    preview_ink: str = "#2d2d2d"
    slides: list[SlideOutlineItem] = Field(default_factory=list)
    assets: list[TemplateAssetItem] = Field(default_factory=list)
    # The template of a plain New (slides_default_template_id).
    is_default: bool = False


@router.get(
    "/templates",
    response_model=list[SeedTemplateResponse],
    dependencies=[project_guard("ListProjectTemplates", _KIND, id=(), literal="-")],
)
async def list_seed_templates(
    workspace_id: str,
) -> list[SeedTemplateResponse]:
    """The base templates of the picker, the default flagged."""
    return [SeedTemplateResponse(**row) for row in picker_templates()]


@router.get(
    "/theme",
    dependencies=[project_guard("ListProjectTemplates", _KIND, id=(), literal="-")],
)
async def get_slides_theme(
    workspace_id: str,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """The workspace's deck theme (``theme.json``, #2203), derived from its
    organization's branding with the workspace's overrides. Its ETag is the theme's
    fingerprint; ``measurement_fingerprint`` of the body tells whether measured
    capacities are stale (``naas_abi.apps.nexus.slides.theme``)."""
    theme = await resolve_workspace_theme(db, workspace_id)
    if theme is None:
        raise HTTPException(status_code=404, detail="Workspace not found")
    response.headers["ETag"] = f'"{theme_fingerprint(theme)}"'
    return theme.to_json()


# --- exports (#2208) ---------------------------------------------------------------------

# An export renders in Chromium (and checks the PPTX in LibreOffice): a few at once for
# the process, a bounded number a minute per caller, off the event loop.
_SLIDES_EXPORT = BoundedWork("slides exports", concurrent=2, per_user=20)
# Long decks are exported as a job: the POST answers 202 with its id at once. The job
# runs in this process; its result is also in the deck's exports.json.
_EXPORT_JOBS: dict[str, dict[str, Any]] = {}
_EXPORT_JOBS_KEPT = 200


class ExportResponse(BaseModel):
    status: str  # ready, running, failed
    format: str
    job_id: str | None = None
    export: dict[str, Any] | None = None
    error: str | None = None


def _object_storage(request: Request) -> Any:
    from naas_abi.apps.nexus.apps.api.app.services.files.adapters.primary.files__primary_adapter__dependencies import (  # noqa: E501
        get_object_storage,
    )

    return get_object_storage(request)


def _deck_exports(request: Request, current_user: User, workspace_id: str) -> WorkspaceDeckExports:
    from naas_abi.apps.nexus.apps.api.app.services.slides.deck_check import slides_browser

    async def bounded(fn: Any) -> Any:
        return await _SLIDES_EXPORT.run(current_user.id, fn)

    return WorkspaceDeckExports(
        current_user,
        workspace_id,
        files=_get_files_service(request),
        exporter=DeckExporter(slides_browser(request), SealedOfficeRenderer()),
        storage=_object_storage(request),
        run=bounded,
    )


async def _export_source(
    request: Request,
    db: AsyncSession | None,
    user: User,
    workspace_id: str,
    slug: str,
    commit: str | None = None,
) -> tuple[dict[str, Any], SlidesTemplate]:
    """The deck to export, read as the document route reads it: ``deck.json`` from the
    workspace's repository (at ``commit`` when one is given) and its template on the
    workspace's theme. A deck made before ``deck.json`` has none: 409 (the editor
    downloads its HTML as it is)."""
    if commit is not None and not commit_ok(commit):
        raise HTTPException(status_code=422, detail="commit is a commit id")
    workspace, deck = await _workspace_deck(request, db, user, workspace_id, slug)

    def _read() -> dict[str, Any] | None:
        if deck.legacy:
            return None
        decks = workspace.decks()
        return decks.read_document_at(deck, commit) if commit else decks.read_document(deck)

    document = await _in_thread(_read)
    if document is None:
        raise HTTPException(status_code=409, detail=_EXPORT_BEFORE_LAYOUTS)
    return document, workspace.template_of(deck)


_EXPORT_BEFORE_LAYOUTS = (
    "This deck was made before layouts: it has no server export. Download its HTML from the editor."
)


async def _run_export(
    exports: WorkspaceDeckExports,
    slug: str,
    fmt: str,
    document: dict[str, Any],
    template: SlidesTemplate,
) -> StoredExport:
    from naas_abi.apps.nexus.apps.api.app.services.slides.deck_check import layout_dirs

    return await exports.export(
        slug, fmt, deck=document, theme=template.theme, layout_dirs=layout_dirs(template)
    )


def deck_export_service(
    request: Request,
    db: AsyncSession | None,
    current_user: User,
    workspace_id: str,
    *,
    commit: str | None = None,
) -> DeckExportService:
    """``export(deck_ref, format) -> stored path`` for ``current_user`` in the workspace,
    the deck read as the export route reads it (at ``commit`` when one is given): what
    the agent's export port (``slides/export_port.py``, ``agent.WorkspaceDeckExporter``)
    runs."""
    from naas_abi.apps.nexus.apps.api.app.services.slides.deck_check import layout_dirs

    async def source(slug: str) -> tuple[dict[str, Any], Any, tuple[Any, ...]]:
        document, template = await _export_source(
            request, db, current_user, workspace_id, slug, commit
        )
        return document, template.theme, layout_dirs(template)

    return DeckExportService(_deck_exports(request, current_user, workspace_id), source)


def _export_http_error(exc: BaseException) -> HTTPException:
    if isinstance(exc, HTTPException):
        return exc
    if isinstance(exc, BrowserUnavailable):
        return HTTPException(
            status_code=503,
            detail=f"Slides exports render in headless Chromium, which this server cannot run ({exc}).",
        )
    if isinstance(exc, ExportError):
        return HTTPException(status_code=422, detail=str(exc))
    if isinstance(exc, authz.AuthzDenied):
        return HTTPException(status_code=403, detail=str(exc))
    return (
        _deck_http_error(exc)
        if isinstance(exc, _DECK_FAILURES)
        else HTTPException(status_code=500, detail="The export failed.")
    )


@router.post(
    "/projects/{slug}/export",
    response_model=ExportResponse,
    dependencies=[project_guard("ExportProject", _KIND)],
)
async def export_project(
    slug: str,
    workspace_id: str,
    request: Request,
    format: str = Query(..., pattern="^(html|pptx|pdf)$"),
    commit: str | None = None,
    current_user: User = Depends(get_current_user_required),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Export the deck in ``format`` on the server and keep it in the workspace drive
    under ``operations/slides/<deck>/`` (``exports.py``): the export's path, version
    and, for a PPTX, its parity report. A deck of more than ``LONG_DECK_SLIDES`` slides
    runs as a job: 202 with its id (``GET .../export/jobs/{job_id}``). A deck made
    before ``deck.json`` has no server export (409). ``commit`` exports the deck as it
    was at that commit (its head by default)."""
    document, template = await _export_source(request, db, current_user, workspace_id, slug, commit)
    exports = _deck_exports(request, current_user, workspace_id)
    slides = len(document.get("slides") or [])
    if slides <= LONG_DECK_SLIDES:
        try:
            stored = await _run_export(exports, slug, format, document, template)
        except Exception as exc:  # noqa: BLE001 - answered by its kind
            logger.warning("Slides export of %s failed: %s", slug, exc)
            raise _export_http_error(exc) from exc
        return ExportResponse(status="ready", format=format, export=stored.to_json())

    job_id = uuid.uuid4().hex
    _EXPORT_JOBS[job_id] = {
        "status": "running",
        "format": format,
        "slug": slug,
        "user": current_user.id,
    }
    while len(_EXPORT_JOBS) > _EXPORT_JOBS_KEPT:
        _EXPORT_JOBS.pop(next(iter(_EXPORT_JOBS)))

    async def job() -> None:
        try:
            stored = await _run_export(exports, slug, format, document, template)
        except Exception as exc:  # noqa: BLE001 - the job reports it
            logger.warning("Slides export job %s of %s failed: %s", job_id, slug, exc)
            _EXPORT_JOBS[job_id].update(status="failed", error=str(_export_http_error(exc).detail))
            return
        _EXPORT_JOBS[job_id].update(status="ready", export=stored.to_json())

    task = asyncio.create_task(job())
    _EXPORT_TASKS.add(task)
    task.add_done_callback(_EXPORT_TASKS.discard)
    return JSONResponse(
        status_code=202,
        content=ExportResponse(status="running", format=format, job_id=job_id).model_dump(),
    )


_EXPORT_TASKS: set[asyncio.Task[None]] = set()


@router.get(
    "/projects/{slug}/export/jobs/{job_id}",
    response_model=ExportResponse,
    dependencies=[project_guard("GetProject", _KIND)],
)
async def get_export_job(
    slug: str,
    job_id: str,
    workspace_id: str,
    current_user: User = Depends(get_current_user_required),
) -> ExportResponse:
    job = _EXPORT_JOBS.get(job_id)
    if job is None or job["slug"] != slug or job["user"] != current_user.id:
        raise HTTPException(status_code=404, detail="No such export job")
    return ExportResponse(
        status=job["status"],
        format=job["format"],
        job_id=job_id,
        export=job.get("export"),
        error=job.get("error"),
    )


@router.get(
    "/projects/{slug}/exports",
    dependencies=[project_guard("GetProject", _KIND)],
)
async def list_exports(
    slug: str,
    workspace_id: str,
    request: Request,
    current_user: User = Depends(get_current_user_required),
) -> dict[str, Any]:
    """The deck's exports in the workspace drive: ``exports.json`` (the latest version's
    files, the previous versions)."""
    if not _SLUG_RE.match(slug):
        raise HTTPException(status_code=422, detail="Invalid slug")
    manifest = await _deck_exports(request, current_user, workspace_id).manifest(slug)
    return manifest.to_json(slug)


@router.get(
    "/projects/{slug}/exports/{filename}",
    dependencies=[project_guard("GetProject", _KIND)],
)
async def download_export(
    slug: str,
    filename: str,
    workspace_id: str,
    request: Request,
    current_user: User = Depends(get_current_user_required),
) -> Response:
    """A stored export of the deck, from the workspace drive (the Files rules)."""
    if not _SLUG_RE.match(slug) or not _ASSET_FILENAME_RE.match(filename) or ".." in filename:
        raise HTTPException(status_code=422, detail="Invalid file name")
    content = await drive_assets.read_drive_file(
        current_user,
        workspace_id,
        drive_assets.deck_drive_path(slug, filename),
        _get_files_service(request),
    )
    if content is None:
        raise HTTPException(status_code=404, detail=f"No export {filename}")
    media = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    return Response(
        content=content,
        media_type=media,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# --- slides by index: the editor's structure actions, on deck.json -----------------------

# The layouts of the HTML decks, as the editor still names them.
_LAYOUT_ALIASES = {"content": "one-column", "section-divider": "section"}


def _outline_items(rows: list[dict[str, Any]]) -> list[SlideOutlineItem]:
    return [
        SlideOutlineItem(index=r["index"], id=r["id"], title=r["title"], layout=r["layout"])
        for r in rows
    ]


def _slide_at(document: dict[str, Any], index: int) -> str:
    slides = operations.slides_of(document)
    if not -len(slides) <= index < len(slides):
        raise DeckOperationError(f"no slide at index {index}: the deck has {len(slides)}")
    return str(slides[index].get("id"))


async def _run_slide_mutation(
    *,
    slug: str,
    workspace_id: str,
    request: Request,
    current_user: User,
    db: AsyncSession,
    # (deck, contract) -> (new deck, the slide left selected[, what a layout change did])
    mutate: Callable[[dict[str, Any], Any], tuple[Any, ...]],
    message: str,
) -> SlideMutationResponse:
    """A structure action through the write path: ``mutate`` (deck, contract -> new
    deck, the id of the slide it leaves selected)."""
    workspace = await _workspace(request, db, current_user, workspace_id)

    def _run() -> SlideMutationResponse:
        def operation(document: dict[str, Any], contract: Any) -> Any:
            updated, selected, *change = mutate(document, contract)
            return updated, {"selected": selected, "change": change[0] if change else None}

        saved = workspace.apply(slug, operation, message=message)
        rows = workspace.outline(saved.deck, saved.document)
        ids = [r["id"] for r in rows]
        selected = saved.extra["selected"]
        return SlideMutationResponse(
            ok=True,
            slug=slug,
            section_index=ids.index(selected) if selected in ids else max(0, len(ids) - 1),
            section_count=len(rows),
            ids=list(ids),
            slides=_outline_items(rows),
            html=workspace.render_html(saved.deck, saved.document, editing=True),
            commit_sha=saved.commit_sha,
            source="forgejo",
            document=saved.document,
            change=saved.extra.get("change"),
        )

    return await recorded(
        await _in_thread(_run), workspace_id, "updated", _KIND, slug, "Edited its slides"
    )


@router.get(
    "/projects/{slug}/slides",
    response_model=SlidesListResponse,
    dependencies=[project_guard("GetProject", _KIND)],
)
async def list_slides(
    slug: str,
    workspace_id: str,
    request: Request,
    current_user: User = Depends(get_current_user_required),
    db: AsyncSession = Depends(get_db),
) -> SlidesListResponse:
    """The outline of ``deck.json``: each slide's index, id, layout and title. A deck
    without one has no outline here (it is read-only)."""
    workspace, deck = await _workspace_deck(request, db, current_user, workspace_id, slug)

    def _rows() -> list[dict[str, Any]] | None:
        document = None if deck.legacy else workspace.decks().read_document(deck)
        return None if document is None else workspace.outline(deck, document)

    rows = await _in_thread(_rows)
    items = _outline_items(rows or [])
    return SlidesListResponse(
        ok=True,
        slug=slug,
        section_count=len(items),
        ids=[s.id for s in items],
        slides=items,
        read_only=rows is None,
    )


@router.post(
    "/projects/{slug}/slides/insert",
    response_model=SlideMutationResponse,
    dependencies=[declares("EditProject")],
)
async def insert_slide(
    slug: str,
    body: SlideInsertRequest,
    request: Request,
    current_user: User = Depends(get_current_user_required),
    db: AsyncSession = Depends(get_db),
) -> SlideMutationResponse:
    """Insert a slide on ``layout`` after ``after_index`` (-1 appends), its title and
    ``slots`` as given; refused with the report when they do not make a valid slide."""
    await authz.require(
        "EditProject",
        user=current_user,
        workspace=body.workspace_id,
        id=(_KIND, slug),
        feature=_KIND,
    )
    layout = _LAYOUT_ALIASES.get(body.layout, body.layout)

    def mutate(document: dict[str, Any], contract: Any) -> tuple[dict[str, Any], str]:
        count = len(operations.slides_of(document))
        after = (
            None
            if body.after_index < 0 or body.after_index >= count - 1
            else (_slide_at(document, body.after_index))
        )
        slots = dict(body.slots)
        spec = contract.catalog.get(layout)
        if body.title and spec is not None and spec.title_slot:
            slots.setdefault(spec.title_slot, body.title)
        return operations.add_slide(document, contract.catalog, layout, after=after, slots=slots)

    return await _run_slide_mutation(
        slug=slug,
        workspace_id=body.workspace_id,
        request=request,
        current_user=current_user,
        db=db,
        mutate=mutate,
        message=f"feat(slides): insert slide in {slug}",
    )


@router.post(
    "/projects/{slug}/slides/delete",
    response_model=SlideMutationResponse,
    dependencies=[declares("EditProject")],
)
async def delete_slide(
    slug: str,
    body: SlideIndexRequest,
    request: Request,
    current_user: User = Depends(get_current_user_required),
    db: AsyncSession = Depends(get_db),
) -> SlideMutationResponse:
    """Delete the slide at index. Refuses the last slide."""
    await authz.require(
        "EditProject",
        user=current_user,
        workspace=body.workspace_id,
        id=(_KIND, slug),
        feature=_KIND,
    )

    def mutate(document: dict[str, Any], contract: Any) -> tuple[dict[str, Any], str]:
        del contract
        updated = operations.delete_slide(document, _slide_at(document, body.index))
        remaining = operations.slides_of(updated)
        return updated, str(remaining[min(body.index, len(remaining) - 1)].get("id"))

    return await _run_slide_mutation(
        slug=slug,
        workspace_id=body.workspace_id,
        request=request,
        current_user=current_user,
        db=db,
        mutate=mutate,
        message=f"refactor(slides): delete slide in {slug}",
    )


@router.post(
    "/projects/{slug}/slides/duplicate",
    response_model=SlideMutationResponse,
    dependencies=[declares("EditProject")],
)
async def duplicate_slide(
    slug: str,
    body: SlideIndexRequest,
    request: Request,
    current_user: User = Depends(get_current_user_required),
    db: AsyncSession = Depends(get_db),
) -> SlideMutationResponse:
    """Duplicate the slide at index and insert the copy after it (refused with the
    report when the copy's title repeats one: slide titles are unique)."""
    await authz.require(
        "EditProject",
        user=current_user,
        workspace=body.workspace_id,
        id=(_KIND, slug),
        feature=_KIND,
    )

    def mutate(document: dict[str, Any], contract: Any) -> tuple[dict[str, Any], str]:
        del contract
        return operations.duplicate_slide(document, _slide_at(document, body.index))

    return await _run_slide_mutation(
        slug=slug,
        workspace_id=body.workspace_id,
        request=request,
        current_user=current_user,
        db=db,
        mutate=mutate,
        message=f"feat(slides): duplicate slide in {slug}",
    )


@router.post(
    "/projects/{slug}/slides/reorder",
    response_model=SlideMutationResponse,
    dependencies=[declares("EditProject")],
)
async def reorder_slides(
    slug: str,
    body: SlideReorderRequest,
    request: Request,
    current_user: User = Depends(get_current_user_required),
    db: AsyncSession = Depends(get_db),
) -> SlideMutationResponse:
    """Move one slide (from_index/to_index) or apply a full ``order`` permutation."""
    await authz.require(
        "EditProject",
        user=current_user,
        workspace=body.workspace_id,
        id=(_KIND, slug),
        feature=_KIND,
    )

    def mutate(document: dict[str, Any], contract: Any) -> tuple[dict[str, Any], str]:
        del contract
        ids = [str(s.get("id")) for s in operations.slides_of(document)]
        if body.order is not None:
            if sorted(body.order) != list(range(len(ids))):
                raise DeckOperationError("order must list every slide index once")
            return operations.reorder(document, [ids[i] for i in body.order]), ids[body.order[0]]
        if body.from_index is None or body.to_index is None:
            raise DeckOperationError("Provide from_index and to_index, or order")
        moving = _slide_at(document, body.from_index)
        rest = [i for i in ids if i != moving]
        if not 0 <= body.to_index < len(ids):
            raise DeckOperationError(f"no slide at index {body.to_index}")
        after = rest[body.to_index - 1] if body.to_index > 0 else None
        if after is None:
            order = [moving, *rest]
            return operations.reorder(document, order), moving
        return operations.move_slide(document, moving, after), moving

    return await _run_slide_mutation(
        slug=slug,
        workspace_id=body.workspace_id,
        request=request,
        current_user=current_user,
        db=db,
        mutate=mutate,
        message=f"style(slides): reorder slides in {slug}",
    )


class SlideLayoutRequest(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=100)
    index: int
    # A layout id of the deck's catalogue.
    layout: str = Field(..., min_length=1, max_length=64)
    # True: say what would move and what would be dropped, change nothing.
    preview: bool = False


class SlideLayoutPreviewResponse(BaseModel):
    slug: str
    index: int
    layout: str
    # {"moved": {old slot: new slot}, "dropped": [slots]} (operations.change_layout).
    change: dict[str, Any]


@router.post(
    "/projects/{slug}/slides/change-layout",
    response_model=SlideMutationResponse | SlideLayoutPreviewResponse,
    dependencies=[declares("EditProject")],
)
async def change_slide_layout(
    slug: str,
    body: SlideLayoutRequest,
    request: Request,
    current_user: User = Depends(get_current_user_required),
    db: AsyncSession = Depends(get_db),
) -> SlideMutationResponse | SlideLayoutPreviewResponse:
    """Put the slide at index on another layout: each value goes to the slot that takes
    it, the rest is dropped (``operations.change_layout``), through the write path.
    With ``preview``, only what would move and what would be dropped (#2207)."""
    await authz.require(
        "EditProject",
        user=current_user,
        workspace=body.workspace_id,
        id=(_KIND, slug),
        feature=_KIND,
    )
    if body.preview:
        workspace, deck = await _workspace_deck(request, db, current_user, body.workspace_id, slug)

        def _preview() -> dict[str, Any]:
            document = workspace.document(deck)
            catalog = workspace.contract(deck).catalog
            _, change = operations.change_layout(
                document, catalog, _slide_at(document, body.index), body.layout
            )
            return change.to_dict()

        change = await _in_thread(_preview)
        return SlideLayoutPreviewResponse(
            slug=slug, index=body.index, layout=body.layout, change=change
        )

    def mutate(document: dict[str, Any], contract: Any) -> tuple[dict[str, Any], str, Any]:
        slide_id = _slide_at(document, body.index)
        updated, change = operations.change_layout(
            document, contract.catalog, slide_id, body.layout
        )
        return updated, slide_id, change.to_dict()

    return await _run_slide_mutation(
        slug=slug,
        workspace_id=body.workspace_id,
        request=request,
        current_user=current_user,
        db=db,
        mutate=mutate,
        message=f"refactor(slides): change a slide's layout in {slug}",
    )
