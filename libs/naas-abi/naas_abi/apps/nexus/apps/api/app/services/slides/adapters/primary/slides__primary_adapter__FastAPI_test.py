"""Unit tests for Slides helpers (no live Forgejo)."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
    User,
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.core.config import SlidesTemplateSourceConfig
from naas_abi.apps.nexus.apps.api.app.core.database import get_db
from naas_abi.apps.nexus.apps.api.app.services.slides import templates as slides_templates
from naas_abi.apps.nexus.apps.api.app.services.slides.adapters.primary import (
    slides__primary_adapter__FastAPI as slides_api,
)
from naas_abi.apps.nexus.apps.api.app.services.slides.adapters.primary.slides__primary_adapter__FastAPI import (
    _friendly_git_detail,
    _is_git_write_race,
    _slugify,
    _source_control_http_error,
)
from naas_abi.apps.nexus.slides.theme import default_theme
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


def _write_template_dir(directory: Path, stem: str, name: str) -> Path:
    """One base template: a folder holding its theme.json."""
    folder = directory / stem
    folder.mkdir(parents=True, exist_ok=True)
    theme = default_theme().to_json()
    (folder / "theme.json").write_text(
        json.dumps({**theme, "id": f"{stem}-theme", "name": name}), encoding="utf-8"
    )
    return directory


def _configure_sources(monkeypatch, *sources: tuple[str, Path]) -> None:
    monkeypatch.setattr(
        slides_templates.settings,
        "slides_template_sources",
        [
            SlidesTemplateSourceConfig(namespace=namespace, path=str(path))
            for namespace, path in sources
        ],
        raising=False,
    )


def _ids() -> list[str]:
    return [t.id for t in slides_templates.list_templates()]


def test_templates_need_no_configured_source(monkeypatch) -> None:
    """The zero-config install has ABI's default template, the base layouts on the
    built-in theme; no seed deck remains."""
    _configure_sources(monkeypatch)
    assert _ids() == ["abi/default"]
    (row,) = slides_templates.picker_templates()
    assert row["id"] == "abi/default"
    assert row["source"] == "abi"
    assert row["is_default"] is True
    assert row["preview_bg"] == "#ffffff"


def test_a_configured_source_adds_its_own_namespace(tmp_path, monkeypatch) -> None:
    """A source names itself, so ABI never spells a consumer's name."""
    directory = _write_template_dir(tmp_path / "acme", "house", "Acme House")
    _configure_sources(monkeypatch, ("acme", directory))
    assert _ids() == ["abi/default", "acme/house"]
    template = slides_templates.find_template("acme/house")
    assert (template.name, template.theme_id, template.origin) == (
        "Acme House",
        "house-theme",
        str(directory / "house"),
    )


def test_configured_sources_do_not_leak_into_each_other(tmp_path, monkeypatch) -> None:
    _configure_sources(
        monkeypatch,
        ("acme", _write_template_dir(tmp_path / "a", "house", "Acme House")),
        ("globex", _write_template_dir(tmp_path / "g", "house", "Globex House")),
    )
    assert slides_templates.find_template("acme/house").name == "Acme House"
    assert slides_templates.find_template("globex/house").name == "Globex House"
    with pytest.raises(slides_templates.UnknownTemplateError):
        slides_templates.find_template("abi/house")
    with pytest.raises(slides_templates.UnknownTemplateError):
        slides_templates.find_template("nobody/default")


def test_the_default_and_hidden_templates_are_settings(tmp_path, monkeypatch) -> None:
    """As Documents: slides_default_template_id flags the default; a hidden id leaves
    the picker; an unknown default falls back on ABI's."""
    _configure_sources(monkeypatch, ("acme", _write_template_dir(tmp_path, "house", "House")))
    monkeypatch.setattr(
        slides_templates.settings, "slides_default_template_id", "acme/house", raising=False
    )
    assert slides_templates.default_template_id() == "acme/house"
    rows = slides_templates.picker_templates()
    assert [(r["id"], r["is_default"]) for r in rows] == [
        ("abi/default", False),
        ("acme/house", True),
    ]
    monkeypatch.setattr(
        slides_templates.settings, "slides_hidden_template_ids", ["default"], raising=False
    )
    assert [r["id"] for r in slides_templates.picker_templates()] == ["acme/house"]
    monkeypatch.setattr(
        slides_templates.settings, "slides_default_template_id", "acme/nope", raising=False
    )
    assert slides_templates.default_template_id() == "abi/default"


