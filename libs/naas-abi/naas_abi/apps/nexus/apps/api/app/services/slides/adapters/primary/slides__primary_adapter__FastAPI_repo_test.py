"""Decks in the workspace's Code repository (#2209), on the real routes, a real IAM
and git on disk: the repository made on the first deck and the workspace's alone,
history, diff and version per deck, legacy decks read-only, no Coder runtime."""

from __future__ import annotations

import ast
import inspect
import json
from pathlib import Path

import pytest
import pytest_asyncio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
    User,
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.core.database import get_db
from naas_abi.apps.nexus.apps.api.app.models import WorkspaceModel
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.adapters.primary import (
    coding_environment__primary_adapter__guard as guard_api,
)
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.adapters.primary import (
    coding_environment__primary_adapter__repositories as ce_api,
)
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.testing import (
    AsUser,
    code_iam,
)
from naas_abi.apps.nexus.apps.api.app.services.slides.adapters.primary import (
    slides__primary_adapter__FastAPI as slides_api,
)
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.services.source_control.adapters.secondary.LocalGitAdapter import (
    LocalGitAdapter,
)
from naas_abi_core.services.source_control.SourceControlPorts import FileWrite
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)
from sqlalchemy import select

WS1 = {"workspace_id": "ws-1"}
WS2 = {"workspace_id": "ws-2"}


class World:
    def __init__(self, nexus, nexus_db, tmp_path: Path) -> None:
        self.nexus = nexus
        self.db = nexus_db
        self.sc = SourceControlService(LocalGitAdapter(repos_root=str(tmp_path / "git")))
        self.sc.set_services(IEngine.Services(iam=nexus.iam))
        self.provisioned: list[str] = []
        self.holder = {"user": "member"}
        app = FastAPI()
        app.state.source_control = self.sc
        # A coding environment service that records any provisioning: opening a
        # deck must never ask for one.
        app.state.coding_environment = self
        app.include_router(slides_api.router, prefix="/slides")
        app.include_router(ce_api.router, prefix="/coding-environments")
        app.add_middleware(AsUser, nexus=nexus, holder=self.holder)
        app.dependency_overrides[get_current_user_required] = lambda: User.model_construct(
            id=self.holder["user"],
            email=f"{self.holder['user']}@example.com",
            name=self.holder["user"].title(),
        )
        app.dependency_overrides[ce_api._get_source_control_service] = lambda: self.sc
        app.dependency_overrides[guard_api.get_iam] = lambda: nexus.iam

        async def _session():
            async with nexus_db() as session:
                yield session

        app.dependency_overrides[get_db] = _session
        self.http = TestClient(app)

    def provision(self, *args, **kwargs):  # pragma: no cover - must never run
        self.provisioned.append("provision")
        raise AssertionError("a Coder workspace was provisioned for a deck")

    def __getattr__(self, name: str):
        if name in {"start", "ensure", "ensure_runtime", "get_runtime_binding"}:
            self.provisioned.append(name)
        raise AttributeError(name)

    def as_(self, user: str) -> TestClient:
        self.holder["user"] = user
        return self.http

    def create(self, user: str, workspace: str, slug: str, title: str = "Board review"):
        return self.as_(user).post(
            "/slides/projects",
            json={"workspace_id": workspace, "title": title, "slug": slug},
        )


@pytest_asyncio.fixture
async def world(nexus_db, tmp_path):
    with code_iam() as nexus:
        async with nexus_db() as session:
            for workspace in ("ws-1", "ws-2"):
                session.add(
                    WorkspaceModel(
                        id=workspace,
                        name=workspace,
                        slug=f"team-{workspace}",
                        owner_id="owner",
                        organization_id="org-1",
                    )
                )
            await session.commit()
        yield World(nexus, nexus_db, tmp_path)


async def _default_repo(world: World, workspace: str) -> str | None:
    async with world.db() as session:
        row = (
            await session.execute(select(WorkspaceModel).where(WorkspaceModel.id == workspace))
        ).scalar_one()
        return row.coding_default_repo_id


