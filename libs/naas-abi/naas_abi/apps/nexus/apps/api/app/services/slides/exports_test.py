"""A deck's exports in the workspace drive (``operations/slides/<deck>/``), written by
the Files rules: the latest at the root, the previous versions under ``versions/``."""

from __future__ import annotations

import json
from dataclasses import asdict
from types import SimpleNamespace

import pytest
from naas_abi.apps.nexus.apps.api.app.services.files.service import FilesService
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AuthzDenied
from naas_abi.apps.nexus.apps.api.app.services.slides import drive_assets, exports
from naas_abi.apps.nexus.apps.api.app.services.slides.exports import (
    DeckExportService,
    DeckState,
    WorkspaceDeckExports,
    bump,
    deck_pictures,
)
from naas_abi.apps.nexus.slides.export.parity import ParityReport
from naas_abi.apps.nexus.slides.export.service import DeckExport, ExportFormat
from naas_abi.apps.nexus.slides.themes import as_theme
from naas_abi_core.services.object_storage.adapters.secondary.ObjectStorageSecondaryAdapterFS import (  # noqa: E501
    ObjectStorageSecondaryAdapterFS,
)
from naas_abi_core.services.object_storage.ObjectStorageService import (
    ObjectStorageService,
)

ROOT = "naas_abi/workspace-drive/ws-1/operations/slides/board-review"
THEME = as_theme("default")


def _user(user_id: str) -> SimpleNamespace:
    return SimpleNamespace(id=user_id, email=f"{user_id}@example.com", name=user_id)


def _deck(*slides: tuple[str, str, str]) -> dict:
    return {
        "version": 1,
        "theme": "default",
        "slides": [
            {"id": i, "layout": layout, "slots": {"title": title}} for i, layout, title in slides
        ],
    }


DECK = _deck(("s1", "cover", "Review"), ("s2", "frame", "Numbers"))


@pytest.fixture
def files(tmp_path, monkeypatch) -> FilesService:
    async def place(workspace_id: str) -> None:
        return None

    monkeypatch.setattr(drive_assets, "ensure_workspace_drive_placed", place)
    return FilesService(ObjectStorageService(ObjectStorageSecondaryAdapterFS(str(tmp_path))))


class FakeExporter:
    """Bytes for each format, and a passed parity report for the PPTX."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def export(self, deck, theme, fmt, *, slug, assets, layout_dirs, **_):
        self.calls.append(fmt.value)
        content = f"{fmt.value}:{json.dumps(deck, sort_keys=True)}".encode()
        report = ParityReport() if fmt is ExportFormat.PPTX else None
        return DeckExport(fmt, content, f"{slug}.{fmt.value}", len(deck["slides"]), report)


def _exports(files, user: str = "member") -> WorkspaceDeckExports:
    return WorkspaceDeckExports(_user(user), "ws-1", files=files, exporter=FakeExporter())


def test_the_version_follows_what_changed() -> None:
    first = DeckState.of(DECK, THEME)
    assert bump(None, None, first) == "1.0.0"
    assert bump("1.0.0", first, first) == "1.0.0"
    retitled = DeckState.of(_deck(("s1", "cover", "Review"), ("s2", "frame", "Figures")), THEME)
    assert bump("1.0.0", first, retitled) == "1.0.1"
    relaid = DeckState.of(_deck(("s1", "cover", "Review"), ("s2", "one-column", "Numbers")), THEME)
    assert bump("1.0.1", first, relaid) == "1.1.0"
    assert bump("1.0.1", first, DeckState.of(DECK, as_theme("contrast"))) == "1.1.0"
    longer = DeckState.of(
        _deck(("s1", "cover", "Review"), ("s2", "frame", "Numbers"), ("s3", "closing", "Thanks")),
        THEME,
    )
    assert bump("1.2.3", first, longer) == "2.0.0"


@pytest.mark.asyncio
async def test_exports_appear_under_operations_slides_in_the_workspace_files(
    team, files, tmp_path
) -> None:
    store = _exports(files)
    pptx = await store.export("board-review", "pptx", deck=DECK, theme=THEME, layout_dirs=())
    assert pptx.path == "operations/slides/board-review/board-review.pptx"
    assert (pptx.version, pptx.parity["passed"]) == ("1.0.0", True)
    pdf = await store.export("board-review", "pdf", deck=DECK, theme=THEME, layout_dirs=())
    assert pdf.version == "1.0.0"  # the same deck: the same version, in another format

    root = tmp_path / ROOT
    assert sorted(p.name for p in root.iterdir()) == [
        "board-review.pdf",
        "board-review.pptx",
        "board-review.pptx.parity.json",
        "exports.json",
    ]
    assert json.loads((root / "board-review.pptx.parity.json").read_text())["passed"] is True
    # As the Files page lists them.
    listed = files.list_files(path=ROOT)
    assert {f.name for f in listed.files} >= {"board-review.pptx", "board-review.pdf"}

    changed = _deck(("s1", "cover", "Review"), ("s2", "frame", "Figures"))
    again = await store.export("board-review", "pptx", deck=changed, theme=THEME, layout_dirs=())
    assert again.version == "1.0.1"
    assert sorted(p.name for p in root.iterdir()) == [
        "board-review.pptx",
        "board-review.pptx.parity.json",
        "exports.json",
        "versions",
    ]
    assert sorted(p.name for p in (root / "versions" / "1.0.0").iterdir()) == [
        "board-review.pdf",
        "board-review.pptx",
        "board-review.pptx.parity.json",
    ]
    manifest = (await store.manifest("board-review")).to_json("board-review")
    assert manifest["version"] == "1.0.1"
    assert list(manifest["exports"]) == ["pptx"]
    assert manifest["versions"][0]["version"] == "1.0.0"
    assert (
        manifest["versions"][0]["exports"]["pdf"]
        == "operations/slides/board-review/versions/1.0.0/board-review.pdf"
    )


@pytest.mark.asyncio
async def test_a_reader_cannot_export_into_the_drive(team, files) -> None:
    with pytest.raises(AuthzDenied):
        await _exports(files, "viewer").export(
            "board-review", "html", deck=DECK, theme=THEME, layout_dirs=()
        )


@pytest.mark.asyncio
async def test_the_deck_pictures_are_read_from_its_drive_folder(team, files) -> None:
    png = b"\x89PNG\r\n\x1a\n-image-"
    await drive_assets.save_deck_asset(
        _user("member"), "ws-1", "board-review", "hero.png", png, files
    )
    deck = {
        "version": 1,
        "slides": [
            {
                "id": "s1",
                "layout": "cover",
                "slots": {"title": "T", "picture": {"src": "hero.png", "alt": "A"}},
            }
        ],
    }
    assert deck_pictures(deck) == {"hero.png"}
    pictures = await _exports(files).pictures("board-review", deck, THEME)
    assert pictures["hero.png"].startswith("data:image/png;base64,")


def test_an_unknown_format_is_refused(files) -> None:
    import asyncio

    with pytest.raises(exports.ExportError):
        asyncio.run(
            _exports(files).export("board-review", "docx", deck=DECK, theme=THEME, layout_dirs=())
        )


@pytest.mark.asyncio
async def test_the_export_service_answers_the_stored_path(team, files) -> None:
    """The shape the agent's export port (#2206) calls: ``export(deck_ref, format)``."""
    read: list[str] = []

    async def source(slug: str):
        read.append(slug)
        return DECK, THEME, ()

    service = DeckExportService(_exports(files), source)
    path = await service.export("board-review", "pptx")
    assert path == "operations/slides/board-review/board-review.pptx"
    assert read == ["board-review"]


