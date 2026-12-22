"""Unit tests for Slides helpers (no live Forgejo)."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
    User,
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.core.config import SlidesTemplateSourceConfig
from naas_abi.apps.nexus.apps.api.app.core.database import get_db
from naas_abi.apps.nexus.apps.api.app.services.slides.adapters.primary import (
    slides__primary_adapter__FastAPI as slides_api,
)
from naas_abi.apps.nexus.apps.api.app.services.slides.adapters.primary.slides__primary_adapter__FastAPI import (
    _discover_seed_ids,
    _friendly_git_detail,
    _is_git_write_race,
    _list_seed_template_records,
    _load_seed_html,
    _parse_slide_outline,
    _parse_template_assets,
    _slugify,
    _source_control_http_error,
)
from naas_abi_core.services.object_storage.adapters.secondary.ObjectStorageSecondaryAdapterFS import (
    ObjectStorageSecondaryAdapterFS,
)
from naas_abi_core.services.object_storage.ObjectStorageService import (
    ObjectStorageService,
)
from naas_abi_core.services.source_control.adapters.secondary.InMemoryAdapter import (
    InMemoryAdapter,
)
from naas_abi_core.services.source_control.SourceControlPorts import RepoNotFoundError
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)
from pydantic import ValidationError

pytestmark = pytest.mark.usefixtures("engine_iam")


@pytest.fixture(autouse=True)
def _workspaces(team):
    """``user-1`` owns the workspaces these tests use; ``team`` holds the roles."""
    for workspace in ("ws-1", "ws-test"):
        scope = team.workspace("org-1", workspace)
        team.grant("user-1", "owner", scope)
    return team


def test_slugify_and_paths() -> None:
    assert _slugify("Q3 Business Review!") == "q3-business-review"


def test_parse_slide_outline_reads_eyebrow_and_h1() -> None:
    html = """
    <main class="deck">
      <section id="slide-cover" class="slide cover">
        <div class="eyebrow">Confidential</div>
        <h1>Presentation Title</h1>
      </section>
      <section class="slide section-divider">
        <div class="divider-eyebrow">Section 01</div>
        <div class="divider-title">Context</div>
      </section>
    </main>
    """
    slides = _parse_slide_outline(html)
    assert len(slides) == 2
    assert slides[0]["id"] == "slide-cover"
    assert slides[0]["eyebrow"] == "Confidential"
    assert slides[0]["title"] == "Presentation Title"
    assert slides[1]["eyebrow"] == "Section 01"
    assert slides[1]["title"] == "Context"
    assets = _parse_template_assets(
        'const IMG = {\n  hero: "data:image/svg+xml,x",\n  logo: "data:image/svg+xml,y",\n};'
    )
    assert [a["name"] for a in assets] == ["hero", "logo"]


def test_seed_template_includes_build_pptx() -> None:
    html = _load_seed_html("minimal-light-v1")
    assert "function buildPptx" in html
    assert "PptxGenJS" in html or "pptxgen" in html.lower()
    assert "data:image/" in html
    assert "NEXUS_SLIDES_PPTX_FROM_DOM_V1" in html
    assert 'querySelectorAll("main.deck > section.slide' in html
    assert '[["1","Context"],["2","Approach"]' not in html


def test_seed_catalog_lists_all_templates() -> None:
    ids = _discover_seed_ids()
    assert "abi/pitch-dark-v1" in ids
    assert "abi/minimal-light-v1" in ids
    assert "abi/executive-v1" in ids
    assert len(ids) == 3
    assert ids[0] == "abi/minimal-light-v1"
    records = _list_seed_template_records()
    by_id = {r["id"]: r for r in records}
    assert by_id["abi/minimal-light-v1"]["name"] == "Minimal Light"
    assert by_id["abi/pitch-dark-v1"]["preview_bg"].startswith("#")
    light_slides = by_id["abi/minimal-light-v1"]["slides"]
    titles = [s["title"] for s in light_slides]
    assert "Presentation Title" in titles
    assert "What we will cover" in titles
    assert any(s.get("eyebrow") == "Agenda" for s in light_slides)
    assert by_id["abi/minimal-light-v1"]["assets"]
    for tid in ("pitch-dark-v1", "minimal-light-v1", "executive-v1"):
        # Bare, as a project.json written before namespaces would have it.
        html = _load_seed_html(tid)
        assert "function buildPptx" in html
        assert "NEXUS_SLIDES_PPTX_FROM_DOM_V1" in html
        assert 'class="deck"' in html
        assert 'class="slide' in html
        assert "deck-menubar" in html
        assert _load_seed_html(f"abi/{tid}") == html


def _write_template_dir(directory: Path, stem: str, name: str) -> Path:
    """One seed deck plus its catalog row, the shape a source must satisfy."""
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "catalog.json").write_text(
        json.dumps({"templates": [{"id": stem, "name": name}]}),
        encoding="utf-8",
    )
    (directory / f"{stem}.html").write_text(
        f'<main class="deck"><section class="slide"><h1>{name}</h1></section></main>',
        encoding="utf-8",
    )
    return directory


def _configure_sources(monkeypatch, *sources: tuple[str, Path]) -> None:
    monkeypatch.setattr(
        slides_api.settings,
        "slides_template_sources",
        [
            SlidesTemplateSourceConfig(namespace=namespace, path=str(path))
            for namespace, path in sources
        ],
        raising=False,
    )


def test_templates_need_no_configured_source(monkeypatch) -> None:
    """The zero-config install is the one that must not break.

    ABI ships its own seeds. An install that configures nothing still has to
    serve a full picker, or New Presentation opens onto an empty menu.
    """
    _configure_sources(monkeypatch)

    ids = _discover_seed_ids()

    assert ids == ["abi/minimal-light-v1", "abi/pitch-dark-v1", "abi/executive-v1"]
    assert {row["source"] for row in _list_seed_template_records()} == {"abi"}
    assert "function buildPptx" in _load_seed_html("abi/minimal-light-v1")


def test_a_configured_source_adds_its_own_namespace(tmp_path, monkeypatch) -> None:
    """A source names itself, so ABI never spells a consumer's name."""
    directory = _write_template_dir(tmp_path / "acme", "tenant-only-v1", "Tenant Only")
    _configure_sources(monkeypatch, ("acme", directory))

    ids = _discover_seed_ids()

    assert "abi/minimal-light-v1" in ids
    assert "acme/tenant-only-v1" in ids
    assert "acme/minimal-light-v1" not in ids
    assert "Tenant Only" in _load_seed_html("acme/tenant-only-v1")
    row = next(r for r in _list_seed_template_records() if r["source"] == "acme")
    assert row["id"] == "acme/tenant-only-v1"
    assert row["name"] == "Tenant Only"
    assert row["origin"] == str(directory)