@pytest.mark.asyncio
async def test_the_first_deck_makes_the_workspace_repo_and_another_workspace_cannot_read_it(
    world: World,
) -> None:
    created = world.create("member", "ws-1", "board-review")
    assert created.status_code == 200, created.text
    deck = created.json()
    assert deck["repo_id"] == "abi/team-ws-1"
    assert (deck["branch"], deck["deck_path"]) == (
        "slides/board-review",
        "slides/board-review/deck.json",
    )
    assert await _default_repo(world, "ws-1") == "abi/team-ws-1"
    with as_service_account("api"):
        meta = world.sc.get_file(
            repo_id="abi/team-ws-1",
            path="slides/board-review/project.json",
            ref="slides/board-review",
        )
    assert json.loads(meta.text or "")["workspace_id"] == "ws-1"

    # A member of ws-1 reads it.
    listed = world.as_("viewer").get("/slides/projects", params=WS1)
    assert [p["slug"] for p in listed.json()] == ["board-review"]

    # A member of ws-2 only: not in ws-2, refused in ws-1.
    other = world.as_("other")
    assert other.get("/slides/projects", params=WS2).json() == []
    assert other.get("/slides/projects/board-review", params=WS2).status_code == 404
    assert other.get("/slides/projects/board-review/deck", params=WS2).status_code == 404
    assert other.get("/slides/projects/board-review", params=WS1).status_code == 403
    # The repository is the workspace's in IAM: the code section does not open it
    # to another workspace, where it does not exist.
    contents = other.get(
        "/coding-environments/repo-contents",
        params={**WS2, "repo_id": "abi/team-ws-1"},
    )
    assert contents.status_code == 404, contents.text
    assert world.provisioned == []


@pytest.mark.asyncio
async def test_history_diff_and_version_work_per_deck_on_the_workspace_repo(
    world: World,
) -> None:
    assert world.create("member", "ws-1", "board-review").status_code == 200
    assert world.create("member", "ws-1", "pipeline", "Pipeline").status_code == 200
    http = world.as_("member")
    base = http.get("/slides/projects/board-review", params=WS1).json()["commit_sha"]
    saved = _save(http, "board-review", lambda d: _retitle(d, "Board review Q3"), "fix: Q3")
    assert saved.status_code == 200, saved.text
    # The other deck changes on its own branch.
    _save(http, "pipeline", lambda d: _retitle(d, "Pipeline Q3"), "fix: pipeline")

    history = http.get("/slides/projects/board-review/history", params=WS1).json()
    assert [c["message"] for c in history][:2] == [
        "fix: Q3",
        "feat(slides): create board-review from abi/default",
    ]
    assert [c["version"] for c in history][:2] == ["0.1.1", "0.1.0"]
    version = http.get("/slides/projects/board-review/version", params=WS1).json()
    assert version["version"] == "0.1.1"

    diff = http.get("/slides/projects/board-review/history/diff", params={**WS1, "base": base})
    assert diff.status_code == 200, diff.text
    files = {f["path"]: f for f in diff.json()["files"]}
    assert set(files) == {
        "slides/board-review/deck.json",
        "slides/board-review/project.json",
    }
    assert files["slides/board-review/deck.json"]["status"] == "modified"
    assert files["slides/board-review/deck.json"]["additions"] >= 1
    # The diff of deck.json, slide by slide.
    assert diff.json()["slides"] == [{"id": "s1", "change": "changed", "index": 0}]
    # A version of the deck reads as it was.
    old = http.get("/slides/projects/board-review/document", params={**WS1, "ref": base})
    assert old.json()["document"]["slides"][0]["slots"]["title"] == "Board review"
    assert world.provisioned == []


def _retitle(document: dict, title: str) -> dict:
    document["slides"][0]["slots"]["title"] = title
    return document


def _save(http: TestClient, slug: str, change, message: str, base: str | None = None):
    read = http.get(f"/slides/projects/{slug}/document", params=WS1).json()
    return http.put(
        f"/slides/projects/{slug}/document",
        json={
            **WS1,
            "document": change(read["document"]),
            "base": base or read["commit_sha"],
            "message": message,
        },
    )


