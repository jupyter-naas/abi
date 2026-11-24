"""``POST /api/ontology/icons/upload`` and ``GET /api/ontology/icons/images/{name}``:
an icon image is read within its cap, recognised by its bytes, kept in the
workspace's drive within a quota and served to the workspace only (#904, B5)."""

from __future__ import annotations

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import User, get_current_user_required
from naas_abi.apps.nexus.apps.api.app.core import config
from naas_abi.apps.nexus.apps.api.app.services.ontology.adapters.primary import (
    ontology__primary_adapter__FastAPI as http,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.object_images_test import (
    PNG,
    Storage,
)
from naas_abi.apps.nexus.usage_limits_config import UsageLimitsConfig
from starlette.datastructures import UploadFile


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch, tmp_path):
    from naas_abi.apps.nexus.apps.api.app.services.graph.testing import knowledge_team

    with knowledge_team():
        yield from _world(monkeypatch, tmp_path)


def _world(monkeypatch: pytest.MonkeyPatch, tmp_path):
    storage = Storage()
    # Nothing is written to the API's own disk any more.
    monkeypatch.setattr(http, "OBJECT_IMAGE_DIR", tmp_path / "object-images")
    app = FastAPI()
    app.include_router(http.router, prefix="/api/ontology")

    def current_user(request: Request) -> User:
        return User.model_construct(id=request.headers["x-user"], email="u@example.com")

    app.dependency_overrides[get_current_user_required] = current_user
    app.dependency_overrides[http.get_object_storage] = lambda: storage
    yield TestClient(app), storage, tmp_path


def _upload(client: TestClient, content: bytes, name: str = "icon.png", user: str = "member"):
    return client.post(
        "/api/ontology/icons/upload?workspace_id=ws-1",
        files={"file": (name, content, "image/png")},
        headers={"x-user": user},
    )


def test_a_member_uploads_an_image_served_to_the_workspace_only(world) -> None:
    client, storage, disk = world

    uploaded = _upload(client, PNG)

    assert uploaded.status_code == 200, uploaded.text
    url = uploaded.json()["url"]
    assert url.startswith("/api/ontology/icons/images/") and url.endswith("?workspace_id=ws-1")
    assert not (disk / "object-images").exists()
    served = client.get(url, headers={"x-user": "viewer"})
    assert served.status_code == 200
    assert served.content == PNG
    assert served.headers["content-type"] == "image/png"
    assert served.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in served.headers["content-security-policy"]
    assert client.get(url, headers={"x-user": "stranger"}).status_code == 403


def test_a_viewer_may_not_upload(world) -> None:
    client, storage, _ = world

    assert _upload(client, PNG, user="viewer").status_code == 403
    assert storage.objects == {}


def test_a_non_image_with_a_png_name_is_refused(world) -> None:
    client, storage, _ = world

    response = _upload(client, b"<html><script>alert(1)</script></html>", "evil.png")

    assert response.status_code == 400
    assert storage.objects == {}


def test_a_6mb_upload_is_refused_without_reading_it_all(world, monkeypatch) -> None:
    client, storage, _ = world
    read: list[int] = []
    real_read = UploadFile.read

    async def counting_read(self, size: int = -1) -> bytes:
        chunk = await real_read(self, size)
        read.append(len(chunk))
        return chunk

    monkeypatch.setattr(UploadFile, "read", counting_read)
    big = PNG + b"\x00" * (20 * 1024 * 1024)

    response = _upload(client, big)

    assert response.status_code == 413
    assert sum(read) <= http.MAX_OBJECT_IMAGE_BYTES + 1024 * 1024
    assert all(size != len(big) for size in read)
    assert _upload(client, PNG + b"\x00" * (6 * 1024 * 1024)).status_code == 413
    assert storage.objects == {}


def test_past_the_quota_of_the_workspace_an_upload_is_refused(world, monkeypatch) -> None:
    client, storage, _ = world
    monkeypatch.setattr(
        config.settings, "usage_limits", UsageLimitsConfig(icon_images_per_workspace=1)
    )

    assert _upload(client, PNG).status_code == 200
    assert _upload(client, PNG).status_code == 200  # the same image takes no more room
    assert _upload(client, PNG + b"other").status_code == 429


def test_a_name_that_is_not_an_icon_image_is_not_found(world) -> None:
    client, _, _ = world

    response = client.get(
        "/api/ontology/icons/images/evil.html?workspace_id=ws-1", headers={"x-user": "member"}
    )

    assert response.status_code == 404
