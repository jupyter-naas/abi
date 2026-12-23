"""Slides FastAPI primary adapter.

Business-facing slide decks in the workspace's Code repository: one branch per
deck (``slides/<deck>``), its files under ``slides/<deck>/`` (``decks.py``). Decks
made before (#2209) live in the platform repository and are read-only (legacy).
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
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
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
from naas_abi.apps.nexus.apps.api.app.services.slides.deck_check import require_valid_deck
from naas_abi.apps.nexus.apps.api.app.services.slides.decks import (
    ASSETS,
    DECK_HTML,
    Deck,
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
    open_decks,
)
from naas_abi.apps.nexus.apps.api.app.services.slides.templates import (
    SlidesTemplate,
    UnknownTemplateError,
    deck_files,
    default_template_id,
    find_template,
    on_theme,
    picker_templates,
    starter_deck,
)
from naas_abi.apps.nexus.apps.api.app.services.slides.theme import resolve_workspace_theme
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.recorder import (
    record_activity,
    recorded,
    settings_summary,
)
from naas_abi.apps.nexus.slides.export.service import DeckExporter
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
    """Who a commit is by: the signed-in user (Nexus writes as itself)."""
    email = str(user.email or "")
    name = (user.name or "").strip() or email.split("@", 1)[0] or "abi-user"
    return ProjectAuthor(user_id=str(user.id), name=name, email=email)


def _now() -> str:
    return datetime.now(UTC).isoformat()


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
    from naas_abi.apps.nexus.apps.api.app.services.files.adapters.primary.files__primary_adapter__dependencies import (  # noqa: E501
        get_files_service,
        get_object_storage,
    )

    return get_files_service(get_object_storage(request))


def _deck_meta(deck: Deck, workspace_id: str, **changes: Any) -> dict[str, Any]:
    """``project.json`` of a deck with ``changes``, always naming the workspace."""
    meta = dict(deck.meta)
    meta.update(changes)
    meta["slug"] = meta.get("slug") or deck.slug
    meta["workspace_id"] = workspace_id
    meta["updated_at"] = _now()
    return meta


def _read_deck_html(decks: SlidesDecks, deck: Deck) -> str:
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
    title: str = Field(..., min_length=1, max_length=120)
    slug: str | None = Field(default=None, max_length=64)
    # Empty: the configured default (slides_default_template_id, else abi/default).
    template_id: str | None = Field(default=None, max_length=_TEMPLATE_ID_MAX_LEN)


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


class DeckDiffResponse(BaseModel):
    base: str
    head: str
    files: list[DeckDiffFileResponse]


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
        deck_path=deck.path(DECK_HTML),
        template_id=str(meta.get("template_id") or ""),
        updated_at=meta.get("updated_at"),
        commit_sha=deck.head,
        archived=bool(meta.get("archived")),
        repo_id=deck.repo_id,
        legacy=deck.legacy,
        read_only=deck.read_only,
    )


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
    """A new deck in the workspace's Code repository, made on the first deck."""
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
    template = on_theme(
        _template(body.template_id or default_template_id()),
        await resolve_workspace_theme(db, body.workspace_id) if db is not None else None,
    )
    files = deck_files(starter_deck(body.title, template), template)
    decks = await _decks(request, db, body.workspace_id, create=True)
    if await _in_thread(decks.find, slug) is not None:
        raise HTTPException(status_code=409, detail=f"Slides project '{slug}' already exists")
    meta = {
        "slug": slug,
        "workspace_id": body.workspace_id,
        "title": body.title,
        "template_id": template.id,
        "theme": template.theme_id,
        "archived": False,
        "updated_at": None,
        "created_by": str(current_user.id),
    }
    deck = await _in_thread(
        decks.create,
        slug,
        files=files,
        meta=meta,
        message=f"feat(slides): create {slug} from {template.id}",
        author=_author(current_user),
    )
    await record_activity(body.workspace_id, "created", _KIND, slug, body.title, label=body.title)
    return _project(deck)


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
    """Rename (title) and/or archive a deck. Slug and git folder stay put."""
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
    db: AsyncSession = Depends(get_db),
) -> DeckResponse:
    """The deck's HTML, as saved in its repository."""
    decks, deck = await _deck(request, db, workspace_id, slug)
    html = await _in_thread(_read_deck_html, decks, deck)
    return DeckResponse(
        slug=slug, path=deck.path(DECK_HTML), html=html, commit_sha=deck.head, source="forgejo"
    )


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