@pytest.mark.asyncio
async def test_two_writes_on_the_same_base_the_second_is_refused(world: World) -> None:
    """Conditional writes (#1301 for Slides): a save names the version it starts
    from; a second save from that same version is refused with the current one,
    never merged, and nothing of it is committed."""
    assert world.create("member", "ws-1", "board-review").status_code == 200
    http = world.as_("member")
    base = http.get("/slides/projects/board-review/document", params=WS1).json()["commit_sha"]
    first = _save(http, "board-review", lambda d: _retitle(d, "First"), "fix: first", base)
    assert first.status_code == 200, first.text
    second = _save(http, "board-review", lambda d: _retitle(d, "Second"), "fix: second", base)
    assert second.status_code == 409, second.text
    assert second.json()["detail"]["base"] == first.json()["commit_sha"]
    assert second.json()["detail"]["conflict"] is True
    now = http.get("/slides/projects/board-review/document", params=WS1).json()
    assert now["document"]["slides"][0]["slots"]["title"] == "First"
    assert now["commit_sha"] == first.json()["commit_sha"]
    # Read again, then the change lands on the new version.
    third = _save(http, "board-review", lambda d: _retitle(d, "Second"), "fix: second")
    assert third.status_code == 200, third.text


@pytest.mark.asyncio
async def test_no_route_takes_raw_html_for_a_deck_on_layouts(world: World) -> None:
    """A deck on layouts is deck.json: PUT /deck refuses HTML, and no other route
    accepts HTML (document, slides, templates) since none has an html field."""
    assert world.create("member", "ws-1", "board-review").status_code == 200
    http = world.as_("member")
    html = http.get("/slides/projects/board-review/deck", params=WS1).json()["html"]
    refused = http.put(
        "/slides/projects/board-review/deck",
        json={**WS1, "html": html.replace("Board review", "<script>x</script>")},
    )
    assert refused.status_code == 409, refused.text
    assert "deck.json" in refused.json()["detail"]
    # HTML in a value is not Markdown: the write path refuses it with the report.
    smuggled = _save(
        http, "board-review", lambda d: _retitle(d, "<b onclick=x>Board</b>"), "fix: html"
    )
    assert smuggled.status_code == 422, smuggled.text
    assert smuggled.json()["detail"]["report"]["violations"][0]["rule"] == "markdown"
    # Nothing was written: the deck is as created.
    title = http.get("/slides/projects/board-review/document", params=WS1).json()
    assert title["document"]["slides"][0]["slots"]["title"] == "Board review"
    # No request body of the routes carries an html field but the refused PUT /deck.
    takes_html = {
        route.path
        for route in slides_api.router.routes
        for dependant in [getattr(route, "dependant", None)]
        if dependant is not None
        for param in dependant.body_params
        if "html" in getattr(param.field_info.annotation, "model_fields", {})
    }
    assert takes_html == {"/projects/{slug}/deck"}


@pytest.mark.asyncio
async def test_publishing_a_deck_puts_it_on_the_default_branch(world: World) -> None:
    assert world.create("member", "ws-1", "board-review").status_code == 200
    http = world.as_("member")
    published = http.post("/slides/projects/board-review/publish", json=WS1)
    assert published.status_code == 200, published.text
    with as_service_account("api"):
        on_main = world.sc.get_file(
            repo_id="abi/team-ws-1", path="slides/board-review/deck.json", ref="main"
        )
    assert json.loads(on_main.text or "")["slides"][0]["slots"]["title"] == "Board review"
    # Someone who may only read the deck cannot publish it.
    assert (
        world.as_("viewer").post("/slides/projects/board-review/publish", json=WS1).status_code
        == 403
    )


@pytest.mark.asyncio
async def test_opening_a_deck_provisions_no_coder_workspace(world: World) -> None:
    assert world.create("member", "ws-1", "board-review").status_code == 200
    http = world.as_("member")
    for path in ("", "/deck", "/slides", "/tree", "/history", "/version"):
        response = http.get(f"/slides/projects/board-review{path}", params=WS1)
        assert response.status_code == 200, (path, response.text)
    runtime = http.post("/slides/projects/board-review/runtime", params=WS1)
    assert runtime.status_code in (404, 405)
    assert world.provisioned == []
    assert not [route.path for route in slides_api.router.routes if route.path.endswith("/runtime")]


