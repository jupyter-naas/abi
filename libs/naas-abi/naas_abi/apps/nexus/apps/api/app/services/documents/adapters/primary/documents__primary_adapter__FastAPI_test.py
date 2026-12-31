"""Unit tests for Documents helpers (no live Forgejo)."""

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
from naas_abi.apps.nexus.apps.api.app.core.config import DocumentsTemplateSourceConfig
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.testing import (
    NoUserAccountsAdapter,
    NoWorkspace,
)
from naas_abi.apps.nexus.apps.api.app.services.documents.adapters.primary import (
    documents__primary_adapter__FastAPI as documents_api,
)
from naas_abi.apps.nexus.apps.api.app.services.documents.adapters.primary.documents__primary_adapter__FastAPI import (
    _assets_dir,
    _assets_gitkeep_path,
    _branch_for,
    _discover_seed_ids,
    _document_path,
    _ensure_coding_repo,
    _friendly_git_detail,
    _is_git_write_race,
    _legacy_branch_for,
    _legacy_document_path,
    _list_seed_template_records,
    _load_seed_html,
    _parse_section_outline,
    _parse_template_assets,
    _paths_for,
    _project_path,
    _repo_id,
    _slugify,
    _source_control_http_error,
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
    assert _branch_for("ws-abc", "demo") == "documents/ws-abc/demo"
    assert _document_path("ws-abc", "demo") == "documents/ws-abc/demo/document.html"
    assert _project_path("ws-abc", "demo") == "documents/ws-abc/demo/project.json"
    assert _assets_dir("ws-abc", "demo") == "documents/ws-abc/demo/assets"
    assert _assets_gitkeep_path("ws-abc", "demo") == "documents/ws-abc/demo/assets/.gitkeep"
    assert _legacy_branch_for("demo") == "documents/demo"
    assert _legacy_document_path("demo") == "documents/demo/document.html"
    ns = _paths_for("ws-abc", "demo", legacy=False)
    assert ns["branch"] == "documents/ws-abc/demo"
    legacy = _paths_for("ws-abc", "demo", legacy=True)
    assert legacy["branch"] == "documents/demo"


def test_parse_section_outline_reads_eyebrow_and_h1() -> None:
    html = """
    <main class="document">
      <section id="section-cover" class="page cover">
        <div class="eyebrow">Confidential</div>
        <h1>Document Title</h1>
      </section>
      <section class="page section-divider">
        <div class="divider-eyebrow">Section 01</div>
        <div class="divider-title">Context</div>
      </section>
    </main>
    """
    sections = _parse_section_outline(html)
    assert len(sections) == 2
    assert sections[0]["id"] == "section-cover"
    assert sections[0]["eyebrow"] == "Confidential"
    assert sections[0]["title"] == "Document Title"
    assert sections[1]["eyebrow"] == "Section 01"
    assert sections[1]["title"] == "Context"
    assets = _parse_template_assets(
        'const IMG = {\n  hero: "data:image/svg+xml,x",\n  logo: "data:image/svg+xml,y",\n};'
    )
    assert [a["name"] for a in assets] == ["hero", "logo"]


def test_seed_template_is_prose_document() -> None:
    html = _load_seed_html("article-light-v1")
    assert 'class="document"' in html
    assert 'class="page' in html
    assert "Document Title" in html
    assert "Introduction" in html
    assert "min-height: 400px" not in html
    assert "Replace this placeholder" not in html
    assert "816px" in html
    assert "data-nexus-page-break" in html
    assert "page-break-before" in html


def test_seed_catalog_lists_all_templates() -> None:
    ids = _discover_seed_ids()
    assert ids == ["abi/article-light-v1"]
    records = _list_seed_template_records()
    by_id = {r["id"]: r for r in records}
    assert by_id["abi/article-light-v1"]["name"] == "Article Light"
    assert by_id["abi/article-light-v1"]["preview_bg"].startswith("#")
    light_sections = by_id["abi/article-light-v1"]["sections"]
    titles = [s["title"] for s in light_sections]
    assert "Document Title" in titles
    assert len(light_sections) >= 2
    for tid in ("article-light-v1",):
        html = _load_seed_html(tid)
        assert 'class="document"' in html
        assert 'class="page' in html
        assert _load_seed_html(f"abi/{tid}") == html


def _write_template_dir(directory: Path, stem: str, name: str) -> Path:
    """One seed document plus its catalog row, the shape a source must satisfy."""
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "catalog.json").write_text(
        json.dumps({"templates": [{"id": stem, "name": name}]}),
        encoding="utf-8",
    )
    (directory / f"{stem}.html").write_text(
        f'<main class="document"><section class="page"><h1>{name}</h1></section></main>',
        encoding="utf-8",
    )
    return directory