def test_configured_sources_do_not_leak_into_each_other(tmp_path, monkeypatch) -> None:
    """Two sources may ship the same stem. The namespace is what separates them."""
    _configure_sources(
        monkeypatch,
        ("acme", _write_template_dir(tmp_path / "a", "house-style-v1", "Acme House")),
        ("globex", _write_template_dir(tmp_path / "g", "house-style-v1", "Globex House")),
    )

    ids = _discover_seed_ids()

    assert "acme/house-style-v1" in ids
    assert "globex/house-style-v1" in ids
    assert "Acme House" in _load_seed_html("acme/house-style-v1")
    assert "Globex House" in _load_seed_html("globex/house-style-v1")
    with pytest.raises(HTTPException) as caught:
        _load_seed_html("abi/house-style-v1")
    assert caught.value.status_code == 404


def test_an_unknown_namespace_is_a_miss_not_a_syntax_error(monkeypatch) -> None:
    """Which namespaces exist is configuration, so the grammar cannot judge it."""
    _configure_sources(monkeypatch)

    with pytest.raises(HTTPException) as caught:
        _load_seed_html("nobody/minimal-light-v1")

    assert caught.value.status_code == 404


@pytest.mark.parametrize("namespace", ["abi", "ABI", "with space", "", "under_score"])
def test_a_source_namespace_is_refused_at_config_time(namespace: str) -> None:
    """Fail the boot, not the picker.

    ``abi`` is ABI's own namespace, and a source claiming it would shadow the
    seeds every install depends on. A namespace that is not a kebab slug cannot
    round-trip through a template id. Both are typos in config.yaml, so they
    belong to the boot, where the message names the field.
    """
    with pytest.raises(ValidationError):
        SlidesTemplateSourceConfig(namespace=namespace, path="seeds/templates")