def test_the_default_template_takes_the_workspaces_theme(tmp_path, monkeypatch) -> None:
    """A new deck on abi/default starts on the organization's theme (#2203); a
    tenant's template keeps its own."""
    _configure_sources(monkeypatch, ("acme", _write_template_dir(tmp_path, "house", "House")))
    org = default_theme().model_copy(update={"id": "org-1", "name": "Acme"})
    default = slides_templates.on_theme(slides_templates.find_template("abi/default"), org)
    assert default.theme_id == "org-1"
    house = slides_templates.on_theme(slides_templates.find_template("acme/house"), org)
    assert house.theme_id == "house-theme"
    deck = slides_templates.starter_deck("Q3", default)
    assert deck["theme"] == "org-1"
    from naas_abi.apps.nexus.slides.render import render_deck_html

    assert 'data-slides-theme="org-1"' in render_deck_html(deck, default.theme)


@pytest.mark.parametrize("namespace", ["abi", "ABI", "with space", "", "under_score"])
def test_a_source_namespace_is_refused_at_config_time(namespace: str) -> None:
    """``abi`` is ABI's own namespace, and a namespace that is not a kebab slug cannot
    round-trip through a template id: both fail the boot, where the message names
    the field."""
    with pytest.raises(ValidationError):
        SlidesTemplateSourceConfig(namespace=namespace, path="templates")


def test_a_missing_source_directory_does_not_hide_the_default(tmp_path, monkeypatch) -> None:
    _configure_sources(monkeypatch, ("acme", tmp_path / "does-not-exist"))
    assert _ids() == ["abi/default"]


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


def _save_title(client: TestClient, slug: str, title: str, message: str):
    """Set the cover's title through PUT /document, on the version read."""
    read = client.get(f"/slides/projects/{slug}/document", params={"workspace_id": "ws-test"})
    assert read.status_code == 200, read.text
    document = read.json()["document"]
    document["slides"][0]["slots"]["title"] = title
    return client.put(
        f"/slides/projects/{slug}/document",
        json={
            "workspace_id": "ws-test",
            "document": document,
            "base": read.json()["commit_sha"],
            "message": message,
        },
    )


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
        },
    )
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["slug"] == "untitled-local"
    assert body["deck_path"] == "slides/untitled-local/deck.json"
    assert body["branch"] == "slides/untitled-local"
    assert body["repo_id"] == "abi/ws-test"
    assert (body["legacy"], body["read_only"]) == (False, False)
    assert body["archived"] is False
    listed2 = client.get("/slides/projects", params={"workspace_id": "ws-test"})
    assert listed2.status_code == 200, listed2.text
    assert "untitled-local" in [p["slug"] for p in listed2.json()]
    templates = client.get("/slides/templates", params={"workspace_id": "ws-test"})
    assert templates.status_code == 200, templates.text
    assert [(t["id"], t["is_default"]) for t in templates.json()] == [("abi/default", True)]
    # A new deck is deck.json, a cover holding its title, in one commit; its HTML
    # is its render, never stored.
    deck = client.get("/slides/projects/untitled-local/deck", params={"workspace_id": "ws-test"})
    assert deck.status_code == 200, deck.text
    html = deck.json()["html"]
    assert 'data-layout="cover"' in html and "Untitled presentation" in html
    assert "<script" not in html and "deck-menubar" not in html
    assert deck.json()["read_only"] is False
    document = client.get(
        "/slides/projects/untitled-local/document", params={"workspace_id": "ws-test"}
    )
    assert document.status_code == 200, document.text
    assert document.json()["document"]["slides"] == [
        {"id": "s1", "layout": "cover", "slots": {"title": "Untitled presentation"}}
    ]
    assert document.json()["commit_sha"] == body["commit_sha"]
    tree = client.get("/slides/projects/untitled-local/tree", params={"workspace_id": "ws-test"})
    files = {e["path"].rsplit("/", 1)[-1] for e in tree.json()["entries"]}
    assert files == {"deck.json", "project.json"}, tree.text
    proj = client.get("/slides/projects/untitled-local", params={"workspace_id": "ws-test"})
    assert proj.json()["template_id"] == "abi/default"
    applied = client.post(
        "/slides/projects/untitled-local/apply-template",
        json={"workspace_id": "ws-test", "template_id": "default"},
    )
    assert applied.status_code == 200, applied.text
    assert 'data-slides-theme="default"' in applied.json()["html"]
    unknown = client.post(
        "/slides/projects",
        json={"workspace_id": "ws-test", "title": "X", "template_id": "abi/minimal-light-v1"},
    )
    assert unknown.status_code == 422, unknown.text


