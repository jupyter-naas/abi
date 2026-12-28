"""Two writers on one document: only one save lands (#1301)."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
    User,
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.core.database import get_db
from naas_abi.apps.nexus.apps.api.app.services.documents.adapters.primary import (
    documents__primary_adapter__FastAPI as api,
)
from naas_abi_core.services.source_control.adapters.secondary.InMemoryAdapter import (
    InMemoryAdapter,
)
from naas_abi_core.services.source_control.adapters.secondary.LocalGitAdapter import (
    LocalGitAdapter,
)
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)

pytestmark = pytest.mark.usefixtures("engine_iam")

WS = {"workspace_id": "ws-test"}
ITEM = "/documents/projects/shared"
CONTENT = f"{ITEM}/document"


@pytest.fixture(autouse=True)
def _workspaces(team):
    scope = team.workspace("org-1", "ws-test")
    team.grant("user-1", "owner", scope)
    team.grant("viewer", "viewer", scope)


@pytest.fixture(params=["local_git", "in_memory"])
def source_control(request, tmp_path) -> SourceControlService:
    if request.param == "in_memory":
        return SourceControlService(InMemoryAdapter())
    return SourceControlService(LocalGitAdapter(repos_root=str(tmp_path / "git")))


@pytest.fixture
def mirrored(monkeypatch) -> list[str]:
    """What reached the sidecar copy."""
    written: list[str] = []

    async def bound(*_args, **_kwargs):
        return "http://sidecar", "secret"

    def write(_base, _secret, *, document_path: str, html: str) -> bool:
        written.append(html)
        return True

    monkeypatch.setattr(api, "lookup_documents_sidecar", bound)
    monkeypatch.setattr(api, "_write_document_via_sidecar", write)
    return written


def _client(monkeypatch, source_control, user_id: str = "user-1") -> TestClient:
    app = FastAPI()
    app.state.source_control = source_control
    app.include_router(api.router, prefix="/documents")
    app.dependency_overrides[get_current_user_required] = lambda: User.model_construct(
        id=user_id, email=f"{user_id}@example.com", name=user_id
    )

    async def _no_db():
        yield None

    app.dependency_overrides[get_db] = _no_db
    monkeypatch.setattr(api, "_get_coding_environment", lambda _request: None)
    return TestClient(app)


@pytest.fixture
def client(monkeypatch, source_control, mirrored) -> TestClient:
    client = _client(monkeypatch, source_control)
    created = client.post("/documents/projects", json={**WS, "title": "Shared", "slug": "shared"})
    assert created.status_code == 200, created.text
    return client


def _read(client: TestClient) -> dict:
    response = client.get(CONTENT, params=WS)
    assert response.status_code == 200, response.text
    return response.json()


def _save(client: TestClient, html: str, base: str):
    return client.put(CONTENT, json={**WS, "html": html, "base": base})


def _edited(html: str, mark: str) -> str:
    return html.replace("</body>", f"<!-- {mark} --></body>")


def test_the_second_save_from_the_same_revision_is_refused(client, mirrored) -> None:
    opened = _read(client)
    first = _save(client, _edited(opened["html"], "alice"), opened["commit_sha"])
    assert first.status_code == 200, first.text
    assert first.json()["commit_sha"] == _read(client)["commit_sha"]

    second = _save(client, _edited(opened["html"], "bob"), opened["commit_sha"])

    assert second.status_code == 409, second.text
    detail = second.json()["detail"]
    assert detail["conflict"] is True
    assert detail["base"] == first.json()["commit_sha"]
    assert "alice" in _read(client)["html"]
    assert len(mirrored) == 1 and "alice" in mirrored[0]


def test_a_refused_save_lands_on_the_revision_the_conflict_names(client) -> None:
    opened = _read(client)
    _save(client, _edited(opened["html"], "alice"), opened["commit_sha"])
    refused = _save(client, _edited(opened["html"], "bob"), opened["commit_sha"])

    kept = _save(client, _edited(opened["html"], "bob"), refused.json()["detail"]["base"])

    assert kept.status_code == 200, kept.text
    assert "bob" in _read(client)["html"]


def test_saves_racing_on_one_revision_land_once(client) -> None:
    opened = _read(client)
    with ThreadPoolExecutor(4) as pool:
        codes = list(
            pool.map(
                lambda n: (
                    _save(
                        client, _edited(opened["html"], f"writer-{n}"), opened["commit_sha"]
                    ).status_code
                ),
                range(4),
            )
        )
    assert sorted(codes) == [200, 409, 409, 409]


def test_a_save_names_its_revision(client) -> None:
    html = _read(client)["html"]
    assert client.put(CONTENT, json={**WS, "html": html}).status_code == 422
    assert _save(client, html, "not-a-commit").status_code == 422
    # A commit the project never had: nothing to compare with, so nothing is written.
    assert _save(client, _edited(html, "bob"), "f" * 40).status_code == 409


def test_a_rename_is_no_conflict_and_is_kept(client) -> None:
    opened = _read(client)
    assert client.patch(ITEM, json={**WS, "title": "Renamed"}).status_code == 200

    saved = _save(client, _edited(opened["html"], "alice"), opened["commit_sha"])

    assert saved.status_code == 200, saved.text
    project = client.get(ITEM, params=WS).json()
    assert project["title"] == "Renamed"
    assert project["commit_sha"] == saved.json()["commit_sha"]


def test_a_rename_keeps_the_content_saved_while_it_ran(client, source_control, monkeypatch) -> None:
    """The settings write loses the race: it is made again on the newer content."""
    opened = _read(client)
    write = source_control.upsert_files
    raced: list[bool] = []

    def upsert_files(**kwargs):
        if not raced:
            raced.append(True)
            assert (
                _save(client, _edited(opened["html"], "alice"), opened["commit_sha"]).status_code
                == 200
            )
        return write(**kwargs)

    monkeypatch.setattr(source_control, "upsert_files", upsert_files)
    renamed = client.patch(ITEM, json={**WS, "title": "Renamed"})

    assert renamed.status_code == 200, renamed.text
    assert "alice" in _read(client)["html"]
    assert client.get(ITEM, params=WS).json()["title"] == "Renamed"


def test_an_action_on_an_older_revision_is_refused(client, mirrored) -> None:
    opened = _read(client)
    _save(client, _edited(opened["html"], "alice"), opened["commit_sha"])
    template = client.get(ITEM, params=WS).json()["template_id"]
    for path, body in (
        ("sections/duplicate", {"index": 0}),
        ("apply-template", {"template_id": template}),
    ):
        stale = client.post(f"{ITEM}/{path}", json={**WS, **body, "base": opened["commit_sha"]})
        assert stale.status_code == 409, stale.text
        assert stale.json()["detail"]["conflict"] is True
    assert "alice" in _read(client)["html"]
    assert len(mirrored) == 1

    now = client.post(f"{ITEM}/sections/duplicate", json={**WS, "index": 0})
    assert now.status_code == 200, now.text
    assert now.json()["commit_sha"] == _read(client)["commit_sha"]


def test_a_save_is_one_commit_with_its_settings(client, source_control) -> None:
    opened = _read(client)
    before = len(client.get(f"{ITEM}/history", params=WS).json())
    saved = _save(client, _edited(opened["html"], "alice"), opened["commit_sha"]).json()

    assert len(client.get(f"{ITEM}/history", params=WS).json()) == before + 1
    settings = source_control.get_file(
        repo_id=api._repo_id(),
        path="documents/ws-test/shared/project.json",
        ref=saved["commit_sha"],
    )
    assert json.loads(settings.text)["updated_at"]


def test_a_rename_command_is_one_commit_with_its_heading(client) -> None:
    opened = _read(client)
    before = len(client.get(f"{ITEM}/history", params=WS).json())

    renamed = client.post(
        f"{ITEM}/commands",
        json={
            **WS,
            "base": opened["commit_sha"],
            "requests": [{"type": "rename_document", "title": "Annual report"}],
        },
    )

    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["project_renamed"] is True
    (listed,) = client.get("/documents/projects", params=WS).json()
    assert listed["title"] == "Annual report"
    assert renamed.json()["commit_sha"] == _read(client)["commit_sha"]
    assert len(client.get(f"{ITEM}/history", params=WS).json()) == before + 1


def test_a_viewer_still_cannot_save(client, monkeypatch, source_control) -> None:
    opened = _read(client)
    viewer = _client(monkeypatch, source_control, "viewer")
    refused = _save(viewer, _edited(opened["html"], "viewer"), opened["commit_sha"])
    assert refused.status_code == 403, refused.text
    assert _read(client) == opened
