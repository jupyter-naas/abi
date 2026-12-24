"""A deck's images in the workspace drive (``operations/slides/<deck>/assets/``),
written and read by the Files rules, never in git."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from naas_abi.apps.nexus.apps.api.app.services.files.service import FilesService
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AuthzDenied
from naas_abi.apps.nexus.apps.api.app.services.slides import drive_assets
from naas_abi_core.services.object_storage.adapters.secondary.ObjectStorageSecondaryAdapterFS import (  # noqa: E501
    ObjectStorageSecondaryAdapterFS,
)
from naas_abi_core.services.object_storage.ObjectStorageService import (
    ObjectStorageService,
)

PNG = b"\x89PNG\r\n\x1a\n-image-"


def _user(user_id: str) -> SimpleNamespace:
    return SimpleNamespace(id=user_id, email=f"{user_id}@example.com", name=user_id)


@pytest.fixture
def files(tmp_path, monkeypatch) -> FilesService:
    placed: list[str] = []

    async def place(workspace_id: str) -> None:
        placed.append(workspace_id)

    monkeypatch.setattr(drive_assets, "ensure_workspace_drive_placed", place)
    return FilesService(ObjectStorageService(ObjectStorageSecondaryAdapterFS(str(tmp_path))))


@pytest.mark.asyncio
async def test_a_deck_image_is_written_read_and_listed_in_the_drive(team, files, tmp_path) -> None:
    saved = await drive_assets.save_deck_asset(
        _user("member"), "ws-1", "board-review", "hero.png", PNG, files
    )
    assert (
        saved.path == "naas_abi/workspace-drive/ws-1/operations/slides/board-review/assets/hero.png"
    )
    assert saved.content_type == "image/png"
    assert (
        tmp_path / "naas_abi/workspace-drive/ws-1/operations/slides/board-review/assets/hero.png"
    ).read_bytes() == PNG

    assert (
        await drive_assets.read_deck_asset(
            _user("viewer"), "ws-1", "board-review", "hero.png", files
        )
        == PNG
    )
    assert (
        await drive_assets.read_deck_asset(
            _user("viewer"), "ws-1", "board-review", "nope.png", files
        )
        is None
    )
    listed = await drive_assets.list_deck_assets(_user("viewer"), "ws-1", "board-review", files)
    assert [f.name for f in listed] == ["hero.png"]
    assert await drive_assets.list_deck_assets(_user("viewer"), "ws-1", "empty", files) == []


@pytest.mark.asyncio
async def test_the_files_rules_decide(team, files) -> None:
    with pytest.raises(AuthzDenied):
        await drive_assets.save_deck_asset(
            _user("viewer"), "ws-1", "board-review", "hero.png", PNG, files
        )
    with pytest.raises(AuthzDenied):
        await drive_assets.read_deck_asset(
            _user("stranger"), "ws-1", "board-review", "hero.png", files
        )


@pytest.mark.parametrize("name", ["../x.png", ".hidden", "a/b.png", ""])
@pytest.mark.asyncio
async def test_a_name_is_one_plain_file_name(team, files, name: str) -> None:
    with pytest.raises(ValueError):
        await drive_assets.save_deck_asset(_user("member"), "ws-1", "deck", name, PNG, files)