def _seed_legacy(world: World, branch: str, owner: str | None) -> None:
    """A deck of the platform repository, as Slides wrote them before #2209."""
    meta = {"title": "Old deck"} | ({"workspace_id": owner} if owner else {})
    with as_service_account("engine"):
        world.sc.ensure_repo(owner="abi", name="monorepo")
        world.sc.create_branch(repo_id="abi/monorepo", name=branch, from_ref="main")
        world.sc.upsert_files(
            repo_id="abi/monorepo",
            files=[
                FileWrite(
                    path=f"{branch}/deck.html",
                    content="<main><section class='slide'><h1>Old</h1></section></main>",
                ),
                FileWrite(path=f"{branch}/project.json", content=json.dumps(meta)),
                FileWrite(path=f"{branch}/assets/logo.svg", content="<svg/>"),
            ],
            message="feat(slides): create",
            branch=branch,
        )


@pytest.mark.asyncio
async def test_legacy_decks_are_listed_and_read_but_never_written(world: World) -> None:
    _seed_legacy(world, "slides/ws-1/old-deck", None)
    _seed_legacy(world, "slides/older", "ws-1")
    _seed_legacy(world, "slides/someone-else", "ws-2")
    http = world.as_("member")

    listed = {p["slug"]: p for p in http.get("/slides/projects", params=WS1).json()}
    assert set(listed) == {"old-deck", "older"}
    assert all(p["legacy"] and p["read_only"] for p in listed.values())
    assert listed["old-deck"]["repo_id"] == "abi/monorepo"
    # Listing made no repository for the workspace.
    assert await _default_repo(world, "ws-1") is None

    deck = http.get("/slides/projects/old-deck/deck", params=WS1)
    assert deck.status_code == 200 and "<h1>Old</h1>" in deck.json()["html"]
    outline = http.get("/slides/projects/older/slides", params=WS1).json()
    # A deck without deck.json has no outline: it is read-only, its HTML as it is.
    assert (outline["section_count"], outline["read_only"]) == (0, True)
    assert http.get("/slides/projects/older/document", params=WS1).status_code == 409
    asset = http.get("/slides/projects/old-deck/assets/logo.svg", params=WS1)
    assert asset.status_code == 200 and asset.content == b"<svg/>"
    assert http.get("/slides/projects/someone-else", params=WS1).status_code == 404

    writes = [
        http.put("/slides/projects/old-deck/deck", json={**WS1, "html": "<main></main>"}),
        http.patch("/slides/projects/old-deck", json={**WS1, "title": "Renamed"}),
        http.post("/slides/projects/old-deck/slides/insert", json={**WS1, "after_index": 0}),
        http.post(
            "/slides/projects/older/apply-template",
            json={**WS1, "template_id": "abi/default"},
        ),
    ]
    assert [w.status_code for w in writes] == [409, 409, 409, 409]
    assert "read-only" in writes[0].json()["detail"]
    # A new deck cannot take a legacy deck's slug.
    assert world.create("member", "ws-1", "old-deck").status_code == 409


class _Exporter:
    """The exports without Chromium: bytes per format, a passed parity report."""

    def __init__(self, browser, office) -> None:
        pass

    def export(self, deck, theme, fmt, *, slug, assets, layout_dirs, **_):
        from naas_abi.apps.nexus.slides.export.parity import ParityReport
        from naas_abi.apps.nexus.slides.export.service import DeckExport, ExportFormat

        report = ParityReport() if fmt is ExportFormat.PPTX else None
        return DeckExport(
            fmt,
            f"{fmt.value}:{deck['slides'][0]['slots']['title']}".encode(),
            f"{slug}.{fmt.value}",
            1,
            report,
        )