def _configure_sources(monkeypatch, *sources: tuple[str, Path]) -> None:
    monkeypatch.setattr(
        documents_api.settings,
        "documents_template_sources",
        [
            DocumentsTemplateSourceConfig(namespace=namespace, path=str(path))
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

    assert ids == ["abi/article-light-v1"]
    assert {row["source"] for row in _list_seed_template_records()} == {"abi"}


def test_a_configured_source_adds_its_own_namespace(tmp_path, monkeypatch) -> None:
    """A source names itself, so ABI never spells a consumer's name."""
    directory = _write_template_dir(tmp_path / "acme", "tenant-only-v1", "Tenant Only")
    _configure_sources(monkeypatch, ("acme", directory))

    ids = _discover_seed_ids()

    assert "abi/article-light-v1" in ids
    assert "acme/tenant-only-v1" in ids
    assert "acme/article-light-v1" not in ids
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


def test_picker_hides_configured_ids_and_flags_the_default(tmp_path, monkeypatch) -> None:
    """A deploy can retire ABI's seed from the menu without deleting it."""
    directory = _write_template_dir(tmp_path / "acme", "tenant-only-v1", "Tenant Only")
    _configure_sources(monkeypatch, ("acme", directory))
    monkeypatch.setattr(
        documents_api.settings,
        "documents_hidden_template_ids",
        ["abi/article-light-v1"],
        raising=False,
    )
    monkeypatch.setattr(
        documents_api.settings,
        "documents_default_template_id",
        "acme/tenant-only-v1",
        raising=False,
    )

    rows = documents_api._picker_template_records()

    assert [row["id"] for row in rows] == ["acme/tenant-only-v1"]
    assert rows[0]["is_default"] is True
    assert "Tenant Only" in documents_api._load_seed_html("acme/tenant-only-v1")
    assert "Document Title" in documents_api._load_seed_html("abi/article-light-v1")


def test_create_omitting_template_id_uses_the_configured_default(tmp_path, monkeypatch) -> None:
    """A plain New Document click must not still seed ABI's own template."""
    directory = _write_template_dir(tmp_path / "acme", "tenant-only-v1", "Tenant Only")
    _configure_sources(monkeypatch, ("acme", directory))
    monkeypatch.setattr(
        documents_api.settings,
        "documents_default_template_id",
        "acme/tenant-only-v1",
        raising=False,
    )
    sc = SourceControlService(InMemoryAdapter())
    client = _sections_client(monkeypatch, sc)

    created = client.post(
        "/documents/projects",
        json={
            "workspace_id": "ws-test",
            "title": "Untitled document",
            "slug": "from-default",
        },
    )

    assert created.status_code == 200, created.text
    assert created.json()["template_id"] == "acme/tenant-only-v1"


def test_create_omitting_template_id_keeps_abi_seed_without_override(
    monkeypatch,
) -> None:
    """Zero-config installs still get ABI's own seed."""
    _configure_sources(monkeypatch)
    sc = SourceControlService(InMemoryAdapter())
    client = _sections_client(monkeypatch, sc)

    created = client.post(
        "/documents/projects",
        json={
            "workspace_id": "ws-test",
            "title": "Untitled document",
            "slug": "abi-default",
        },
    )

    assert created.status_code == 200, created.text
    assert created.json()["template_id"] == "abi/article-light-v1"


def test_an_unknown_namespace_is_a_miss_not_a_syntax_error(monkeypatch) -> None:
    """Which namespaces exist is configuration, so the grammar cannot judge it."""
    _configure_sources(monkeypatch)

    with pytest.raises(HTTPException) as caught:
        _load_seed_html("nobody/article-light-v1")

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
        DocumentsTemplateSourceConfig(namespace=namespace, path="seeds/templates")


def test_a_missing_source_directory_does_not_hide_the_abi_seeds(tmp_path, monkeypatch) -> None:
    """A stale path in config.yaml must degrade to ABI's seeds, not to nothing."""
    _configure_sources(monkeypatch, ("acme", tmp_path / "does-not-exist"))

    ids = _discover_seed_ids()

    assert "abi/article-light-v1" in ids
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


def _sections_client(
    monkeypatch, source_control: SourceControlService, user_id: str = "user-1"
) -> TestClient:
    app = FastAPI()
    app.state.source_control = source_control
    app.include_router(documents_api.router, prefix="/documents")
    app.dependency_overrides[get_current_user_required] = lambda: User.model_construct(
        id=user_id, email="admin@example.com", name="Test Admin"
    )

    return TestClient(app)


def test_list_and_create_projects_seed_in_memory_repo(monkeypatch) -> None:
    sc = SourceControlService(InMemoryAdapter())
    client = _sections_client(monkeypatch, sc)
    listed = client.get("/documents/projects", params={"workspace_id": "ws-test"})
    assert listed.status_code == 200, listed.text
    assert listed.json() == []
    created = client.post(
        "/documents/projects",
        json={
            "workspace_id": "ws-test",
            "title": "Untitled document",
            "slug": "untitled-local",
            "template_id": "article-light-v1",
        },
    )
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["slug"] == "untitled-local"
    assert body["document_path"] == "documents/ws-test/untitled-local/document.html"
    assert body["archived"] is False
    listed2 = client.get("/documents/projects", params={"workspace_id": "ws-test"})
    assert listed2.status_code == 200, listed2.text
    assert "untitled-local" in [p["slug"] for p in listed2.json()]
    templates = client.get("/documents/templates", params={"workspace_id": "ws-test"})
    assert templates.status_code == 200, templates.text
    catalog = templates.json()
    assert {t["id"] for t in catalog} >= {"abi/article-light-v1"}
    assert all(t["source"] == "abi" for t in catalog)
    light = next(t for t in catalog if t["id"] == "abi/article-light-v1")
    assert light["name"] == "Article Light"
    assert light["is_default"] is True
    assert any(s["title"] == "Document Title" for s in light["sections"])
    applied = client.post(
        "/documents/projects/untitled-local/apply-template",
        json={"workspace_id": "ws-test", "template_id": "article-light-v1"},
    )
    assert applied.status_code == 200, applied.text
    document = client.get(
        "/documents/projects/untitled-local/document",
        params={"workspace_id": "ws-test"},
    )
    assert document.status_code == 200, document.text
    html = document.json()["html"]
    assert 'content="article-light-v1"' in html
    proj = client.get(
        "/documents/projects/untitled-local",
        params={"workspace_id": "ws-test"},
    )
    assert proj.status_code == 200, proj.text
    assert proj.json()["template_id"] == "article-light-v1"
    namespaced = client.post(
        "/documents/projects",
        json={
            "workspace_id": "ws-test",
            "title": "Namespaced seed",
            "slug": "namespaced-seed",
            "template_id": "abi/article-light-v1",
        },
    )
    assert namespaced.status_code == 200, namespaced.text
    assert namespaced.json()["template_id"] == "abi/article-light-v1"


def test_create_project_skips_list_repos(monkeypatch) -> None:
    """Create must not pay a list_repos RTT. Default branch is main or listed."""
    sc = SourceControlService(InMemoryAdapter())

    def _boom() -> list:
        raise AssertionError("create must not call list_repos")

    sc.list_repos = _boom  # type: ignore[method-assign]
    client = _sections_client(monkeypatch, sc)
    created = client.post(
        "/documents/projects",
        json={
            "workspace_id": "ws-test",
            "title": "Untitled document",
            "slug": "no-list-repos",
            "template_id": "article-light-v1",
        },
    )
    assert created.status_code == 200, created.text
    assert created.json()["slug"] == "no-list-repos"


def test_a_document_starts_no_workspace(monkeypatch) -> None:
    """Created, opened and saved from git alone (#2351)."""
    client = _sections_client(monkeypatch, SourceControlService(InMemoryAdapter()))
    coding = NoWorkspace()
    client.app.state.coding_environment = coding
    where = {"workspace_id": "ws-test"}
    project = "/documents/projects/git-only"
    created = client.post(
        "/documents/projects", json={**where, "title": "Git only", "slug": "git-only"}
    )
    assert created.status_code == 200, created.text
    for path in ("", "/document", "/sections", "/tree", "/history", "/version"):
        read = client.get(f"{project}{path}", params=where)
        assert read.status_code == 200, (path, read.text)
    opened = client.get(f"{project}/document", params=where).json()
    saved = client.put(
        f"{project}/document",
        json={**where, "html": opened["html"] + "<!-- mine -->", "base": opened["commit_sha"]},
    )
    assert saved.status_code == 200, saved.text
    assert client.post(f"{project}/runtime", params=where).status_code in (404, 405)
    assert coding.used == []


def test_patch_project_renames_and_archives_without_changing_slug(monkeypatch) -> None:
    sc = SourceControlService(InMemoryAdapter())
    client = _sections_client(monkeypatch, sc)
    created = client.post(
        "/documents/projects",
        json={
            "workspace_id": "ws-test",
            "title": "Untitled document",
            "slug": "untitled-patch",
            "template_id": "article-light-v1",
        },
    )
    assert created.status_code == 200, created.text
    slug = created.json()["slug"]
    assert slug == "untitled-patch"

    empty = client.patch(
        f"/documents/projects/{slug}",
        json={"workspace_id": "ws-test"},
    )
    assert empty.status_code == 422

    renamed = client.patch(
        f"/documents/projects/{slug}",
        json={"workspace_id": "ws-test", "title": "Board update"},
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["slug"] == slug
    assert renamed.json()["title"] == "Board update"
    assert renamed.json()["archived"] is False
    assert renamed.json()["document_path"] == "documents/ws-test/untitled-patch/document.html"

    archived = client.patch(
        f"/documents/projects/{slug}",
        json={"workspace_id": "ws-test", "archived": True},
    )
    assert archived.status_code == 200, archived.text
    assert archived.json()["archived"] is True
    assert archived.json()["slug"] == slug
    assert archived.json()["title"] == "Board update"

    listed = client.get("/documents/projects", params={"workspace_id": "ws-test"})
    assert listed.status_code == 200, listed.text
    row = next(p for p in listed.json() if p["slug"] == slug)
    assert row["archived"] is True
    assert row["title"] == "Board update"

    restored = client.patch(
        f"/documents/projects/{slug}",
        json={"workspace_id": "ws-test", "archived": False},
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["archived"] is False
    assert restored.json()["slug"] == slug

    missing = client.patch(
        "/documents/projects/no-such-document",
        json={"workspace_id": "ws-test", "title": "Nope"},
    )
    assert missing.status_code == 404


def test_friendly_git_detail_hides_pushrejected_dump() -> None:
    raw = (
        "Forgejo API request failed (500): PushRejected ... "
        "cannot lock ref 'refs/heads/documents/demo-document': "
        "is at 4c232bab... but expected e621205..."
    )
    assert _is_git_write_race(raw) is True
    assert _friendly_git_detail(Exception(raw)) == (
        "Git write raced on the document branch; retrying is safe"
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
    client = _sections_client(monkeypatch, sc)
    created = client.post(
        "/documents/projects",
        json={
            "workspace_id": "ws-test",
            "title": "Pixel document",
            "slug": "pixel-document",
            "template_id": "office/pixel-v1",
        },
    )
    assert created.status_code == 200, created.text
    document = client.get(
        "/documents/projects/pixel-document/document",
        params={"workspace_id": "ws-test"},
    )
    assert document.status_code == 200, document.text
    html = document.json()["html"]
    assert "data:image/" not in html
    assert 'src="assets/hero.png"' in html

    commits = sc.list_commits(
        repo_id=documents_api._repo_id(), ref="documents/ws-test/pixel-document", limit=20
    )
    seed_commits = [c for c in commits if "feat(sections): create" in c.message]
    assert len(seed_commits) == 1

    asset = client.get(
        "/documents/projects/pixel-document/assets/hero.png",
        params={"workspace_id": "ws-test"},
    )
    assert asset.status_code == 200, asset.text
    assert asset.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert "image/png" in (asset.headers.get("content-type") or "")

    traversal = client.get(
        "/documents/projects/pixel-document/assets/..png",
        params={"workspace_id": "ws-test"},
    )
    assert traversal.status_code == 422

    tree = client.get(
        "/documents/projects/pixel-document/tree",
        params={"workspace_id": "ws-test"},
    )
    assert tree.status_code == 200, tree.text
    body = tree.json()
    assert body["embedded_images"] == 0
    assert "copied from the catalog" in (body.get("assets_note") or "")

    applied = client.post(
        "/documents/projects/pixel-document/apply-template",
        json={"workspace_id": "ws-test", "template_id": "office/pixel-v1"},
    )
    assert applied.status_code == 200, applied.text
    assert "data:image/" not in applied.json()["html"]
    again = client.get(
        "/documents/projects/pixel-document/assets/hero.png",
        params={"workspace_id": "ws-test"},
    )
    assert again.status_code == 200
    assert again.content[:8] == b"\x89PNG\r\n\x1a\n"
    apply_commits = [
        c
        for c in sc.list_commits(
            repo_id=documents_api._repo_id(), ref="documents/ws-test/pixel-document", limit=20
        )
        if c.message.startswith("feat(sections): apply template")
    ]
    assert len(apply_commits) == 1


def test_load_seed_html_reads_folder_template(tmp_path, monkeypatch) -> None:
    source_dir = _write_folder_template(tmp_path / "acme", "folder-document-v1", "Folder")
    _configure_sources(monkeypatch, ("acme", source_dir))
    html = _load_seed_html("acme/folder-document-v1")
    assert 'src="assets/hero.png"' in html
    assert "acme/folder-document-v1" in _discover_seed_ids()


def test_section_mutations_insert_delete_duplicate_reorder(monkeypatch) -> None:
    sc = SourceControlService(InMemoryAdapter())
    client = _sections_client(monkeypatch, sc)
    created = client.post(
        "/documents/projects",
        json={
            "workspace_id": "ws-test",
            "title": "Mutation document",
            "slug": "mutation-document",
            "template_id": "article-light-v1",
        },
    )
    assert created.status_code == 200, created.text
    listed = client.get(
        "/documents/projects/mutation-document/sections",
        params={"workspace_id": "ws-test"},
    )
    assert listed.status_code == 200, listed.text
    start = listed.json()
    assert start["ok"] is True
    assert start["section_count"] >= 2
    n = start["section_count"]

    inserted = client.post(
        "/documents/projects/mutation-document/sections/insert",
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
    assert any(s.get("title") == "Risks" for s in body["sections"])

    duplicated = client.post(
        "/documents/projects/mutation-document/sections/duplicate",
        json={"workspace_id": "ws-test", "index": 1},
    )
    assert duplicated.status_code == 200, duplicated.text
    assert duplicated.json()["section_count"] == n + 2
    assert duplicated.json()["section_index"] == 2

    reordered = client.post(
        "/documents/projects/mutation-document/sections/reorder",
        json={"workspace_id": "ws-test", "from_index": 1, "to_index": 2},
    )
    assert reordered.status_code == 200, reordered.text
    assert reordered.json()["section_index"] == 2

    deleted = client.post(
        "/documents/projects/mutation-document/sections/delete",
        json={"workspace_id": "ws-test", "index": 2},
    )
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["section_count"] == n + 1

    document = client.get(
        "/documents/projects/mutation-document/document",
        params={"workspace_id": "ws-test"},
    )
    assert document.status_code == 200
    assert "Risks" in document.json()["html"]


def test_document_commands_insert_page_break_and_heading(monkeypatch) -> None:
    sc = SourceControlService(InMemoryAdapter())
    client = _sections_client(monkeypatch, sc)
    created = client.post(
        "/documents/projects",
        json={
            "workspace_id": "ws-test",
            "title": "Command document",
            "slug": "command-document",
            "template_id": "article-light-v1",
        },
    )
    assert created.status_code == 200, created.text

    outline = client.get(
        "/documents/projects/command-document/outline",
        params={"workspace_id": "ws-test"},
    )
    assert outline.status_code == 200, outline.text
    titles = [row["title"] for row in outline.json()["outline"]]
    assert "Document Title" in titles
    assert outline.json()["heading_count"] >= 2

    applied = client.post(
        "/documents/projects/command-document/commands",
        json={
            "workspace_id": "ws-test",
            "requests": [
                {"type": "insert_page_break", "after_heading": 1},
                {"type": "insert_heading", "after_heading": 1, "title": "Annex", "level": 2},
            ],
        },
    )
    assert applied.status_code == 200, applied.text
    body = applied.json()
    assert body["ok"] is True
    assert body["applied"] == ["insert_page_break", "insert_heading"]
    assert "Annex" in (body.get("html") or "")
    assert "data-nexus-page-break" in (body.get("html") or "")
    assert any(row.get("title") == "Annex" for row in body["outline"])


def test_document_commands_pass_slot_and_fill_keys(monkeypatch) -> None:
    """HTTP extras reach the same mutators as CLI and the agent."""
    sc = SourceControlService(InMemoryAdapter())
    client = _sections_client(monkeypatch, sc)
    created = client.post(
        "/documents/projects",
        json={
            "workspace_id": "ws-test",
            "title": "Untitled document",
            "slug": "slot-document",
            "template_id": "article-light-v1",
        },
    )
    assert created.status_code == 200, created.text

    filled = client.post(
        "/documents/projects/slot-document/commands",
        json={
            "workspace_id": "ws-test",
            "requests": [
                {
                    "type": "fill_slots",
                    "title": "CAC EDF win plan",
                    "subtitle": "Audit, board France",
                    "intro": "EDF opened the CAC window this week.",
                    "note": "Keep the decision box this time.",
                    "quote": "One owner, one line.",
                    "sections": [
                        {"heading": "What changed", "body": "Public signals arrived together."},
                        {"heading": "What we do", "body": "Name an owner."},
                        {"heading": "Point", "body": "Keep silence external."},
                    ],
                    "tables_heading": "Ask",
                    "tables_intro": "Three rows only.",
                    "tables": [{"heading": "Ask table", "headers": ["Item"], "rows": [["Owner"]]}],
                }
            ],
        },
    )
    assert filled.status_code == 200, filled.text
    html = filled.json().get("html") or ""
    assert "CAC EDF win plan" in html
    assert "Keep silence external." in html

    missed = client.post(
        "/documents/projects/slot-document/commands",
        json={
            "workspace_id": "ws-test",
            "requests": [{"type": "update_paragraph_style", "slot": "intro", "style": "normal"}],
        },
    )
    assert missed.status_code == 422, missed.text
    assert "No slot 'intro'" in missed.text


def test_document_commands_rename_updates_project_title(monkeypatch) -> None:
    sc = SourceControlService(InMemoryAdapter())
    client = _sections_client(monkeypatch, sc)
    created = client.post(
        "/documents/projects",
        json={
            "workspace_id": "ws-test",
            "title": "Untitled document",
            "slug": "untitled-rename",
            "template_id": "article-light-v1",
        },
    )
    assert created.status_code == 200, created.text

    applied = client.post(
        "/documents/projects/untitled-rename/commands",
        json={
            "workspace_id": "ws-test",
            "requests": [{"type": "rename_document", "title": "Forvis Mazars Story"}],
        },
    )
    assert applied.status_code == 200, applied.text
    body = applied.json()
    assert body["ok"] is True
    assert body["title"] == "Forvis Mazars Story"
    assert body["project_renamed"] is True
    assert body["slug_changed"] is False
    assert "<h1>Forvis Mazars Story</h1>" in (body.get("html") or "")

    listed = client.get("/documents/projects", params={"workspace_id": "ws-test"})
    assert listed.status_code == 200, listed.text
    row = next(p for p in listed.json() if p["slug"] == "untitled-rename")
    assert row["title"] == "Forvis Mazars Story"
    assert row["slug"] == "untitled-rename"


def test_document_commands_update_title_leaves_project_name(monkeypatch) -> None:
    sc = SourceControlService(InMemoryAdapter())
    client = _sections_client(monkeypatch, sc)
    created = client.post(
        "/documents/projects",
        json={
            "workspace_id": "ws-test",
            "title": "Untitled document",
            "slug": "untitled-heading",
            "template_id": "article-light-v1",
        },
    )
    assert created.status_code == 200, created.text

    applied = client.post(
        "/documents/projects/untitled-heading/commands",
        json={
            "workspace_id": "ws-test",
            "requests": [{"type": "update_title", "title": "Cover only"}],
        },
    )
    assert applied.status_code == 200, applied.text
    assert applied.json()["project_renamed"] is False
    assert "<h1>Cover only</h1>" in (applied.json().get("html") or "")

    listed = client.get("/documents/projects", params={"workspace_id": "ws-test"})
    row = next(p for p in listed.json() if p["slug"] == "untitled-heading")
    assert row["title"] == "Untitled document"


def test_delete_last_section_is_refused(monkeypatch) -> None:
    sc = SourceControlService(InMemoryAdapter())
    client = _sections_client(monkeypatch, sc)
    created = client.post(
        "/documents/projects",
        json={
            "workspace_id": "ws-test",
            "title": "One section",
            "slug": "one-section-document",
            "template_id": "article-light-v1",
        },
    )
    assert created.status_code == 200, created.text
    listed = client.get(
        "/documents/projects/one-section-document/sections",
        params={"workspace_id": "ws-test"},
    )
    count = listed.json()["section_count"]
    for index in range(count - 1, 0, -1):
        gone = client.post(
            "/documents/projects/one-section-document/sections/delete",
            json={"workspace_id": "ws-test", "index": index},
        )
        assert gone.status_code == 200, gone.text
    last = client.post(
        "/documents/projects/one-section-document/sections/delete",
        json={"workspace_id": "ws-test", "index": 0},
    )
    assert last.status_code == 409
    assert "last section" in last.json()["detail"].lower()


def test_history_uses_conventional_commits_and_diff_resolves_head(monkeypatch) -> None:
    sc = SourceControlService(InMemoryAdapter())
    client = _sections_client(monkeypatch, sc)
    created = client.post(
        "/documents/projects",
        json={
            "workspace_id": "ws-test",
            "title": "Diff document",
            "slug": "diff-document",
            "template_id": "article-light-v1",
        },
    )
    assert created.status_code == 200, created.text
    base_sha = created.json()["commit_sha"]
    assert base_sha

    history = client.get(
        "/documents/projects/diff-document/history", params={"workspace_id": "ws-test"}
    )
    assert history.status_code == 200, history.text
    assert history.json()[0]["message"].startswith("feat(sections): create")

    document = client.get(
        "/documents/projects/diff-document/document", params={"workspace_id": "ws-test"}
    )
    assert document.status_code == 200, document.text
    saved = client.put(
        "/documents/projects/diff-document/document",
        json={
            "workspace_id": "ws-test",
            "html": document.json()["html"],
            "base": document.json()["commit_sha"],
            "message": "made a copy tweak",
        },
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["commit_sha"] != base_sha

    history2 = client.get(
        "/documents/projects/diff-document/history", params={"workspace_id": "ws-test"}
    )
    # A free-text message with no Conventional Commits type is bucketed as
    # `chore(sections): ...` rather than saved as raw free text.
    commits2 = history2.json()
    messages = [c["message"] for c in commits2]
    assert "chore(sections): made a copy tweak" in messages
    head_sha = commits2[0]["sha"]
    assert head_sha != base_sha

    # `head` omitted resolves to the branch tip InMemoryAdapter just committed.
    diff = client.get(
        "/documents/projects/diff-document/history/diff",
        params={"workspace_id": "ws-test", "base": base_sha},
    )
    assert diff.status_code == 200, diff.text
    body = diff.json()
    assert body["base"] == base_sha
    assert body["head"] == head_sha
    # What the save changed since the base: the content and the metadata touch.
    assert [(f["path"], f["status"]) for f in body["files"]] == [
        ("documents/ws-test/diff-document/document.html", "modified"),
        ("documents/ws-test/diff-document/project.json", "modified"),
    ]

    missing = client.get(
        "/documents/projects/does-not-exist/history/diff",
        params={"workspace_id": "ws-test", "base": base_sha},
    )
    assert missing.status_code == 404


def test_document_version_bumps_from_conventional_commit_history(monkeypatch) -> None:
    sc = SourceControlService(InMemoryAdapter())
    client = _sections_client(monkeypatch, sc)
    created = client.post(
        "/documents/projects",
        json={
            "workspace_id": "ws-test",
            "title": "Version document",
            "slug": "version-document",
            "template_id": "article-light-v1",
        },
    )
    assert created.status_code == 200, created.text

    version = client.get(
        "/documents/projects/version-document/version", params={"workspace_id": "ws-test"}
    )
    assert version.status_code == 200, version.text
    # Seed commit is `feat(sections): create ...` -> one minor bump.
    assert version.json() == {"version": "0.1.0", "commit_count": 1}

    document = client.get(
        "/documents/projects/version-document/document", params={"workspace_id": "ws-test"}
    )
    assert document.status_code == 200, document.text
    saved = client.put(
        "/documents/projects/version-document/document",
        json={
            "workspace_id": "ws-test",
            "html": document.json()["html"],
            "base": document.json()["commit_sha"],
            "message": "fix(document): correct typo",
        },
    )
    assert saved.status_code == 200, saved.text

    version2 = client.get(
        "/documents/projects/version-document/version", params={"workspace_id": "ws-test"}
    )
    # `fix` bumps patch only; the metadata goes in the same commit.
    assert version2.json()["version"] == "0.1.1"
    assert version2.json()["commit_count"] == 2

    inserted = client.post(
        "/documents/projects/version-document/sections/insert",
        json={"workspace_id": "ws-test", "after_index": -1},
    )
    assert inserted.status_code == 200, inserted.text

    version3 = client.get(
        "/documents/projects/version-document/version", params={"workspace_id": "ws-test"}
    )
    # `feat(sections): insert section ...` resets patch and bumps minor.
    assert version3.json()["version"] == "0.2.0"

    missing = client.get(
        "/documents/projects/does-not-exist/version", params={"workspace_id": "ws-test"}
    )
    assert missing.status_code == 404


def test_history_tracks_version_per_commit(monkeypatch) -> None:
    sc = SourceControlService(InMemoryAdapter())
    client = _sections_client(monkeypatch, sc)
    created = client.post(
        "/documents/projects",
        json={
            "workspace_id": "ws-test",
            "title": "History version document",
            "slug": "history-version-document",
            "template_id": "article-light-v1",
        },
    )
    assert created.status_code == 200, created.text

    document = client.get(
        "/documents/projects/history-version-document/document", params={"workspace_id": "ws-test"}
    )
    assert document.status_code == 200, document.text
    saved = client.put(
        "/documents/projects/history-version-document/document",
        json={
            "workspace_id": "ws-test",
            "html": document.json()["html"],
            "base": document.json()["commit_sha"],
            "message": "fix(document): correct typo",
        },
    )
    assert saved.status_code == 200, saved.text

    inserted = client.post(
        "/documents/projects/history-version-document/sections/insert",
        json={"workspace_id": "ws-test", "after_index": -1},
    )
    assert inserted.status_code == 200, inserted.text

    version = client.get(
        "/documents/projects/history-version-document/version", params={"workspace_id": "ws-test"}
    )
    assert version.status_code == 200, version.text
    assert version.json()["version"] == "0.2.0"

    history = client.get(
        "/documents/projects/history-version-document/history", params={"workspace_id": "ws-test"}
    )
    assert history.status_code == 200, history.text
    commits = history.json()
    assert len(commits) >= 2

    # The branch tip's tracked version matches the document's current version.
    assert commits[0]["version"] == "0.2.0"

    # The oldest (seed) commit tracks the version as of its own point in
    # history, not the document's current version.
    seed = commits[-1]
    assert seed["message"].startswith("feat(sections): create")
    assert seed["version"] == "0.1.0"


def test_semver_from_commits_ignores_unrecognized_and_non_bumping_types() -> None:
    from naas_abi.apps.nexus.apps.api.app.services.documents.adapters.primary import (
        documents__primary_adapter__FastAPI as documents_module,
    )
    from naas_abi_core.services.source_control.SourceControlPorts import Commit

    # Oldest first for readability; the function itself expects newest-first
    # (it reverses), so build newest-first here to match the real contract.
    oldest_to_newest = [
        Commit(sha="1", message="Free-form message before the convention", author="a"),
        Commit(sha="2", message="feat(sections): create x", author="a"),
        Commit(sha="3", message="style(sections): reorder sections", author="a"),
        Commit(sha="4", message="fix(sections): replace text", author="a"),
        Commit(sha="5", message="feat(sections)!: breaking layout change", author="a"),
        Commit(sha="6", message="fix(sections): another fix", author="a"),
    ]
    newest_first = list(reversed(oldest_to_newest))
    assert documents_module._semver_from_commits(newest_first) == "0.2.1"


def test_versions_from_commits_tracks_running_total_per_commit() -> None:
    from naas_abi.apps.nexus.apps.api.app.services.documents.adapters.primary import (
        documents__primary_adapter__FastAPI as documents_module,
    )
    from naas_abi_core.services.source_control.SourceControlPorts import Commit

    oldest_to_newest = [
        Commit(sha="1", message="Free-form message before the convention", author="a"),
        Commit(sha="2", message="feat(sections): create x", author="a"),
        Commit(sha="3", message="style(sections): reorder sections", author="a"),
        Commit(sha="4", message="fix(sections): replace text", author="a"),
        Commit(sha="5", message="feat(sections)!: breaking layout change", author="a"),
        Commit(sha="6", message="fix(sections): another fix", author="a"),
    ]
    newest_first = list(reversed(oldest_to_newest))
    versions = documents_module._versions_from_commits(newest_first)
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


def test_a_documents_changes_are_the_workspaces_activity(monkeypatch, workspace_activity) -> None:
    client = _sections_client(monkeypatch, SourceControlService(InMemoryAdapter()))
    created = client.post(
        "/documents/projects",
        json={
            "workspace_id": "ws-test",
            "title": "Policy",
            "slug": "policy",
            "template_id": "article-light-v1",
        },
    )
    assert created.status_code == 200, created.text
    renamed = client.patch(
        "/documents/projects/policy", json={"workspace_id": "ws-test", "title": "Travel policy"}
    )
    assert renamed.status_code == 200, renamed.text

    assert [
        (e.workspace_id, e.action, e.resource_type, e.resource_id, e.summary)
        for e in workspace_activity.entries
    ] == [
        ("ws-test", "created", "documents", "policy", "Policy"),
        ("ws-test", "updated", "documents", "policy", "Renamed to Travel policy"),
    ]


def test_a_forge_without_user_accounts_serves_documents(monkeypatch) -> None:
    """A forge without user accounts (a GitHub App, a GitLab bot) has no account
    to make for the author: the routes write as before."""
    sc = SourceControlService(NoUserAccountsAdapter())
    client = _sections_client(monkeypatch, sc)
    base = "/documents/projects/bot-forge"
    workspace = {"workspace_id": "ws-test"}

    created = client.post(
        "/documents/projects",
        json={**workspace, "title": "Bot forge", "slug": "bot-forge"},
    )
    assert created.status_code == 200, created.text
    renamed = client.patch(base, json={**workspace, "title": "Renamed"})
    assert renamed.status_code == 200, renamed.text
    current = client.get(f"{base}/document", params=workspace)
    assert current.status_code == 200, current.text
    saved = client.put(
        f"{base}/document",
        json={
            **workspace,
            "html": current.json()["html"],
            "base": current.json()["commit_sha"],
        },
    )
    assert saved.status_code == 200, saved.text
    inserted = client.post(
        f"{base}/sections/insert", json={**workspace, "after_index": 0, "title": "More"}
    )
    assert inserted.status_code == 200, inserted.text
    applied = client.post(
        f"{base}/apply-template", json={**workspace, "template_id": "article-light-v1"}
    )
    assert applied.status_code == 200, applied.text
