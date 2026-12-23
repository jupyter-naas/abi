"""A deck's exports, made on the server and kept in the workspace drive (#2208).

    exports = WorkspaceDeckExports(user, workspace_id, files=files, decks=decks, ...)
    stored = await exports.export("board-review", "pptx")   # StoredExport
    stored.path   # operations/slides/board-review/board-review.pptx

- **Made** by ``slides.export.DeckExporter`` from ``deck.json`` and the deck's theme
  (its template's, on the workspace's branding): HTML, native PPTX, PDF. The deck's
  pictures are read from the drive (``drive_assets``) and the organization's logos
  from its drive, before the render, which fetches nothing.
- **Kept** under ``operations/slides/<deck>/`` by the Files rules (``PutFile`` as the
  caller, as ``drive_assets``): the latest export of each format at the root
  (``<deck>.pptx``, ``<deck>.pdf``, ``<deck>.html``, the PPTX's parity report
  ``<deck>.pptx.parity.json``), the previous version's under
  ``versions/<semver>/``, and ``exports.json``, the manifest.
- **Versions** (semver, one per state of the deck, shared by its formats): the first
  export is 1.0.0; exporting the same deck again, in any format, keeps the version
  (its file is replaced); otherwise the version moves on from the last one
  (``bump``): **major** when the sequence of slides changed (one added, removed or
  moved), **minor** when the same slides changed layout or the theme changed,
  **patch** when only values changed (text, pictures, notes). On a new version, the
  root's exports move to ``versions/<previous>/`` first, so the root only holds the
  latest version.
- **Trusted only as its own**: ``exports.json`` sits in the drive, where any member
  who writes the deck's folder can edit it. A manifest is used only when its version
  is semver and each entry names the deck's own export at the root
  (``operations/slides/<deck>/<deck>.<format>``, the PPTX's report beside it);
  otherwise it is set aside, logged, and the versions start afresh, so an export
  never reads, moves or deletes a file the manifest points at elsewhere.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import mimetypes
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.files.files__schema import (
    IsDirectoryError,
    NotFoundError,
)
from naas_abi.apps.nexus.apps.api.app.services.slides import drive_assets
from naas_abi.apps.nexus.apps.api.app.services.slides.drive_assets import (
    ASSET_NAME_RE,
    deck_drive_path,
)
from naas_abi.apps.nexus.apps.api.app.services.slides.theme import theme_logo_pictures
from naas_abi.apps.nexus.slides.export.office import OfficeRendererPort, OfficeUnavailable
from naas_abi.apps.nexus.slides.export.service import DeckExport, DeckExporter, ExportFormat
from naas_abi.apps.nexus.slides.theme import Theme, theme_fingerprint

logger = logging.getLogger(__name__)

MANIFEST = "exports.json"
VERSIONS = "versions"
FIRST_VERSION = "1.0.0"
SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
# A deck with more slides than this is exported as a job (``POST`` answers 202).
LONG_DECK_SLIDES = 20


class ExportError(Exception):
    """The deck cannot be exported as asked."""


@dataclass(frozen=True)
class DeckState:
    """What a version is the version of: the slides in order, their layouts, the
    theme, and the whole document."""

    slides: tuple[str, ...]
    layouts: tuple[str, ...]
    theme: str
    document: str

    @classmethod
    def of(cls, deck: Mapping[str, Any], theme: Theme) -> DeckState:
        slides = [s for s in deck.get("slides") or [] if isinstance(s, Mapping)]
        canonical = json.dumps(deck, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        return cls(
            slides=tuple(str(s.get("id")) for s in slides),
            layouts=tuple(str(s.get("layout")) for s in slides),
            theme=theme_fingerprint(theme),
            document=hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
        )

    @classmethod
    def from_json(cls, data: Mapping[str, Any] | None) -> DeckState | None:
        if not isinstance(data, Mapping):
            return None
        try:
            return cls(
                slides=tuple(data["slides"]),
                layouts=tuple(data["layouts"]),
                theme=str(data["theme"]),
                document=str(data["document"]),
            )
        except (KeyError, TypeError):
            return None


def bump(version: str | None, previous: DeckState | None, state: DeckState) -> str:
    """The version of ``state``, after ``version`` (the last export's, of ``previous``)."""
    match = SEMVER_RE.match(version or "")
    if match is None or previous is None:
        return FIRST_VERSION
    if previous == state:
        return version or FIRST_VERSION
    major, minor, patch = (int(part) for part in match.groups())
    if previous.slides != state.slides:
        return f"{major + 1}.0.0"
    if previous.layouts != state.layouts or previous.theme != state.theme:
        return f"{major}.{minor + 1}.0"
    return f"{major}.{minor}.{patch + 1}"


@dataclass(frozen=True)
class StoredExport:
    format: str
    # The export's path in the workspace drive (``operations/slides/<deck>/<deck>.<ext>``).
    path: str
    version: str
    size: int
    sha256: str
    created_at: str
    report_path: str | None = None
    parity: dict[str, Any] | None = None

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Manifest:
    version: str | None = None
    state: DeckState | None = None
    exports: dict[str, dict[str, Any]] = field(default_factory=dict)
    versions: list[dict[str, Any]] = field(default_factory=list)

    @classmethod
    def from_json(cls, data: Mapping[str, Any] | None) -> Manifest:
        if not isinstance(data, Mapping):
            return cls()
        return cls(
            version=data.get("version"),
            state=DeckState.from_json(data.get("state")),
            exports=dict(data.get("exports") or {}),
            versions=list(data.get("versions") or []),
        )

    def is_own(self, slug: str) -> bool:
        """Whether this manifest only names the deck's own exports: a semver version,
        and each entry at its format's path under the deck's folder."""
        if self.version is not None and not SEMVER_RE.match(str(self.version)):
            return False
        for fmt, entry in self.exports.items():
            if fmt not in EXPORT_FORMATS or not isinstance(entry, Mapping):
                return False
            if entry.get("path") != export_path(slug, fmt):
                return False
            report = entry.get("report_path")
            if report is not None and (fmt != "pptx" or report != report_path(slug)):
                return False
        return True

    def to_json(self, slug: str) -> dict[str, Any]:
        return {
            "deck": slug,
            "version": self.version,
            "state": asdict(self.state) if self.state else None,
            "exports": self.exports,
            "versions": self.versions,
        }


EXPORT_FORMATS = frozenset(f.value for f in ExportFormat)


def export_path(slug: str, fmt: str) -> str:
    """The latest export of the deck in ``fmt``: ``operations/slides/<deck>/<deck>.<fmt>``
    (the name ``DeckExporter`` gives it)."""
    return deck_drive_path(slug, f"{slug}.{fmt}")


def report_path(slug: str) -> str:
    """The parity report of the deck's latest PPTX, beside it."""
    return f"{export_path(slug, 'pptx')}.parity.json"


def _now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _data_uri(content: bytes, name: str) -> str:
    media = mimetypes.guess_type(name)[0] or "application/octet-stream"
    if name.lower().endswith(".svg"):
        media = "image/svg+xml"
    return f"data:{media};base64,{base64.b64encode(content).decode()}"


def deck_pictures(deck: Mapping[str, Any]) -> set[str]:
    """Every picture ``src`` the deck's slots name."""
    found: set[str] = set()

    def walk(value: Any) -> None:
        if isinstance(value, Mapping):
            src = value.get("src")
            if isinstance(src, str) and src:
                found.add(src)
            for inner in value.values():
                walk(inner)
        elif isinstance(value, list):
            for inner in value:
                walk(inner)

    for slide in deck.get("slides") or []:
        if isinstance(slide, Mapping):
            walk(slide.get("slots"))
    return found


class WorkspaceDeckExports:
    """The exports of a workspace's decks, as ``user``. ``storage`` is the object
    storage the organizations' logos are read from (optional)."""

    def __init__(
        self,
        user: Any,
        workspace_id: str,
        *,
        files: Any,
        exporter: DeckExporter,
        storage: Any = None,
        run: Any = None,
    ) -> None:
        self.user = user
        self.workspace_id = workspace_id
        self.files = files
        self.exporter = exporter
        self.storage = storage
        # How the blocking export runs: ``await run(fn)`` (a thread by default).
        self._run = run

    # -- pictures -----------------------------------------------------------------------

    @staticmethod
    def _asset_name(slug: str, src: str) -> str | None:
        prefix = deck_drive_path(slug, "assets") + "/"
        name = src[len(prefix) :] if src.startswith(prefix) else src
        return name if ASSET_NAME_RE.match(name) and ".." not in name else None

    async def pictures(self, slug: str, deck: Mapping[str, Any], theme: Theme) -> dict[str, str]:
        """Each picture the deck and its theme name, as a ``data:`` URI: drive paths as
        the editor's render reads them (``drive_assets.deck_assets``), then bare names
        of the deck's ``assets/``."""
        resolved = await drive_assets.deck_assets(self.user, self.workspace_id, self.files, [deck])
        for src in deck_pictures(deck):
            if src.startswith("data:") or src in resolved:
                continue
            name = self._asset_name(slug, src)
            if name is None:
                continue
            content = await drive_assets.read_deck_asset(
                self.user, self.workspace_id, slug, name, self.files
            )
            if content:
                resolved[src] = _data_uri(content, name)
        for url, picture in theme_logo_pictures(self.storage, theme).items():
            resolved.setdefault(url, picture)
        return resolved

    # -- the drive ----------------------------------------------------------------------

    def _storage(self, path: str) -> str:
        return drive_assets.storage_path(self.workspace_id, path)

    async def _write(self, path: str, content: bytes, media: str) -> None:
        await drive_assets.authorize("PutFile", self.user, self.workspace_id, path)
        folder, _, name = self._storage(path).rpartition("/")
        self.files.upload_file(filename=name, path=folder, content=content, content_type=media)

    async def _read(self, path: str) -> bytes | None:
        await drive_assets.authorize("GetFile", self.user, self.workspace_id, path)
        try:
            return self.files.read_file_raw(self._storage(path)).content
        except (NotFoundError, IsDirectoryError):
            return None

    async def _delete(self, path: str) -> None:
        await drive_assets.authorize("DeleteFile", self.user, self.workspace_id, path)
        try:
            self.files.delete_path(self._storage(path))
        except (NotFoundError, IsDirectoryError):
            pass

    async def manifest(self, slug: str) -> Manifest:
        raw = await self._read(deck_drive_path(slug, MANIFEST))
        if not raw:
            return Manifest()
        try:
            manifest = Manifest.from_json(json.loads(raw))
        except ValueError:
            return Manifest()
        if not manifest.is_own(slug):
            logger.warning(
                "Slides: %s of deck %s in workspace %s names files outside the deck's "
                "exports or a version that is not semver; its versions start afresh",
                MANIFEST,
                slug,
                self.workspace_id,
            )
            return Manifest()
        return manifest

    async def _archive(self, slug: str, manifest: Manifest) -> None:
        """Move the root's exports, the previous version's, to ``versions/<semver>/``."""
        if not manifest.version or not manifest.exports:
            return
        moved: dict[str, str] = {}
        for fmt, entry in manifest.exports.items():
            for key in ("path", "report_path"):
                source = entry.get(key)
                if not source:
                    continue
                name = source.rsplit("/", 1)[-1]
                target = deck_drive_path(slug, VERSIONS, manifest.version, name)
                content = await self._read(source)
                if content is None:
                    continue
                await self._write(
                    target, content, mimetypes.guess_type(name)[0] or "application/octet-stream"
                )
                await self._delete(source)
                if key == "path":
                    moved[fmt] = target
        manifest.versions.insert(
            0, {"version": manifest.version, "exports": moved, "archived_at": _now()}
        )
        manifest.exports = {}

    async def store(self, slug: str, export: DeckExport, state: DeckState) -> StoredExport:
        """Keep ``export`` (of the deck in ``state``) in the drive."""
        manifest = await self.manifest(slug)
        version = bump(manifest.version, manifest.state, state)
        if version != manifest.version:
            await self._archive(slug, manifest)
        fmt = export.format.value
        path = export_path(slug, fmt)
        await self._write(path, export.content, export.media_type)
        report = None
        parity = None
        if export.format is ExportFormat.PPTX:
            if export.parity is not None:
                parity = {"passed": export.parity.passed, **export.parity.summary()}
                report = report_path(slug)
                body = json.dumps(export.parity.to_dict(), indent=2).encode("utf-8")
                await self._write(report, body, "application/json")
            else:
                parity = {"passed": None, "error": export.parity_error}
        stored = StoredExport(
            format=fmt,
            path=path,
            version=version,
            size=len(export.content),
            sha256=export.sha256,
            created_at=_now(),
            report_path=report,
            parity=parity,
        )
        manifest.version = version
        manifest.state = state
        manifest.exports[fmt] = stored.to_json()
        body = json.dumps(manifest.to_json(slug), indent=2).encode("utf-8")
        await self._write(deck_drive_path(slug, MANIFEST), body, "application/json")
        return stored

    async def export(
        self,
        slug: str,
        format: str,
        *,
        deck: Mapping[str, Any],
        theme: Theme,
        layout_dirs: tuple[Any, ...],
    ) -> StoredExport:
        """Make the deck's export in ``format`` and keep it: what ``slides.export_port``
        (#2206) asks, ``export(deck_ref, format) -> stored path``, once the caller has
        read the deck and its theme."""
        try:
            fmt = ExportFormat(format)
        except ValueError as error:
            raise ExportError(f"Unknown export format {format!r}: html, pptx or pdf") from error
        pictures = await self.pictures(slug, deck, theme)

        def assets(src: str) -> str | None:
            return src if src.startswith("data:") else pictures.get(src)

        def make() -> DeckExport:
            return self.exporter.export(
                deck, theme, fmt, slug=slug, assets=assets, layout_dirs=layout_dirs
            )

        if self._run is not None:
            export = await self._run(make)
        else:
            import asyncio

            export = await asyncio.to_thread(make)
        return await self.store(slug, export, DeckState.of(deck, theme))


# What a deck export reads: ``deck.json``, its theme and its layout folders, by slug.
DeckSource = Callable[[str], Awaitable[tuple[Mapping[str, Any], Theme, tuple[Any, ...]]]]


class DeckExportService:
    """``export(deck_ref, format) -> stored path``, the shape of ``slides/export_port.py``
    (#2206): reads the deck through ``source`` (the router's ``deck_export_service``
    reads it as the export route does), then makes and keeps the export."""

    def __init__(self, exports: WorkspaceDeckExports, source: DeckSource) -> None:
        self.exports = exports
        self.source = source

    async def stored(self, deck_ref: str, format: str) -> StoredExport:
        deck, theme, layout_dirs = await self.source(deck_ref)
        return await self.exports.export(
            deck_ref, format, deck=deck, theme=theme, layout_dirs=layout_dirs
        )

    async def export(self, deck_ref: str, format: str) -> str:
        """The export's path in the workspace drive."""
        return (await self.stored(deck_ref, format)).path


class SealedOfficeRenderer(OfficeRendererPort):
    """The parity gate's LibreOffice, run as the Files previews run it
    (``files/office_conversion.py``): a child process with limits, a profile of its
    own, no macros, none of the API's environment."""

    def to_pdf(self, pptx: bytes) -> bytes:
        import os
        import shutil

        from naas_abi.apps.nexus.apps.api.app.services.files.office_conversion import (
            ConversionFailed as PreviewConversionFailed,
        )
        from naas_abi.apps.nexus.apps.api.app.services.files.office_conversion import (
            convert_to_pdf,
        )
        from naas_abi.apps.nexus.slides.export.office import ConversionFailed

        soffice = shutil.which("soffice") or shutil.which("libreoffice")
        if not soffice:
            raise OfficeUnavailable("LibreOffice is not installed on the API service")
        try:
            return convert_to_pdf(
                soffice,
                "deck.pptx",
                pptx,
                wrapper=os.environ.get("NEXUS_OFFICE_CONVERTER_WRAPPER", ""),
            )
        except PreviewConversionFailed as error:
            raise ConversionFailed(str(error)) from error


__all__ = [
    "FIRST_VERSION",
    "LONG_DECK_SLIDES",
    "DeckExportService",
    "DeckSource",
    "SealedOfficeRenderer",
    "MANIFEST",
    "DeckState",
    "ExportError",
    "Manifest",
    "StoredExport",
    "WorkspaceDeckExports",
    "bump",
    "deck_pictures",
]