@pytest.mark.asyncio
async def test_an_export_is_made_on_the_server_and_kept_in_the_workspace_drive(
    world: World, tmp_path: Path, monkeypatch
) -> None:
    from naas_abi.apps.nexus.apps.api.app.services.files.service import FilesService
    from naas_abi.apps.nexus.apps.api.app.services.slides import drive_assets
    from naas_abi_core.services.object_storage.adapters.secondary.ObjectStorageSecondaryAdapterFS import (  # noqa: E501
        ObjectStorageSecondaryAdapterFS,
    )
    from naas_abi_core.services.object_storage.ObjectStorageService import ObjectStorageService

    files = FilesService(
        ObjectStorageService(ObjectStorageSecondaryAdapterFS(str(tmp_path / "drive")))
    )

    async def place(workspace_id: str) -> None:
        return None

    monkeypatch.setattr(drive_assets, "ensure_workspace_drive_placed", place)
    monkeypatch.setattr(slides_api, "_get_files_service", lambda request: files)
    monkeypatch.setattr(slides_api, "_object_storage", lambda request: None)
    monkeypatch.setattr(slides_api, "DeckExporter", _Exporter)
    assert world.create("member", "ws-1", "board-review").status_code == 200
    http = world.as_("member")

    made = http.post("/slides/projects/board-review/export", params={**WS1, "format": "pptx"})
    assert made.status_code == 200, made.text
    export = made.json()["export"]
    assert made.json()["status"] == "ready"
    assert (export["path"], export["version"]) == (
        "operations/slides/board-review/board-review.pptx",
        "1.0.0",
    )
    assert export["parity"]["passed"] is True
    root = tmp_path / "drive/naas_abi/workspace-drive/ws-1/operations/slides/board-review"
    assert (root / "board-review.pptx").read_bytes() == b"pptx:Board review"

    listed = http.get("/slides/projects/board-review/exports", params=WS1).json()
    assert listed["version"] == "1.0.0" and list(listed["exports"]) == ["pptx"]
    download = http.get("/slides/projects/board-review/exports/board-review.pptx", params=WS1)
    assert download.status_code == 200 and download.content == b"pptx:Board review"
    assert "attachment" in download.headers["content-disposition"]

    assert (
        http.post(
            "/slides/projects/board-review/export", params={**WS1, "format": "docx"}
        ).status_code
        == 422
    )
    # A viewer reads the exports, but makes none.
    viewer = world.as_("viewer")
    assert viewer.get("/slides/projects/board-review/exports", params=WS1).status_code == 200
    assert (
        viewer.post(
            "/slides/projects/board-review/export", params={**WS1, "format": "pdf"}
        ).status_code
        == 403
    )


def test_slides_routes_never_call_source_control_themselves() -> None:
    """The routes go through the project layer (``decks.py``, ``git_projects``)."""
    source = inspect.getsource(slides_api)
    port = {
        name
        for name, member in inspect.getmembers(SourceControlService, inspect.isfunction)
        if not name.startswith("_")
    }
    called = {
        node.func.attr
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    }
    assert called & port == set()
    assert "SourceControlService" not in source
    assert "CodingEnvironment" not in source


# --- the editor (#2207) ---------------------------------------------------------------------

STARTER = [
    {"layout": "agenda", "slots": {"title": "Agenda"}},
    {"layout": "section", "slots": {"title": "Introduction"}},
    {"layout": "one-column", "slots": {"title": "First slide", "body": "Text"}},
    {"layout": "closing", "slots": {"title": "Thank you"}},
]


@pytest.mark.asyncio
async def test_a_new_deck_starts_from_the_editors_starter_sequence(world: World) -> None:
    """The editor's New: the cover holding the title, then the starter sequence, its
    agenda in step with the section, checked and written in one commit."""
    http = world.as_("member")
    created = http.post(
        "/slides/projects",
        json={**WS1, "title": "Board review", "slug": "board-review", "slides": STARTER},
    )
    assert created.status_code == 200, created.text
    document = http.get("/slides/projects/board-review/document", params=WS1).json()["document"]
    assert [(s["id"], s["layout"]) for s in document["slides"]] == [
        ("s1", "cover"),
        ("s2", "agenda"),
        ("s3", "section"),
        ("s4", "one-column"),
        ("s5", "closing"),
    ]
    assert document["slides"][1]["slots"]["items"] == ["Introduction"]
    # A starter the checks refuse is not made: the report says why.
    refused = http.post(
        "/slides/projects",
        json={
            **WS1,
            "title": "Other",
            "slug": "other",
            "slides": [{"layout": "one-column", "slots": {"title": "No body"}}],
        },
    )
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["report"]["violations"][0]["rule"] == "required"