def test_a_missing_source_directory_does_not_hide_the_abi_seeds(tmp_path, monkeypatch) -> None:
    """A stale path in config.yaml must degrade to ABI's seeds, not to nothing."""
    _configure_sources(monkeypatch, ("acme", tmp_path / "does-not-exist"))

    ids = _discover_seed_ids()

    assert "abi/minimal-light-v1" in ids
    assert not [tid for tid in ids if tid.startswith("acme/")]


def test_friendly_git_detail_rewrites_raw_repo_id() -> None:
    err = RepoNotFoundError("abi/monorepo")
    detail = _friendly_git_detail(err)
    assert "abi/monorepo" in detail
    assert "missing" in detail.lower()
    http = _source_control_http_error(err)
    assert http.status_code == 503
    assert "Forgejo is not configured" in str(http.detail)


def test_source_control_http_error_unreachable() -> None:
    http = _source_control_http_error(OSError("Connection refused"))
    assert http.status_code == 503
    assert "not reachable" in str(http.detail).lower()


def _slides_client(
    monkeypatch,
    source_control: SourceControlService,
    user_id: str = "user-1",
    *,
    drive: Path | None = None,
) -> TestClient:
    """The Slides routes on ``source_control``; ``drive`` holds the object storage
    of the workspace drive (a deck's images)."""
    app = FastAPI()
    app.state.source_control = source_control
    if drive is not None:
        app.state.object_storage = ObjectStorageService(ObjectStorageSecondaryAdapterFS(str(drive)))
    app.include_router(slides_api.router, prefix="/slides")
    app.dependency_overrides[get_current_user_required] = lambda: User.model_construct(
        id=user_id, email="admin@example.com", name="Test Admin"
    )

    async def _fake_db():
        yield None

    app.dependency_overrides[get_db] = _fake_db
    return TestClient(app)


def test_list_and_create_projects_seed_in_memory_repo(monkeypatch) -> None:
    sc = SourceControlService(InMemoryAdapter())
    client = _slides_client(monkeypatch, sc)
    listed = client.get("/slides/projects", params={"workspace_id": "ws-test"})
    assert listed.status_code == 200, listed.text
    assert listed.json() == []
    created = client.post(
        "/slides/projects",
        json={
            "workspace_id": "ws-test",
            "title": "Untitled presentation",
            "slug": "untitled-local",
            "template_id": "minimal-light-v1",
        },
    )
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["slug"] == "untitled-local"
    assert body["deck_path"] == "slides/untitled-local/deck.html"
    assert body["branch"] == "slides/untitled-local"
    assert body["repo_id"] == "abi/ws-test"
    assert (body["legacy"], body["read_only"]) == (False, False)
    assert body["archived"] is False
    listed2 = client.get("/slides/projects", params={"workspace_id": "ws-test"})
    assert listed2.status_code == 200, listed2.text
    assert "untitled-local" in [p["slug"] for p in listed2.json()]
    templates = client.get("/slides/templates", params={"workspace_id": "ws-test"})
    assert templates.status_code == 200, templates.text
    catalog = templates.json()
    assert {t["id"] for t in catalog} >= {
        "abi/minimal-light-v1",
        "abi/pitch-dark-v1",
        "abi/executive-v1",
    }
    assert all(t["source"] == "abi" for t in catalog)
    light = next(t for t in catalog if t["id"] == "abi/minimal-light-v1")
    assert light["name"] == "Minimal Light"
    assert any(s["title"] == "What we will cover" for s in light["slides"])
    applied = client.post(
        "/slides/projects/untitled-local/apply-template",
        json={"workspace_id": "ws-test", "template_id": "pitch-dark-v1"},
    )
    assert applied.status_code == 200, applied.text
    deck = client.get(
        "/slides/projects/untitled-local/deck",
        params={"workspace_id": "ws-test"},
    )
    assert deck.status_code == 200, deck.text
    html = deck.json()["html"]
    assert 'content="pitch-dark-v1"' in html
    proj = client.get(
        "/slides/projects/untitled-local",
        params={"workspace_id": "ws-test"},
    )
    assert proj.status_code == 200, proj.text
    assert proj.json()["template_id"] == "pitch-dark-v1"
    namespaced = client.post(
        "/slides/projects",
        json={
            "workspace_id": "ws-test",
            "title": "Namespaced seed",
            "slug": "namespaced-seed",
            "template_id": "abi/executive-v1",
        },
    )
    assert namespaced.status_code == 200, namespaced.text
    assert namespaced.json()["template_id"] == "abi/executive-v1"