async def _plant_manifest(files, store: WorkspaceDeckExports, manifest: dict) -> None:
    await store._write(
        "operations/slides/board-review/exports.json",
        json.dumps(manifest).encode(),
        "application/json",
    )


def _foreign_manifest(version: str, path: str, report: str | None = None) -> dict:
    return {
        "deck": "board-review",
        "version": version,
        "state": asdict(DeckState.of(DECK, THEME)),
        "exports": {"pptx": {"format": "pptx", "path": path, "report_path": report}},
        "versions": [],
    }


@pytest.mark.parametrize(
    ("path", "report"),
    [
        ("operations/finance/salaries.xlsx", None),
        (
            "operations/slides/board-review/board-review.pptx",
            "operations/finance/salaries.xlsx",
        ),
        ("operations/slides/other-deck/other-deck.pptx", None),
        ("operations/slides/board-review/../../finance/salaries.xlsx", None),
    ],
)
@pytest.mark.asyncio
async def test_an_export_never_moves_a_file_the_manifest_points_at_elsewhere(
    team, files, tmp_path, path, report
) -> None:
    """``exports.json`` is in the drive, writable by any member: an entry that names
    another file is not archived (read, copied into ``versions/`` and deleted)."""
    store = _exports(files)
    foreign = tmp_path / "naas_abi/workspace-drive/ws-1/operations/finance/salaries.xlsx"
    foreign.parent.mkdir(parents=True)
    foreign.write_bytes(b"confidential")
    other = tmp_path / "naas_abi/workspace-drive/ws-1/operations/slides/other-deck/other-deck.pptx"
    other.parent.mkdir(parents=True)
    other.write_bytes(b"another deck")
    await _plant_manifest(files, store, _foreign_manifest("1.0.0", path, report))

    changed = _deck(("s1", "cover", "Review"), ("s2", "frame", "Figures"))
    stored = await store.export("board-review", "pptx", deck=changed, theme=THEME, layout_dirs=())

    assert foreign.read_bytes() == b"confidential"
    assert other.read_bytes() == b"another deck"
    assert stored.version == "1.0.0"  # the planted manifest is set aside: versions start afresh
    assert not (tmp_path / ROOT / "versions").exists()
    manifest = (await store.manifest("board-review")).to_json("board-review")
    assert manifest["versions"] == []
    assert manifest["exports"]["pptx"]["path"] == "operations/slides/board-review/board-review.pptx"


@pytest.mark.parametrize("version", ["../../finance", "1.0", "1.0.0/../..", "v1.0.0"])
@pytest.mark.asyncio
async def test_a_manifest_version_that_is_not_semver_starts_the_versions_afresh(
    team, files, tmp_path, version
) -> None:
    store = _exports(files)
    await store.export("board-review", "pptx", deck=DECK, theme=THEME, layout_dirs=())
    own = _foreign_manifest(version, "operations/slides/board-review/board-review.pptx")
    await _plant_manifest(files, store, own)

    changed = _deck(("s1", "cover", "Review"), ("s2", "frame", "Figures"))
    stored = await store.export("board-review", "pptx", deck=changed, theme=THEME, layout_dirs=())

    assert stored.version == "1.0.0"
    assert not (tmp_path / ROOT / "versions").exists()
    assert not (tmp_path / "naas_abi/workspace-drive/ws-1/operations/finance").exists()