@pytest.mark.asyncio
async def test_the_editor_reads_its_layouts_and_previews_a_draft(world: World) -> None:
    assert world.create("member", "ws-1", "board-review").status_code == 200
    http = world.as_("member")
    gallery = http.get("/slides/projects/board-review/layouts", params=WS1)
    assert gallery.status_code == 200, gallery.text
    layouts = {row["id"]: row for row in gallery.json()["layouts"]}
    assert {"cover", "graph", "org-chart", "workflow", "profile"} <= set(layouts)
    assert layouts["graph"]["slots"]["arrangement"]["choices"] == ["hub", "chain", "grid"]
    assert layouts["cover"]["slots"]["title"]["capacity"] > 0
    # One sample slide per layout, its id the layout's: the gallery's thumbnails.
    for layout in layouts:
        assert f'data-slide-id="{layout}"' in gallery.json()["html"]

    # The editor's preview draws the empty slots, a draft is rendered unsaved.
    editing = http.get("/slides/projects/board-review/deck", params={**WS1, "editing": True})
    assert 'data-slot="subtitle"' in editing.json()["html"]
    assert "data-empty" in editing.json()["html"]
    read = http.get("/slides/projects/board-review/document", params=WS1).json()
    draft = read["document"]
    draft["slides"][0]["slots"]["subtitle"] = "Unsaved subtitle"
    preview = http.post(
        "/slides/projects/board-review/preview", json={**WS1, "document": draft}
    )
    assert preview.status_code == 200, preview.text
    assert "Unsaved subtitle" in preview.json()["html"]
    after = http.get("/slides/projects/board-review/document", params=WS1).json()
    assert after["commit_sha"] == read["commit_sha"]
    # Only someone who may edit the deck renders drafts.
    assert (
        world.as_("viewer")
        .post("/slides/projects/board-review/preview", json={**WS1, "document": draft})
        .status_code
        == 403
    )