def test_patch_project_renames_and_archives_without_changing_slug(monkeypatch) -> None:
    sc = SourceControlService(InMemoryAdapter())
    client = _slides_client(monkeypatch, sc)
    created = client.post(
        "/slides/projects",
        json={
            "workspace_id": "ws-test",
            "title": "Untitled presentation",
            "slug": "untitled-patch",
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
    assert renamed.json()["deck_path"] == "slides/untitled-patch/deck.json"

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


def test_slide_mutations_insert_delete_duplicate_reorder(monkeypatch) -> None:
    sc = SourceControlService(InMemoryAdapter())
    client = _slides_client(monkeypatch, sc)
    created = client.post(
        "/slides/projects",
        json={
            "workspace_id": "ws-test",
            "title": "Mutation deck",
            "slug": "mutation-deck",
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
    assert start["section_count"] >= 1
    n = start["section_count"]

    # The old layout names still map ("content" is one-column), and a slide's
    # required slots come with it, or the insert is refused with the report.
    refused = client.post(
        "/slides/projects/mutation-deck/slides/insert",
        json={"workspace_id": "ws-test", "after_index": 0, "layout": "content", "title": "Risks"},
    )
    assert refused.status_code == 422, refused.text
    assert [v["rule"] for v in refused.json()["detail"]["report"]["violations"]] == ["required"]
    inserted = client.post(
        "/slides/projects/mutation-deck/slides/insert",
        json={
            "workspace_id": "ws-test",
            "after_index": 0,
            "layout": "content",
            "title": "Risks",
            "slots": {"body": "Supply and pricing."},
        },
    )
    assert inserted.status_code == 200, inserted.text
    body = inserted.json()
    assert body["ok"] is True
    assert body["section_index"] == 1
    assert body["section_count"] == n + 1
    assert body["ids"] == ["s1", "s2"]
    assert "Risks" in (body.get("html") or "")
    assert any(s.get("title") == "Risks" for s in body["slides"])
    client.post(
        "/slides/projects/mutation-deck/slides/insert",
        json={
            "workspace_id": "ws-test",
            "after_index": -1,
            "layout": "one-column",
            "title": "Next steps",
            "slots": {"body": "Hire two engineers."},
        },
    ).raise_for_status()

    # Slide titles are unique: a plain copy is refused with the report.
    duplicated = client.post(
        "/slides/projects/mutation-deck/slides/duplicate",
        json={"workspace_id": "ws-test", "index": 1},
    )
    assert duplicated.status_code == 422, duplicated.text
    assert "unique-title" in {
        v["rule"] for v in duplicated.json()["detail"]["report"]["violations"]
    }

    reordered = client.post(
        "/slides/projects/mutation-deck/slides/reorder",
        json={"workspace_id": "ws-test", "from_index": 1, "to_index": 2},
    )
    assert reordered.status_code == 200, reordered.text
    assert reordered.json()["section_index"] == 2
    assert reordered.json()["ids"] == ["s1", "s3", "s2"]

    deleted = client.post(
        "/slides/projects/mutation-deck/slides/delete",
        json={"workspace_id": "ws-test", "index": 1},
    )
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["section_count"] == n + 1
    assert deleted.json()["ids"] == ["s1", "s2"]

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
    assert "last one" in last.json()["detail"].lower()


def test_history_uses_conventional_commits_and_diff_resolves_head(monkeypatch) -> None:
    sc = SourceControlService(InMemoryAdapter())
    client = _slides_client(monkeypatch, sc)
    created = client.post(
        "/slides/projects",
        json={
            "workspace_id": "ws-test",
            "title": "Diff deck",
            "slug": "diff-deck",
        },
    )
    assert created.status_code == 200, created.text
    base_sha = created.json()["commit_sha"]
    assert base_sha

    history = client.get("/slides/projects/diff-deck/history", params={"workspace_id": "ws-test"})
    assert history.status_code == 200, history.text
    assert history.json()[0]["message"].startswith("feat(slides): create")

    saved = _save_title(client, "diff-deck", "Diff deck, tweaked", "made a copy tweak")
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
        },
    )
    assert created.status_code == 200, created.text

    version = client.get(
        "/slides/projects/version-deck/version", params={"workspace_id": "ws-test"}
    )
    assert version.status_code == 200, version.text
    # Seed commit is `feat(slides): create ...` -> one minor bump.
    assert version.json() == {"version": "0.1.0", "commit_count": 1}

    saved = _save_title(client, "version-deck", "Version deck v2", "fix(deck): correct typo")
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
        json={"workspace_id": "ws-test", "after_index": -1, "title": "Q", "slots": {"body": "A"}},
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
        },
    )
    assert created.status_code == 200, created.text

    saved = _save_title(client, "history-version-deck", "History v2", "fix(deck): correct typo")
    assert saved.status_code == 200, saved.text

    inserted = client.post(
        "/slides/projects/history-version-deck/slides/insert",
        json={"workspace_id": "ws-test", "after_index": -1, "title": "Q", "slots": {"body": "A"}},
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
        },
    )
    assert created.status_code == 200, created.text
    inserted = client.post(
        "/slides/projects/board-deck/slides/insert",
        json={
            "workspace_id": "ws-test",
            "after_index": 0,
            "layout": "content",
            "title": "Risks",
            "slots": {"body": "Supply."},
        },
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