def _save_html(
    decks: SlidesDecks,
    deck: Deck,
    *,
    html: str,
    message: str,
    workspace_id: str,
    author: ProjectAuthor,
    **meta_changes: Any,
) -> str:
    """One commit: the deck's HTML and its touched ``project.json``."""
    return decks.commit(
        deck,
        writes={DECK_HTML: html.encode("utf-8")},
        meta=_deck_meta(deck, workspace_id, **meta_changes),
        message=message,
        author=author,
    )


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
    """Save the deck: one commit on its branch."""
    await authz.require(
        "SaveProject",
        user=current_user,
        workspace=body.workspace_id,
        id=(_KIND, slug),
        feature=_KIND,
    )
    decks, deck = await _deck(request, db, body.workspace_id, slug)
    changes = {"template_id": body.template_id} if body.template_id else {}
    sha = await _in_thread(
        _save_html,
        decks,
        deck,
        html=body.html,
        message=_conventional_message(body.message),
        workspace_id=body.workspace_id,
        author=_author(current_user),
        **changes,
    )
    return await recorded(
        DeckResponse(
            slug=slug, path=deck.path(DECK_HTML), html=body.html, commit_sha=sha, source="forgejo"
        ),
        body.workspace_id,
        "updated",
        _KIND,
        slug,
        "Edited",
    )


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
    """Put the deck on a template's theme: ``deck.json`` keeps its slides, and
    ``deck.html`` is rendered again. A deck made before ``deck.json`` has no theme to
    change: 409. The deck is checked on its new theme first (schema, structure,
    render, #2205): 422 with the report when it does not fit it."""
    await authz.require(
        "ApplyProjectTemplate",
        user=current_user,
        workspace=body.workspace_id,
        id=(_KIND, slug),
        feature=_KIND,
    )
    template = on_theme(
        _template(body.template_id),
        await resolve_workspace_theme(db, body.workspace_id) if db is not None else None,
    )
    decks, deck = await _deck(request, db, body.workspace_id, slug)
    if deck.read_only:
        raise _deck_http_error(DeckReadOnlyError(slug))
    try:
        document = await _in_thread(decks.read_document, deck)
    except DeckError as exc:
        raise _deck_http_error(exc) from exc
    if document is None:
        raise HTTPException(
            status_code=409,
            detail="This deck was made before layouts: its template cannot change.",
        )
    themed = {**document, "theme": template.theme_id}
    await require_valid_deck(request, themed, template)
    files = deck_files(themed, template)
    sha = await _in_thread(
        decks.commit,
        deck,
        writes=files,
        message=f"feat(slides): apply template {template.id}",
        author=_author(current_user),
        meta=_deck_meta(deck, body.workspace_id, template_id=template.id, theme=template.theme_id),
    )
    html = files[DECK_HTML].decode("utf-8")
    return await recorded(
        DeckResponse(
            slug=slug, path=deck.path(DECK_HTML), html=html, commit_sha=sha, source="forgejo"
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
    """Files changed between two commits on the deck branch, for the Files panel.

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
    changes = await _in_thread(decks.diff, deck, base, resolved_head)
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
    """The deck's folder (``deck.html``, ``project.json``…) for the sidebar tree,
    and its images (the drive's, or a legacy deck's ``assets/``)."""
    decks, deck = await _deck(request, db, workspace_id, slug)

    def _entries() -> tuple[list[TreeEntryResponse], list[TreeEntryResponse], int]:
        entries = [
            TreeEntryResponse(name=e.name, path=deck.path(e.path), type=e.type, size=e.size)
            for e in decks.list_dir(deck)
        ]
        if DECK_HTML not in {e.name for e in entries}:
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
        if not embedded:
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
    layout: str = Field(default="content", max_length=32)
    title: str = Field(default="", max_length=200)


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


class SlidesListResponse(BaseModel):
    ok: bool = True
    slug: str
    section_count: int
    ids: list[str | None] = Field(default_factory=list)
    slides: list[SlideOutlineItem] = Field(default_factory=list)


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
    request: Request, db: AsyncSession | None, workspace_id: str, slug: str
) -> tuple[dict[str, Any], SlidesTemplate]:
    """The deck to export: ``deck.json`` and its template on the workspace's theme. A
    deck made before ``deck.json`` has none: 409 (the editor downloads its HTML as it
    is)."""
    decks, deck = await _deck(request, db, workspace_id, slug)
    template_id = str(deck.meta.get("template_id") or "") or default_template_id()
    try:
        template = find_template(template_id)
    except UnknownTemplateError:
        template = find_template(default_template_id())
    if db is not None:
        template = on_theme(template, await resolve_workspace_theme(db, workspace_id))
    document = None
    if not deck.legacy:
        try:
            document = await _in_thread(decks.read_document, deck)
        except DeckError:
            document = None
    if document is None:
        raise HTTPException(status_code=409, detail=_EXPORT_BEFORE_LAYOUTS)
    return document, template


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
    request: Request, db: AsyncSession | None, current_user: User, workspace_id: str
) -> DeckExportService:
    """``export(deck_ref, format) -> stored path`` for ``current_user`` in the workspace,
    the deck read as the export route reads it: what the agent's export port (#2206)
    is wired to."""
    from naas_abi.apps.nexus.apps.api.app.services.slides.deck_check import layout_dirs

    async def source(slug: str) -> tuple[dict[str, Any], Any, tuple[Any, ...]]:
        document, template = await _export_source(request, db, workspace_id, slug)
        return document, template.theme, layout_dirs(template)

    return DeckExportService(_deck_exports(request, current_user, workspace_id), source)


def _export_http_error(exc: BaseException) -> HTTPException:
    from naas_abi.apps.nexus.slides.browser import BrowserUnavailable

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
    current_user: User = Depends(get_current_user_required),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Export the deck in ``format`` on the server and keep it in the workspace drive
    under ``operations/slides/<deck>/`` (``exports.py``): the export's path, version
    and, for a PPTX, its parity report. A deck of more than ``LONG_DECK_SLIDES`` slides
    runs as a job: 202 with its id (``GET .../export/jobs/{job_id}``). A deck made
    before ``deck.json`` has no server export (409)."""
    document, template = await _export_source(request, db, workspace_id, slug)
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


def _mutation_outline(html: str) -> tuple[list[SlideOutlineItem], list[str | None]]:
    from naas_abi.tools.slides_tools import (
        _slide_outline_items,
        _split_sections,
    )

    _prefix, sections, _suffix = _split_sections(html)
    items = _slide_outline_items(sections)
    slides = [
        SlideOutlineItem(
            index=int(item["index"]),
            id=item.get("id"),
            title=str(item.get("title") or ""),
            layout=str(item.get("layout") or ""),
        )
        for item in items
    ]
    return slides, [s.id for s in slides]


def _mutation_http_error(result: dict) -> HTTPException:
    detail = str(result.get("error") or "Slide mutation failed")
    status = 409 if "last slide" in detail.lower() else 422
    return HTTPException(status_code=status, detail=detail)


async def _run_slide_html_mutation(
    *,
    slug: str,
    workspace_id: str,
    request: Request,
    current_user: User,
    db: AsyncSession,
    mutate,
    message: str,
) -> SlideMutationResponse:
    decks, deck = await _deck(request, db, workspace_id, slug)
    if deck.read_only:
        raise _deck_http_error(DeckReadOnlyError(slug))

    def _run() -> SlideMutationResponse:
        html = _read_deck_html(decks, deck)
        mutated = mutate(html)
        if mutated.get("error"):
            raise _mutation_http_error(mutated)
        new_html = str(mutated["html"])
        commit_sha = _save_html(
            decks,
            deck,
            html=new_html,
            message=message,
            workspace_id=workspace_id,
            author=_author(current_user),
        )
        slides = [
            SlideOutlineItem(
                index=int(item["index"]),
                id=item.get("id"),
                title=str(item.get("title") or ""),
                layout=str(item.get("layout") or ""),
            )
            for item in mutated.get("slides") or []
        ]
        return SlideMutationResponse(
            ok=True,
            slug=slug,
            section_index=int(mutated["section_index"]),
            section_count=int(mutated["section_count"]),
            ids=list(mutated.get("ids") or []),
            slides=slides,
            html=new_html,
            commit_sha=commit_sha,
            source="forgejo",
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
    db: AsyncSession = Depends(get_db),
) -> SlidesListResponse:
    """Outline of ``<section>`` slides. No HTML body."""
    decks, deck = await _deck(request, db, workspace_id, slug)
    html = await _in_thread(_read_deck_html, decks, deck)
    slides, ids = _mutation_outline(html)
    return SlidesListResponse(
        ok=True,
        slug=slug,
        section_count=len(slides),
        ids=ids,
        slides=slides,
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
    """Insert a slide after ``after_index`` (-1 appends). Same mutation as the agent tool."""
    from naas_abi.tools.slides_tools import _insert_slide_html

    await authz.require(
        "EditProject",
        user=current_user,
        workspace=body.workspace_id,
        id=(_KIND, slug),
        feature=_KIND,
    )
    return await _run_slide_html_mutation(
        slug=slug,
        workspace_id=body.workspace_id,
        request=request,
        current_user=current_user,
        db=db,
        mutate=lambda html: _insert_slide_html(
            html,
            after_index=body.after_index,
            layout=body.layout,
            title=body.title,
        ),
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
    from naas_abi.tools.slides_tools import _delete_slide_html

    await authz.require(
        "EditProject",
        user=current_user,
        workspace=body.workspace_id,
        id=(_KIND, slug),
        feature=_KIND,
    )
    return await _run_slide_html_mutation(
        slug=slug,
        workspace_id=body.workspace_id,
        request=request,
        current_user=current_user,
        db=db,
        mutate=lambda html: _delete_slide_html(html, body.index),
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
    """Duplicate the slide at index and insert the copy after it."""
    from naas_abi.tools.slides_tools import _duplicate_slide_html

    await authz.require(
        "EditProject",
        user=current_user,
        workspace=body.workspace_id,
        id=(_KIND, slug),
        feature=_KIND,
    )
    return await _run_slide_html_mutation(
        slug=slug,
        workspace_id=body.workspace_id,
        request=request,
        current_user=current_user,
        db=db,
        mutate=lambda html: _duplicate_slide_html(html, body.index),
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
    from naas_abi.tools.slides_tools import _reorder_slides_html

    await authz.require(
        "EditProject",
        user=current_user,
        workspace=body.workspace_id,
        id=(_KIND, slug),
        feature=_KIND,
    )
    return await _run_slide_html_mutation(
        slug=slug,
        workspace_id=body.workspace_id,
        request=request,
        current_user=current_user,
        db=db,
        mutate=lambda html: _reorder_slides_html(
            html,
            from_index=body.from_index,
            to_index=body.to_index,
            order=body.order,
        ),
        message=f"style(slides): reorder slides in {slug}",
    )
