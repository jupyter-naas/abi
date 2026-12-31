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
from naas_abi.apps.nexus.apps.api.app.core.config import SheetsTemplateSourceConfig
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.testing import (
    NoUserAccountsAdapter,
    NoWorkspace,
)
from naas_abi.apps.nexus.apps.api.app.services.sheets.adapters.primary import (
    sheets__primary_adapter__FastAPI as slides_api,
)
from naas_abi.apps.nexus.apps.api.app.services.sheets.adapters.primary.sheets__primary_adapter__FastAPI import (
    _assets_dir,
    _assets_gitkeep_path,
    _branch_for,
    _discover_seed_ids,
    _ensure_coding_repo,
    _friendly_git_detail,
    _is_git_write_race,
    _legacy_branch_for,
    _legacy_workbook_path,
    _list_seed_template_records,
    _load_seed_html,
    _parse_slide_outline,
    _parse_template_assets,
    _paths_for,
    _project_path,
    _repo_id,
    _slugify,
    _source_control_http_error,
    _workbook_path,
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
    assert _branch_for("ws-abc", "demo") == "sheets/ws-abc/demo"
    assert _workbook_path("ws-abc", "demo") == "sheets/ws-abc/demo/workbook.html"
    assert _project_path("ws-abc", "demo") == "sheets/ws-abc/demo/project.json"
    assert _assets_dir("ws-abc", "demo") == "sheets/ws-abc/demo/assets"
    assert _assets_gitkeep_path("ws-abc", "demo") == "sheets/ws-abc/demo/assets/.gitkeep"
    assert _legacy_branch_for("demo") == "sheets/demo"
    assert _legacy_workbook_path("demo") == "sheets/demo/workbook.html"
    ns = _paths_for("ws-abc", "demo", legacy=False)
    assert ns["branch"] == "sheets/ws-abc/demo"
    legacy = _paths_for("ws-abc", "demo", legacy=True)
    assert legacy["branch"] == "sheets/demo"


def test_parse_slide_outline_reads_workbook_tabs() -> None:
    html = """<!doctype html><head>
<script type="application/vnd.nexus.sheet+json">
{"title":"T","sheets":[{"name":"Revenue","rows":[]},{"name":"Costs","rows":[]}]}
</script></head><body></body></html>"""
    slides = _parse_slide_outline(html)
    assert len(slides) == 2
    assert slides[0]["title"] == "Revenue"
    assert slides[1]["title"] == "Costs"
    assets = _parse_template_assets(
        'const IMG = {\n  hero: "data:image/svg+xml,x",\n  logo: "data:image/svg+xml,y",\n};'
    )
    assert [a["name"] for a in assets] == ["hero", "logo"]


_ABI_SHEETS_TEMPLATE_IDS = [
    "abi/grid-light-v1",
    "abi/monthly-pnl-v1",
    "abi/budget-vs-actuals-v1",
    "abi/cash-runway-v1",
]


def test_seed_template_includes_sheet_json() -> None:
    html = _load_seed_html("grid-light-v1")
    assert "application/vnd.nexus.sheet+json" in html
    assert "table.sheet-grid" in html
    assert "Untitled workbook" in html


def test_seed_catalog_lists_all_templates() -> None:
    ids = _discover_seed_ids()
    assert ids == _ABI_SHEETS_TEMPLATE_IDS
    records = _list_seed_template_records()
    by_id = {r["id"]: r for r in records}
    assert by_id["abi/grid-light-v1"]["name"] == "Blank"
    assert by_id["abi/monthly-pnl-v1"]["name"] == "Monthly P&L"
    assert by_id["abi/budget-vs-actuals-v1"]["name"] == "Budget vs Actuals"
    assert by_id["abi/cash-runway-v1"]["name"] == "Cash Runway"
    html = _load_seed_html("grid-light-v1")
    assert "application/vnd.nexus.sheet+json" in html
    assert _load_seed_html("abi/grid-light-v1") == html
    pnl = _load_seed_html("abi/monthly-pnl-v1")
    assert "Gross margin %" in pnl
    assert '"name": "Assumptions"' in pnl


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
        "sheets_template_sources",
        [
            SheetsTemplateSourceConfig(namespace=namespace, path=str(path))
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

    assert ids == _ABI_SHEETS_TEMPLATE_IDS
    assert {row["source"] for row in _list_seed_template_records()} == {"abi"}
    assert "application/vnd.nexus.sheet+json" in _load_seed_html("abi/grid-light-v1")


def test_a_configured_source_adds_its_own_namespace(tmp_path, monkeypatch) -> None:
    """A source names itself, so ABI never spells a consumer's name."""
    directory = _write_template_dir(tmp_path / "acme", "tenant-only-v1", "Tenant Only")
    _configure_sources(monkeypatch, ("acme", directory))

    ids = _discover_seed_ids()

    assert "abi/grid-light-v1" in ids
    assert "acme/tenant-only-v1" in ids
    assert "acme/grid-light-v1" not in ids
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
        _load_seed_html("nobody/grid-light-v1")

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
        SheetsTemplateSourceConfig(namespace=namespace, path="seeds/templates")


def test_a_missing_source_directory_does_not_hide_the_abi_seeds(tmp_path, monkeypatch) -> None:
    """A stale path in config.yaml must degrade to ABI's seeds, not to nothing."""
    _configure_sources(monkeypatch, ("acme", tmp_path / "does-not-exist"))

    ids = _discover_seed_ids()

    assert "abi/grid-light-v1" in ids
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


def test_ensure_coding_repo_seeds_empty_in_memory() -> None:
    sc = SourceControlService(InMemoryAdapter())
    repo_id = _repo_id()
    assert repo_id.count("/") == 1
    try:
        sc.list_branches(repo_id=repo_id)
        raise AssertionError("empty in_memory should not have the coding repo")
    except RepoNotFoundError:
        pass
    assert _ensure_coding_repo(sc) == repo_id
    assert [b.name for b in sc.list_branches(repo_id=repo_id)]


def _slides_client(
    monkeypatch, source_control: SourceControlService, user_id: str = "user-1"
) -> TestClient:
    app = FastAPI()
    app.state.source_control = source_control
    app.include_router(slides_api.router, prefix="/sheets")
    app.dependency_overrides[get_current_user_required] = lambda: User.model_construct(
        id=user_id, email="admin@example.com", name="Test Admin"
    )

    return TestClient(app)


def test_list_and_create_projects_seed_in_memory_repo(monkeypatch) -> None:
    sc = SourceControlService(InMemoryAdapter())
    client = _slides_client(monkeypatch, sc)
    listed = client.get("/sheets/projects", params={"workspace_id": "ws-test"})
    assert listed.status_code == 200, listed.text
    assert listed.json() == []
    created = client.post(
        "/sheets/projects",
        json={
            "workspace_id": "ws-test",
            "title": "Untitled presentation",
            "slug": "untitled-local",
            "template_id": "grid-light-v1",
        },
    )
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["slug"] == "untitled-local"
    assert body["workbook_path"] == "sheets/ws-test/untitled-local/workbook.html"
    assert body["archived"] is False
    listed2 = client.get("/sheets/projects", params={"workspace_id": "ws-test"})
    assert listed2.status_code == 200, listed2.text
    assert "untitled-local" in [p["slug"] for p in listed2.json()]
    templates = client.get("/sheets/templates", params={"workspace_id": "ws-test"})
    assert templates.status_code == 200, templates.text
    catalog = templates.json()
    assert {t["id"] for t in catalog} == set(_ABI_SHEETS_TEMPLATE_IDS)
    assert [t["id"] for t in catalog] == _ABI_SHEETS_TEMPLATE_IDS
    assert all(t["source"] == "abi" for t in catalog)
    light = next(t for t in catalog if t["id"] == "abi/grid-light-v1")
    assert light["name"] == "Blank"
    assert {t["name"] for t in catalog} == {
        "Blank",
        "Monthly P&L",
        "Budget vs Actuals",
        "Cash Runway",
    }
    deck = client.get(
        "/sheets/projects/untitled-local/workbook",
        params={"workspace_id": "ws-test"},
    )
    assert deck.status_code == 200, deck.text
    html = deck.json()["html"]
    assert "application/vnd.nexus.sheet+json" in html
    namespaced = client.post(
        "/sheets/projects",
        json={
            "workspace_id": "ws-test",
            "title": "Namespaced seed",
            "slug": "namespaced-seed",
            "template_id": "abi/grid-light-v1",
        },
    )
    assert namespaced.status_code == 200, namespaced.text
    assert namespaced.json()["template_id"] == "abi/grid-light-v1"


def test_a_workbook_starts_no_workspace(monkeypatch) -> None:
    """Created, opened and saved from git alone (#2351)."""
    client = _slides_client(monkeypatch, SourceControlService(InMemoryAdapter()))
    coding = NoWorkspace()
    client.app.state.coding_environment = coding
    where = {"workspace_id": "ws-test"}
    project = "/sheets/projects/git-only"
    created = client.post(
        "/sheets/projects", json={**where, "title": "Git only", "slug": "git-only"}
    )
    assert created.status_code == 200, created.text
    for path in ("", "/workbook", "/slides", "/tree", "/history", "/version"):
        read = client.get(f"{project}{path}", params=where)
        assert read.status_code == 200, (path, read.text)
    opened = client.get(f"{project}/workbook", params=where).json()
    saved = client.put(
        f"{project}/workbook",
        json={**where, "html": opened["html"] + "<!-- mine -->", "base": opened["commit_sha"]},
    )
    assert saved.status_code == 200, saved.text
    assert client.post(f"{project}/runtime", params=where).status_code in (404, 405)
    assert coding.used == []


def test_patch_project_renames_and_archives_without_changing_slug(monkeypatch) -> None:
    sc = SourceControlService(InMemoryAdapter())
    client = _slides_client(monkeypatch, sc)
    created = client.post(
        "/sheets/projects",
        json={
            "workspace_id": "ws-test",
            "title": "Untitled presentation",
            "slug": "untitled-patch",
            "template_id": "grid-light-v1",
        },
    )
    assert created.status_code == 200, created.text
    slug = created.json()["slug"]
    assert slug == "untitled-patch"

    empty = client.patch(
        f"/sheets/projects/{slug}",
        json={"workspace_id": "ws-test"},
    )
    assert empty.status_code == 422

    renamed = client.patch(
        f"/sheets/projects/{slug}",
        json={"workspace_id": "ws-test", "title": "Board update"},
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["slug"] == slug
    assert renamed.json()["title"] == "Board update"
    assert renamed.json()["archived"] is False
    assert renamed.json()["workbook_path"] == "sheets/ws-test/untitled-patch/workbook.html"

    archived = client.patch(
        f"/sheets/projects/{slug}",
        json={"workspace_id": "ws-test", "archived": True},
    )
    assert archived.status_code == 200, archived.text
    assert archived.json()["archived"] is True
    assert archived.json()["slug"] == slug
    assert archived.json()["title"] == "Board update"

    listed = client.get("/sheets/projects", params={"workspace_id": "ws-test"})
    assert listed.status_code == 200, listed.text
    row = next(p for p in listed.json() if p["slug"] == slug)
    assert row["archived"] is True
    assert row["title"] == "Board update"

    restored = client.patch(
        f"/sheets/projects/{slug}",
        json={"workspace_id": "ws-test", "archived": False},
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["archived"] is False
    assert restored.json()["slug"] == slug

    missing = client.patch(
        "/sheets/projects/no-such-deck",
        json={"workspace_id": "ws-test", "title": "Nope"},
    )
    assert missing.status_code == 404


def test_friendly_git_detail_hides_pushrejected_dump() -> None:
    raw = (
        "Forgejo API request failed (500): PushRejected ... "
        "cannot lock ref 'refs/heads/sheets/demo-deck': "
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
    client = _slides_client(monkeypatch, sc)
    created = client.post(
        "/sheets/projects",
        json={
            "workspace_id": "ws-test",
            "title": "Pixel deck",
            "slug": "pixel-deck",
            "template_id": "office/pixel-v1",
        },
    )
    assert created.status_code == 200, created.text
    deck = client.get(
        "/sheets/projects/pixel-deck/workbook",
        params={"workspace_id": "ws-test"},
    )
    assert deck.status_code == 200, deck.text
    html = deck.json()["html"]
    assert "data:image/" not in html
    assert 'src="assets/hero.png"' in html

    commits = sc.list_commits(
        repo_id=slides_api._repo_id(), ref="sheets/ws-test/pixel-deck", limit=20
    )
    seed_commits = [c for c in commits if "feat(sheets): create" in c.message]
    assert len(seed_commits) == 1

    asset = client.get(
        "/sheets/projects/pixel-deck/assets/hero.png",
        params={"workspace_id": "ws-test"},
    )
    assert asset.status_code == 200, asset.text
    assert asset.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert "image/png" in (asset.headers.get("content-type") or "")

    traversal = client.get(
        "/sheets/projects/pixel-deck/assets/..png",
        params={"workspace_id": "ws-test"},
    )
    assert traversal.status_code == 422

    tree = client.get(
        "/sheets/projects/pixel-deck/tree",
        params={"workspace_id": "ws-test"},
    )
    assert tree.status_code == 200, tree.text
    body = tree.json()
    assert body["embedded_images"] == 0
    assert "copied from the catalog" in (body.get("assets_note") or "")

    applied = client.post(
        "/sheets/projects/pixel-deck/apply-template",
        json={
            "workspace_id": "ws-test",
            "template_id": "office/pixel-v1",
        },
    )
    assert applied.status_code == 200, applied.text
    assert "data:image/" not in applied.json()["html"]
    again = client.get(
        "/sheets/projects/pixel-deck/assets/hero.png",
        params={"workspace_id": "ws-test"},
    )
    assert again.status_code == 200
    assert again.content[:8] == b"\x89PNG\r\n\x1a\n"
    apply_commits = [
        c
        for c in sc.list_commits(
            repo_id=slides_api._repo_id(), ref="sheets/ws-test/pixel-deck", limit=20
        )
        if c.message.startswith("feat(sheets): apply template")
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
        "/sheets/projects",
        json={
            "workspace_id": "ws-test",
            "title": "Mutation deck",
            "slug": "mutation-deck",
            "template_id": "grid-light-v1",
        },
    )
    assert created.status_code == 200, created.text
    listed = client.get(
        "/sheets/projects/mutation-deck/slides",
        params={"workspace_id": "ws-test"},
    )
    assert listed.status_code == 200, listed.text
    start = listed.json()
    assert start["ok"] is True
    assert start["section_count"] >= 1
    n = start["section_count"]

    inserted = client.post(
        "/sheets/projects/mutation-deck/sheets/insert",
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
        "/sheets/projects/mutation-deck/sheets/duplicate",
        json={"workspace_id": "ws-test", "index": 1},
    )
    assert duplicated.status_code == 200, duplicated.text
    assert duplicated.json()["section_count"] == n + 2
    assert duplicated.json()["section_index"] == 2

    reordered = client.post(
        "/sheets/projects/mutation-deck/sheets/reorder",
        json={"workspace_id": "ws-test", "from_index": 1, "to_index": 2},
    )
    assert reordered.status_code == 200, reordered.text
    assert reordered.json()["section_index"] == 2

    deleted = client.post(
        "/sheets/projects/mutation-deck/sheets/delete",
        json={"workspace_id": "ws-test", "index": 2},
    )
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["section_count"] == n + 1

    deck = client.get(
        "/sheets/projects/mutation-deck/workbook",
        params={"workspace_id": "ws-test"},
    )
    assert deck.status_code == 200
    assert "Risks" in deck.json()["html"]


def test_delete_last_slide_is_refused(monkeypatch) -> None:
    sc = SourceControlService(InMemoryAdapter())
    client = _slides_client(monkeypatch, sc)
    created = client.post(
        "/sheets/projects",
        json={
            "workspace_id": "ws-test",
            "title": "One slide",
            "slug": "one-slide-deck",
            "template_id": "grid-light-v1",
        },
    )
    assert created.status_code == 200, created.text
    listed = client.get(
        "/sheets/projects/one-slide-deck/slides",
        params={"workspace_id": "ws-test"},
    )
    count = listed.json()["section_count"]
    for index in range(count - 1, 0, -1):
        gone = client.post(
            "/sheets/projects/one-slide-deck/sheets/delete",
            json={"workspace_id": "ws-test", "index": index},
        )
        assert gone.status_code == 200, gone.text
    last = client.post(
        "/sheets/projects/one-slide-deck/sheets/delete",
        json={"workspace_id": "ws-test", "index": 0},
    )
    assert last.status_code == 409
    assert "last sheet" in last.json()["detail"].lower()


def test_history_uses_conventional_commits_and_diff_resolves_head(monkeypatch) -> None:
    sc = SourceControlService(InMemoryAdapter())
    client = _slides_client(monkeypatch, sc)
    created = client.post(
        "/sheets/projects",
        json={
            "workspace_id": "ws-test",
            "title": "Diff deck",
            "slug": "diff-deck",
            "template_id": "grid-light-v1",
        },
    )
    assert created.status_code == 200, created.text
    base_sha = created.json()["commit_sha"]
    assert base_sha

    history = client.get("/sheets/projects/diff-deck/history", params={"workspace_id": "ws-test"})
    assert history.status_code == 200, history.text
    assert history.json()[0]["message"].startswith("feat(sheets): create")

    deck = client.get("/sheets/projects/diff-deck/workbook", params={"workspace_id": "ws-test"})
    assert deck.status_code == 200, deck.text
    saved = client.put(
        "/sheets/projects/diff-deck/workbook",
        json={
            "workspace_id": "ws-test",
            "html": deck.json()["html"],
            "base": deck.json()["commit_sha"],
            "message": "made a copy tweak",
        },
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["commit_sha"] != base_sha

    history2 = client.get("/sheets/projects/diff-deck/history", params={"workspace_id": "ws-test"})
    # A free-text message with no Conventional Commits type is bucketed as
    # `chore(sheets): ...` rather than saved as raw free text.
    commits2 = history2.json()
    messages = [c["message"] for c in commits2]
    assert "chore(sheets): made a copy tweak" in messages
    head_sha = commits2[0]["sha"]
    assert head_sha != base_sha

    # `head` omitted resolves to the branch tip InMemoryAdapter just committed.
    diff = client.get(
        "/sheets/projects/diff-deck/history/diff",
        params={"workspace_id": "ws-test", "base": base_sha},
    )
    assert diff.status_code == 200, diff.text
    body = diff.json()
    assert body["base"] == base_sha
    assert body["head"] == head_sha
    # What the save changed since the base: the content and the metadata touch.
    assert [(f["path"], f["status"]) for f in body["files"]] == [
        ("sheets/ws-test/diff-deck/project.json", "modified"),
        ("sheets/ws-test/diff-deck/workbook.html", "modified"),
    ]

    missing = client.get(
        "/sheets/projects/does-not-exist/history/diff",
        params={"workspace_id": "ws-test", "base": base_sha},
    )
    assert missing.status_code == 404


def test_deck_version_bumps_from_conventional_commit_history(monkeypatch) -> None:
    sc = SourceControlService(InMemoryAdapter())
    client = _slides_client(monkeypatch, sc)
    created = client.post(
        "/sheets/projects",
        json={
            "workspace_id": "ws-test",
            "title": "Version deck",
            "slug": "version-deck",
            "template_id": "grid-light-v1",
        },
    )
    assert created.status_code == 200, created.text

    version = client.get(
        "/sheets/projects/version-deck/version", params={"workspace_id": "ws-test"}
    )
    assert version.status_code == 200, version.text
    # Seed commit is `feat(sheets): create ...` -> one minor bump.
    assert version.json() == {"version": "0.1.0", "commit_count": 1}

    deck = client.get("/sheets/projects/version-deck/workbook", params={"workspace_id": "ws-test"})
    assert deck.status_code == 200, deck.text
    saved = client.put(
        "/sheets/projects/version-deck/workbook",
        json={
            "workspace_id": "ws-test",
            "html": deck.json()["html"],
            "base": deck.json()["commit_sha"],
            "message": "fix(deck): correct typo",
        },
    )
    assert saved.status_code == 200, saved.text

    version2 = client.get(
        "/sheets/projects/version-deck/version", params={"workspace_id": "ws-test"}
    )
    # `fix` bumps patch only; the metadata goes in the same commit.
    assert version2.json()["version"] == "0.1.1"
    assert version2.json()["commit_count"] == 2

    inserted = client.post(
        "/sheets/projects/version-deck/sheets/insert",
        json={"workspace_id": "ws-test", "after_index": -1},
    )
    assert inserted.status_code == 200, inserted.text

    version3 = client.get(
        "/sheets/projects/version-deck/version", params={"workspace_id": "ws-test"}
    )
    # `feat(sheets): insert slide ...` resets patch and bumps minor.
    assert version3.json()["version"] == "0.2.0"

    missing = client.get(
        "/sheets/projects/does-not-exist/version", params={"workspace_id": "ws-test"}
    )
    assert missing.status_code == 404


def test_history_tracks_version_per_commit(monkeypatch) -> None:
    sc = SourceControlService(InMemoryAdapter())
    client = _slides_client(monkeypatch, sc)
    created = client.post(
        "/sheets/projects",
        json={
            "workspace_id": "ws-test",
            "title": "History version deck",
            "slug": "history-version-deck",
            "template_id": "grid-light-v1",
        },
    )
    assert created.status_code == 200, created.text

    deck = client.get(
        "/sheets/projects/history-version-deck/workbook", params={"workspace_id": "ws-test"}
    )
    assert deck.status_code == 200, deck.text
    saved = client.put(
        "/sheets/projects/history-version-deck/workbook",
        json={
            "workspace_id": "ws-test",
            "html": deck.json()["html"],
            "base": deck.json()["commit_sha"],
            "message": "fix(deck): correct typo",
        },
    )
    assert saved.status_code == 200, saved.text

    inserted = client.post(
        "/sheets/projects/history-version-deck/sheets/insert",
        json={"workspace_id": "ws-test", "after_index": -1},
    )
    assert inserted.status_code == 200, inserted.text

    version = client.get(
        "/sheets/projects/history-version-deck/version", params={"workspace_id": "ws-test"}
    )
    assert version.status_code == 200, version.text
    assert version.json()["version"] == "0.2.0"

    history = client.get(
        "/sheets/projects/history-version-deck/history", params={"workspace_id": "ws-test"}
    )
    assert history.status_code == 200, history.text
    commits = history.json()
    assert len(commits) >= 2

    # The branch tip's tracked version matches the deck's current version.
    assert commits[0]["version"] == "0.2.0"

    # The oldest (seed) commit tracks the version as of its own point in
    # history, not the deck's current version.
    seed = commits[-1]
    assert seed["message"].startswith("feat(sheets): create")
    assert seed["version"] == "0.1.0"


def test_semver_from_commits_ignores_unrecognized_and_non_bumping_types() -> None:
    from naas_abi.apps.nexus.apps.api.app.services.sheets.adapters.primary import (
        sheets__primary_adapter__FastAPI as slides_module,
    )
    from naas_abi_core.services.source_control.SourceControlPorts import Commit

    # Oldest first for readability; the function itself expects newest-first
    # (it reverses), so build newest-first here to match the real contract.
    oldest_to_newest = [
        Commit(sha="1", message="Free-form message before the convention", author="a"),
        Commit(sha="2", message="feat(sheets): create x", author="a"),
        Commit(sha="3", message="style(slides): reorder slides", author="a"),
        Commit(sha="4", message="fix(sheets): replace text", author="a"),
        Commit(sha="5", message="feat(sheets)!: breaking layout change", author="a"),
        Commit(sha="6", message="fix(sheets): another fix", author="a"),
    ]
    newest_first = list(reversed(oldest_to_newest))
    assert slides_module._semver_from_commits(newest_first) == "0.2.1"


def test_versions_from_commits_tracks_running_total_per_commit() -> None:
    from naas_abi.apps.nexus.apps.api.app.services.sheets.adapters.primary import (
        sheets__primary_adapter__FastAPI as slides_module,
    )
    from naas_abi_core.services.source_control.SourceControlPorts import Commit

    oldest_to_newest = [
        Commit(sha="1", message="Free-form message before the convention", author="a"),
        Commit(sha="2", message="feat(sheets): create x", author="a"),
        Commit(sha="3", message="style(slides): reorder slides", author="a"),
        Commit(sha="4", message="fix(sheets): replace text", author="a"),
        Commit(sha="5", message="feat(sheets)!: breaking layout change", author="a"),
        Commit(sha="6", message="fix(sheets): another fix", author="a"),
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


def test_evaluate_local_draft_preserves_formula_and_requires_workspace(monkeypatch):
    client = _slides_client(monkeypatch, SourceControlService(InMemoryAdapter()))
    html = (
        '<script type="application/vnd.nexus.sheet+json">'
        + json.dumps(
            {"title": "Draft", "sheets": [{"name": "Inputs", "rows": [[3, "=A1*2", "=1/0"]]}]}
        )
        + "</script>"
    )
    response = client.post("/sheets/evaluate", json={"workspace_id": "ws-1", "html": html})
    assert response.status_code == 200
    assert response.json()["workbook"]["sheets"][0]["rows"] == [[3, 6, "#ERR"]]
    assert response.json()["errors"][0]["cell"] == "C1"
    assert "=A1*2" in html

    # A workspace the user holds nothing in.
    assert (
        client.post("/sheets/evaluate", json={"workspace_id": "other", "html": html}).status_code
        == 403
    )


def test_a_workbooks_changes_are_the_workspaces_activity(monkeypatch, workspace_activity) -> None:
    client = _slides_client(monkeypatch, SourceControlService(InMemoryAdapter()))
    created = client.post(
        "/sheets/projects",
        json={
            "workspace_id": "ws-test",
            "title": "Budget",
            "slug": "budget",
            "template_id": "grid-light-v1",
        },
    )
    assert created.status_code == 200, created.text
    archived = client.patch(
        "/sheets/projects/budget", json={"workspace_id": "ws-test", "archived": True}
    )
    assert archived.status_code == 200, archived.text

    assert [
        (e.workspace_id, e.action, e.resource_type, e.resource_id, e.summary)
        for e in workspace_activity.entries
    ] == [
        ("ws-test", "created", "sheets", "budget", "Budget"),
        ("ws-test", "updated", "sheets", "budget", "Archived"),
    ]


def test_a_forge_without_user_accounts_serves_sheets(monkeypatch) -> None:
    """A forge without user accounts (a GitHub App, a GitLab bot) has no account
    to make for the author: the routes write as before."""
    sc = SourceControlService(NoUserAccountsAdapter())
    client = _slides_client(monkeypatch, sc)
    base = "/sheets/projects/bot-forge"
    workspace = {"workspace_id": "ws-test"}

    created = client.post(
        "/sheets/projects",
        json={**workspace, "title": "Bot forge", "slug": "bot-forge"},
    )
    assert created.status_code == 200, created.text
    renamed = client.patch(base, json={**workspace, "title": "Renamed"})
    assert renamed.status_code == 200, renamed.text
    current = client.get(f"{base}/workbook", params=workspace)
    assert current.status_code == 200, current.text
    saved = client.put(
        f"{base}/workbook",
        json={
            **workspace,
            "html": current.json()["html"],
            "base": current.json()["commit_sha"],
        },
    )
    assert saved.status_code == 200, saved.text
    inserted = client.post(
        f"{base}/sheets/insert", json={**workspace, "after_index": 0, "title": "More"}
    )
    assert inserted.status_code == 200, inserted.text
    applied = client.post(
        f"{base}/apply-template", json={**workspace, "template_id": "grid-light-v1"}
    )
    assert applied.status_code == 200, applied.text