def test_patch_project_renames_and_archives_without_changing_slug(monkeypatch) -> None:
    sc = SourceControlService(InMemoryAdapter())
    client = _slides_client(monkeypatch, sc)
    created = client.post(
        "/slides/projects",
        json={
            "workspace_id": "ws-test",
            "title": "Untitled presentation",
            "slug": "untitled-patch",
            "template_id": "minimal-light-v1",
        },
    )
    assert created.status_code == 200, created.text
    slug = created.json()["slug"]
    assert slug == "untitled-patch"

    empty = client.patch(
        f"/slides/projects/{slug}",
        json={"workspace_id": "ws-test"},
    )
    assert empty.status_code == 422

    renamed = client.patch(
        f"/slides/projects/{slug}",
        json={"workspace_id": "ws-test", "title": "Board update"},
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["slug"] == slug
    assert renamed.json()["title"] == "Board update"
    assert renamed.json()["archived"] is False
    assert renamed.json()["deck_path"] == "slides/untitled-patch/deck.html"

    archived = client.patch(
        f"/slides/projects/{slug}",
        json={"workspace_id": "ws-test", "archived": True},
    )
    assert archived.status_code == 200, archived.text
    assert archived.json()["archived"] is True
    assert archived.json()["slug"] == slug
    assert archived.json()["title"] == "Board update"

    listed = client.get("/slides/projects", params={"workspace_id": "ws-test"})
    assert listed.status_code == 200, listed.text
    row = next(p for p in listed.json() if p["slug"] == slug)
    assert row["archived"] is True
    assert row["title"] == "Board update"

    restored = client.patch(
        f"/slides/projects/{slug}",
        json={"workspace_id": "ws-test", "archived": False},
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["archived"] is False
    assert restored.json()["slug"] == slug

    missing = client.patch(
        "/slides/projects/no-such-deck",
        json={"workspace_id": "ws-test", "title": "Nope"},
    )
    assert missing.status_code == 404


def test_friendly_git_detail_hides_pushrejected_dump() -> None:
    raw = (
        "Forgejo API request failed (500): PushRejected ... "
        "cannot lock ref 'refs/heads/slides/demo-deck': "
        "is at 4c232bab... but expected e621205..."
    )
    assert _is_git_write_race(raw) is True
    assert _friendly_git_detail(Exception(raw)) == (
        "Git write raced on the deck branch; retrying is safe"
    )


_TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def _write_folder_template(directory: Path, stem: str, name: str) -> Path:
    """Catalog folder: ``{stem}/{stem}.html`` plus ``{stem}/assets/hero.png``."""
    folder = directory / stem
    assets = folder / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    (directory / "catalog.json").write_text(
        json.dumps({"templates": [{"id": stem, "name": name}]}),
        encoding="utf-8",
    )
    (folder / f"{stem}.html").write_text(
        f'<!doctype html><html><body><img src="assets/hero.png" alt="{name}"></body></html>',
        encoding="utf-8",
    )
    (assets / "hero.png").write_bytes(_TINY_PNG)
    return directory


def test_create_and_apply_template_copies_catalog_assets(tmp_path, monkeypatch) -> None:
    source_dir = _write_folder_template(tmp_path / "office", "pixel-v1", "Pixel")
    _configure_sources(monkeypatch, ("office", source_dir))

    sc = SourceControlService(InMemoryAdapter())
    client = _slides_client(monkeypatch, sc, drive=tmp_path / "drive")
    created = client.post(
        "/slides/projects",
        json={
            "workspace_id": "ws-test",
            "title": "Pixel deck",
            "slug": "pixel-deck",
            "template_id": "office/pixel-v1",
        },
    )
    assert created.status_code == 200, created.text
    deck = client.get(
        "/slides/projects/pixel-deck/deck",
        params={"workspace_id": "ws-test"},
    )
    assert deck.status_code == 200, deck.text
    html = deck.json()["html"]
    assert "data:image/" not in html
    assert 'src="assets/hero.png"' in html

    commits = sc.list_commits(repo_id="abi/ws-test", ref="slides/pixel-deck", limit=20)
    seed_commits = [c for c in commits if "feat(slides): create" in c.message]
    assert len(seed_commits) == 1
    # Images go to the workspace drive, never into git.
    in_git = sc.list_contents(repo_id="abi/ws-test", path="slides/pixel-deck")
    assert "slides/pixel-deck/deck.html" in {e.path for e in in_git}
    assert not [e.path for e in in_git if "hero" in e.path]
    stored = tmp_path / "drive" / "naas_abi" / "workspace-drive" / "ws-test"
    assert (stored / "operations" / "slides" / "pixel-deck" / "assets" / "hero.png").is_file()

    asset = client.get(
        "/slides/projects/pixel-deck/assets/hero.png",
        params={"workspace_id": "ws-test"},
    )
    assert asset.status_code == 200, asset.text
    assert asset.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert "image/png" in (asset.headers.get("content-type") or "")

    traversal = client.get(
        "/slides/projects/pixel-deck/assets/..png",
        params={"workspace_id": "ws-test"},
    )
    assert traversal.status_code == 422

    tree = client.get(
        "/slides/projects/pixel-deck/tree",
        params={"workspace_id": "ws-test"},
    )
    assert tree.status_code == 200, tree.text
    body = tree.json()
    assert body["embedded_images"] == 0
    assert "copied from the catalog" in (body.get("assets_note") or "")

    applied = client.post(
        "/slides/projects/pixel-deck/apply-template",
        json={"workspace_id": "ws-test", "template_id": "office/pixel-v1"},
    )
    assert applied.status_code == 200, applied.text
    assert "data:image/" not in applied.json()["html"]
    again = client.get(
        "/slides/projects/pixel-deck/assets/hero.png",
        params={"workspace_id": "ws-test"},
    )
    assert again.status_code == 200
    assert again.content[:8] == b"\x89PNG\r\n\x1a\n"
    apply_commits = [
        c
        for c in sc.list_commits(repo_id="abi/ws-test", ref="slides/pixel-deck", limit=20)
        if c.message.startswith("feat(slides): apply template")
    ]
    assert len(apply_commits) == 1


def test_load_seed_html_reads_folder_template(tmp_path, monkeypatch) -> None:
    source_dir = _write_folder_template(tmp_path / "acme", "folder-deck-v1", "Folder")
    _configure_sources(monkeypatch, ("acme", source_dir))
    html = _load_seed_html("acme/folder-deck-v1")
    assert 'src="assets/hero.png"' in html
    assert "acme/folder-deck-v1" in _discover_seed_ids()


def test_slide_mutations_insert_delete_duplicate_reorder(monkeypatch) -> None:
    sc = SourceControlService(InMemoryAdapter())
    client = _slides_client(monkeypatch, sc)
    created = client.post(
        "/slides/projects",
        json={
            "workspace_id": "ws-test",
            "title": "Mutation deck",
            "slug": "mutation-deck",
            "template_id": "minimal-light-v1",
        },
    )
    assert created.status_code == 200, created.text
    listed = client.get(
        "/slides/projects/mutation-deck/slides",
        params={"workspace_id": "ws-test"},
    )
    assert listed.status_code == 200, listed.text
    start = listed.json()
    assert start["ok"] is True
    assert start["section_count"] >= 2
    n = start["section_count"]

    inserted = client.post(
        "/slides/projects/mutation-deck/slides/insert",
        json={
            "workspace_id": "ws-test",
            "after_index": 0,
            "layout": "content",
            "title": "Risks",
        },
    )
    assert inserted.status_code == 200, inserted.text
    body = inserted.json()
    assert body["ok"] is True
    assert body["section_index"] == 1
    assert body["section_count"] == n + 1
    assert "Risks" in (body.get("html") or "")
    assert any(s.get("title") == "Risks" for s in body["slides"])

    duplicated = client.post(
        "/slides/projects/mutation-deck/slides/duplicate",
        json={"workspace_id": "ws-test", "index": 1},
    )
    assert duplicated.status_code == 200, duplicated.text
    assert duplicated.json()["section_count"] == n + 2
    assert duplicated.json()["section_index"] == 2

    reordered = client.post(
        "/slides/projects/mutation-deck/slides/reorder",
        json={"workspace_id": "ws-test", "from_index": 1, "to_index": 2},
    )
    assert reordered.status_code == 200, reordered.text
    assert reordered.json()["section_index"] == 2

    deleted = client.post(
        "/slides/projects/mutation-deck/slides/delete",
        json={"workspace_id": "ws-test", "index": 2},
    )
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["section_count"] == n + 1

    deck = client.get(
        "/slides/projects/mutation-deck/deck",
        params={"workspace_id": "ws-test"},
    )
    assert deck.status_code == 200
    assert "Risks" in deck.json()["html"]


def test_delete_last_slide_is_refused(monkeypatch) -> None:
    sc = SourceControlService(InMemoryAdapter())
    client = _slides_client(monkeypatch, sc)
    created = client.post(
        "/slides/projects",
        json={
            "workspace_id": "ws-test",
            "title": "One slide",
            "slug": "one-slide-deck",
            "template_id": "minimal-light-v1",
        },
    )
    assert created.status_code == 200, created.text
    listed = client.get(
        "/slides/projects/one-slide-deck/slides",
        params={"workspace_id": "ws-test"},
    )
    count = listed.json()["section_count"]
    for index in range(count - 1, 0, -1):
        gone = client.post(
            "/slides/projects/one-slide-deck/slides/delete",
            json={"workspace_id": "ws-test", "index": index},
        )
        assert gone.status_code == 200, gone.text
    last = client.post(
        "/slides/projects/one-slide-deck/slides/delete",
        json={"workspace_id": "ws-test", "index": 0},
    )
    assert last.status_code == 409
    assert "last slide" in last.json()["detail"].lower()


def test_history_uses_conventional_commits_and_diff_resolves_head(monkeypatch) -> None:
    sc = SourceControlService(InMemoryAdapter())
    client = _slides_client(monkeypatch, sc)
    created = client.post(
        "/slides/projects",
        json={
            "workspace_id": "ws-test",
            "title": "Diff deck",
            "slug": "diff-deck",
            "template_id": "minimal-light-v1",
        },
    )
    assert created.status_code == 200, created.text
    base_sha = created.json()["commit_sha"]
    assert base_sha

    history = client.get("/slides/projects/diff-deck/history", params={"workspace_id": "ws-test"})
    assert history.status_code == 200, history.text
    assert history.json()[0]["message"].startswith("feat(slides): create")

    deck = client.get("/slides/projects/diff-deck/deck", params={"workspace_id": "ws-test"})
    assert deck.status_code == 200, deck.text
    saved = client.put(
        "/slides/projects/diff-deck/deck",
        json={
            "workspace_id": "ws-test",
            "html": deck.json()["html"],
            "message": "made a copy tweak",
        },
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["commit_sha"] != base_sha

    history2 = client.get("/slides/projects/diff-deck/history", params={"workspace_id": "ws-test"})
    # A free-text message with no Conventional Commits type is bucketed as
    # `chore(slides): ...` rather than saved as raw free text, in one commit
    # with the deck's touched project.json.
    commits2 = history2.json()
    messages = [c["message"] for c in commits2]
    assert "chore(slides): made a copy tweak" in messages
    head_sha = commits2[0]["sha"]
    assert head_sha != base_sha

    # `head` omitted resolves to the branch tip InMemoryAdapter just committed.
    diff = client.get(
        "/slides/projects/diff-deck/history/diff",
        params={"workspace_id": "ws-test", "base": base_sha},
    )
    assert diff.status_code == 200, diff.text
    body = diff.json()
    assert body["base"] == base_sha
    assert body["head"] == head_sha
    # InMemoryAdapter.get_diff is a stub (no per-commit tree snapshots), so it
    # always reports no changed files. Only Forgejo/LocalGitAdapter compute a
    # real diff; this asserts today's stub behavior, not the intended one.
    assert body["files"] == []

    missing = client.get(
        "/slides/projects/does-not-exist/history/diff",
        params={"workspace_id": "ws-test", "base": base_sha},
    )
    assert missing.status_code == 404


def test_deck_version_bumps_from_conventional_commit_history(monkeypatch) -> None:
    sc = SourceControlService(InMemoryAdapter())
    client = _slides_client(monkeypatch, sc)
    created = client.post(
        "/slides/projects",
        json={
            "workspace_id": "ws-test",
            "title": "Version deck",
            "slug": "version-deck",
            "template_id": "minimal-light-v1",
        },
    )
    assert created.status_code == 200, created.text

    version = client.get(
        "/slides/projects/version-deck/version", params={"workspace_id": "ws-test"}
    )
    assert version.status_code == 200, version.text
    # Seed commit is `feat(slides): create ...` -> one minor bump.
    assert version.json() == {"version": "0.1.0", "commit_count": 1}

    deck = client.get("/slides/projects/version-deck/deck", params={"workspace_id": "ws-test"})
    assert deck.status_code == 200, deck.text
    saved = client.put(
        "/slides/projects/version-deck/deck",
        json={
            "workspace_id": "ws-test",
            "html": deck.json()["html"],
            "message": "fix(deck): correct typo",
        },
    )
    assert saved.status_code == 200, saved.text

    version2 = client.get(
        "/slides/projects/version-deck/version", params={"workspace_id": "ws-test"}
    )
    # `fix` bumps patch only. A save is one commit: the deck and its
    # project.json together.
    assert version2.json()["version"] == "0.1.1"
    assert version2.json()["commit_count"] == 2

    inserted = client.post(
        "/slides/projects/version-deck/slides/insert",
        json={"workspace_id": "ws-test", "after_index": -1},
    )
    assert inserted.status_code == 200, inserted.text

    version3 = client.get(
        "/slides/projects/version-deck/version", params={"workspace_id": "ws-test"}
    )
    # `feat(slides): insert slide ...` resets patch and bumps minor.
    assert version3.json()["version"] == "0.2.0"

    missing = client.get(
        "/slides/projects/does-not-exist/version", params={"workspace_id": "ws-test"}
    )
    assert missing.status_code == 404


def test_history_tracks_version_per_commit(monkeypatch) -> None:
    sc = SourceControlService(InMemoryAdapter())
    client = _slides_client(monkeypatch, sc)
    created = client.post(
        "/slides/projects",
        json={
            "workspace_id": "ws-test",
            "title": "History version deck",
            "slug": "history-version-deck",
            "template_id": "minimal-light-v1",
        },
    )
    assert created.status_code == 200, created.text

    deck = client.get(
        "/slides/projects/history-version-deck/deck", params={"workspace_id": "ws-test"}
    )
    assert deck.status_code == 200, deck.text
    saved = client.put(
        "/slides/projects/history-version-deck/deck",
        json={
            "workspace_id": "ws-test",
            "html": deck.json()["html"],
            "message": "fix(deck): correct typo",
        },
    )
    assert saved.status_code == 200, saved.text

    inserted = client.post(
        "/slides/projects/history-version-deck/slides/insert",
        json={"workspace_id": "ws-test", "after_index": -1},
    )
    assert inserted.status_code == 200, inserted.text

    version = client.get(
        "/slides/projects/history-version-deck/version", params={"workspace_id": "ws-test"}
    )
    assert version.status_code == 200, version.text
    assert version.json()["version"] == "0.2.0"

    history = client.get(
        "/slides/projects/history-version-deck/history", params={"workspace_id": "ws-test"}
    )
    assert history.status_code == 200, history.text
    commits = history.json()
    assert len(commits) >= 2

    # The branch tip's tracked version matches the deck's current version.
    assert commits[0]["version"] == "0.2.0"

    # The oldest (seed) commit tracks the version as of its own point in
    # history, not the deck's current version.
    seed = commits[-1]
    assert seed["message"].startswith("feat(slides): create")
    assert seed["version"] == "0.1.0"


def test_semver_from_commits_ignores_unrecognized_and_non_bumping_types() -> None:
    from naas_abi.apps.nexus.apps.api.app.services.slides.adapters.primary import (
        slides__primary_adapter__FastAPI as slides_module,
    )
    from naas_abi_core.services.source_control.SourceControlPorts import Commit

    # Oldest first for readability; the function itself expects newest-first
    # (it reverses), so build newest-first here to match the real contract.
    oldest_to_newest = [
        Commit(sha="1", message="Free-form message before the convention", author="a"),
        Commit(sha="2", message="feat(slides): create x", author="a"),
        Commit(sha="3", message="style(slides): reorder slides", author="a"),
        Commit(sha="4", message="fix(slides): replace text", author="a"),
        Commit(sha="5", message="feat(slides)!: breaking layout change", author="a"),
        Commit(sha="6", message="fix(slides): another fix", author="a"),
    ]
    newest_first = list(reversed(oldest_to_newest))
    assert slides_module._semver_from_commits(newest_first) == "0.2.1"


def test_versions_from_commits_tracks_running_total_per_commit() -> None:
    from naas_abi.apps.nexus.apps.api.app.services.slides.adapters.primary import (
        slides__primary_adapter__FastAPI as slides_module,
    )
    from naas_abi_core.services.source_control.SourceControlPorts import Commit

    oldest_to_newest = [
        Commit(sha="1", message="Free-form message before the convention", author="a"),
        Commit(sha="2", message="feat(slides): create x", author="a"),
        Commit(sha="3", message="style(slides): reorder slides", author="a"),
        Commit(sha="4", message="fix(slides): replace text", author="a"),
        Commit(sha="5", message="feat(slides)!: breaking layout change", author="a"),
        Commit(sha="6", message="fix(slides): another fix", author="a"),
    ]
    newest_first = list(reversed(oldest_to_newest))
    versions = slides_module._versions_from_commits(newest_first)
    assert versions == {
        # A commit predating the convention carries the running baseline
        # forward (0.0.0 here, nothing bumped it yet) rather than being
        # dropped from the map.
        "1": "0.0.0",
        "2": "0.1.0",
        # A non-bumping type (style) repeats the prior commit's version.
        "3": "0.1.0",
        "4": "0.1.1",
        "5": "0.2.0",
        "6": "0.2.1",
    }


def test_a_decks_changes_are_the_workspaces_activity(monkeypatch, workspace_activity) -> None:
    client = _slides_client(monkeypatch, SourceControlService(InMemoryAdapter()))
    created = client.post(
        "/slides/projects",
        json={
            "workspace_id": "ws-test",
            "title": "Board deck",
            "slug": "board-deck",
            "template_id": "minimal-light-v1",
        },
    )
    assert created.status_code == 200, created.text
    inserted = client.post(
        "/slides/projects/board-deck/slides/insert",
        json={"workspace_id": "ws-test", "after_index": 0, "layout": "content", "title": "Risks"},
    )
    assert inserted.status_code == 200, inserted.text
    assert workspace_activity.entries[-1].summary == "Edited its slides"
    archived = client.patch(
        "/slides/projects/board-deck", json={"workspace_id": "ws-test", "archived": True}
    )
    assert archived.status_code == 200, archived.text
    missing = client.patch(
        "/slides/projects/no-such-deck", json={"workspace_id": "ws-test", "title": "Nope"}
    )
    assert missing.status_code == 404

    assert [
        (e.workspace_id, e.action, e.resource_type, e.resource_id, e.summary)
        for e in workspace_activity.entries
    ] == [
        ("ws-test", "created", "slides", "board-deck", "Board deck"),
        ("ws-test", "updated", "slides", "board-deck", "Archived"),
    ]
    # Each change names the deck by its title, not its slug.
    assert [e.label for e in workspace_activity.entries] == ["Board deck", "Board deck"]