@pytest.mark.asyncio
async def test_changing_a_slides_layout_previews_then_applies_the_mapping(world: World) -> None:
    http = world.as_("member")
    assert (
        http.post(
            "/slides/projects",
            json={**WS1, "title": "Board review", "slug": "board-review", "slides": STARTER},
        ).status_code
        == 200
    )
    ask = {**WS1, "index": 3, "layout": "two-columns"}
    preview = http.post(
        "/slides/projects/board-review/slides/change-layout", json={**ask, "preview": True}
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["change"] == {"moved": {"body": "left"}, "dropped": []}
    before = http.get("/slides/projects/board-review/document", params=WS1).json()
    assert before["document"]["slides"][3]["layout"] == "one-column"

    applied = http.post("/slides/projects/board-review/slides/change-layout", json=ask)
    assert applied.status_code == 422, applied.text  # a two-columns slide needs its right
    assert applied.json()["detail"]["report"]["violations"][0]["slot"] == "right"

    title = http.post(
        "/slides/projects/board-review/slides/change-layout",
        json={**WS1, "index": 3, "layout": "title-subtitle"},
    )
    assert title.status_code == 200, title.text
    body = title.json()
    assert body["change"] == {"moved": {}, "dropped": ["body"]}
    assert body["document"]["slides"][3] == {
        "id": "s4",
        "layout": "title-subtitle",
        "slots": {"title": "First slide"},
    }
    assert body["commit_sha"] != before["commit_sha"]
    assert body["section_index"] == 3


@pytest.mark.asyncio
async def test_a_structure_action_answers_the_saved_document(world: World) -> None:
    assert world.create("member", "ws-1", "board-review").status_code == 200
    http = world.as_("member")
    inserted = http.post(
        "/slides/projects/board-review/slides/insert",
        json={**WS1, "after_index": 0, "layout": "section", "title": "Results"},
    )
    assert inserted.status_code == 200, inserted.text
    body = inserted.json()
    assert [s["layout"] for s in body["document"]["slides"]] == ["cover", "section"]
    read = http.get("/slides/projects/board-review/document", params=WS1).json()
    assert read["commit_sha"] == body["commit_sha"]


@pytest.mark.asyncio
async def test_a_picture_is_uploaded_into_the_decks_drive_folder(
    world: World, tmp_path, monkeypatch
) -> None:
    from naas_abi.apps.nexus.apps.api.app.services.files.service import FilesService
    from naas_abi.apps.nexus.apps.api.app.services.slides import drive_assets
    from naas_abi_core.services.object_storage.adapters.secondary.ObjectStorageSecondaryAdapterFS import (  # noqa: E501
        ObjectStorageSecondaryAdapterFS,
    )
    from naas_abi_core.services.object_storage.ObjectStorageService import (
        ObjectStorageService,
    )

    files = FilesService(ObjectStorageService(ObjectStorageSecondaryAdapterFS(str(tmp_path / "s3"))))

    async def place(workspace_id: str) -> None:
        del workspace_id

    monkeypatch.setattr(drive_assets, "ensure_workspace_drive_placed", place)
    monkeypatch.setattr(slides_api, "_get_files_service", lambda request: files)
    assert world.create("member", "ws-1", "board-review").status_code == 200
    http = world.as_("member")
    uploaded = http.post(
        "/slides/projects/board-review/assets",
        data=WS1,
        files={"file": ("Team photo (1).PNG", b"\x89PNG\r\n\x1a\n-image-", "image/png")},
    )
    assert uploaded.status_code == 200, uploaded.text
    assert uploaded.json()["path"] == "operations/slides/board-review/assets/Team-photo-1.png"
    tree = http.get("/slides/projects/board-review/tree", params=WS1).json()
    assert [a["name"] for a in tree["assets"]] == ["Team-photo-1.png"]
    # Not a picture: refused.
    text = http.post(
        "/slides/projects/board-review/assets",
        data=WS1,
        files={"file": ("notes.txt", b"hello", "text/plain")},
    )
    assert text.status_code == 422, text.text


@pytest.mark.asyncio
@pytest.mark.parametrize("change", [{"title": "Renamed"}, {"archived": True}])
async def test_a_rename_or_archive_on_a_deck_that_moved_is_refused(
    world: World, monkeypatch: pytest.MonkeyPatch, change: dict
) -> None:
    """``project.json`` is written on the head the route read, as ``deck.json`` is: a
    write of other metadata that landed in between (``apply-template``'s theme) is
    never overwritten; the route answers 409 and the client reads again."""
    from naas_abi.apps.nexus.apps.api.app.services.git_projects.port import ProjectAuthor

    assert world.create("member", "ws-1", "board-review").status_code == 200
    http = world.as_("member")
    read = slides_api._deck
    seen = {}

    async def racing(request, db, workspace_id, slug):
        decks, deck = await read(request, db, workspace_id, slug)
        other = decks.get(slug)
        decks.commit(
            other,
            writes={},
            meta={**other.meta, "theme": "contrast"},
            message="chore(slides): another write",
            author=ProjectAuthor(user_id="owner", name="Owner", email="owner@example.com"),
        )
        seen["decks"] = decks
        return decks, deck

    monkeypatch.setattr(slides_api, "_deck", racing)
    answer = http.patch("/slides/projects/board-review", json={**WS1, **change})
    assert answer.status_code == 409, answer.text
    assert answer.json()["detail"]["conflict"] is True
    meta = seen["decks"].get("board-review").meta
    assert meta["theme"] == "contrast"
    assert (meta["title"], meta["archived"]) == ("Board review", False)

    monkeypatch.undo()  # read again: the change lands, the other write kept
    again = http.patch("/slides/projects/board-review", json={**WS1, **change})
    assert again.status_code == 200, again.text
    meta = seen["decks"].get("board-review").meta
    assert meta["theme"] == "contrast"
    assert {k: meta[k] for k in change} == change
