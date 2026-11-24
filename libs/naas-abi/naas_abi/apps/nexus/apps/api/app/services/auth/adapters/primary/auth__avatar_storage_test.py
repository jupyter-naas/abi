from __future__ import annotations

import pytest
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary import (
    auth__primary_adapter__FastAPI as auth_adapter,
)
from naas_abi_core.services.object_storage.adapters.secondary.ObjectStorageSecondaryAdapterFS import (  # noqa: E501
    ObjectStorageSecondaryAdapterFS,
)
from naas_abi_core.services.object_storage.ObjectStoragePort import Exceptions
from naas_abi_core.services.object_storage.ObjectStorageService import ObjectStorageService

NEW = "naas_abi/nexus/avatars"
LEGACY = "nexus/avatars"


@pytest.fixture
def storage(tmp_path) -> ObjectStorageService:
    return ObjectStorageService(adapter=ObjectStorageSecondaryAdapterFS(base_path=str(tmp_path)))


def _exists(storage: ObjectStorageService, prefix: str, key: str) -> bool:
    try:
        storage.get_object(prefix, key)
        return True
    except Exceptions.ObjectNotFound:
        return False


def test_avatars_are_stored_under_naas_abi() -> None:
    assert auth_adapter.AVATAR_STORAGE_PREFIX == NEW
    assert auth_adapter.LEGACY_AVATAR_STORAGE_PREFIX == LEGACY


def test_an_avatar_is_read_from_the_new_location(storage: ObjectStorageService) -> None:
    storage.put_object(NEW, "user-1-a.png", b"new")
    assert auth_adapter._read_avatar(storage, "user-1-a.png") == b"new"


def test_a_legacy_avatar_is_served_and_nothing_is_written(storage: ObjectStorageService) -> None:
    """#904 An4: an anonymous read writes and deletes nothing in object storage."""
    storage.put_object(LEGACY, "user-1-a.png", b"old")
    writes: list[tuple] = []
    for name in ("put_object", "delete_object"):
        original = getattr(storage, name)

        def record(*args, _name=name, _original=original):
            writes.append((_name, *args))
            return _original(*args)

        setattr(storage, name, record)

    assert auth_adapter._read_avatar(storage, "user-1-a.png") == b"old"

    assert writes == []
    assert not _exists(storage, NEW, "user-1-a.png")


def test_legacy_avatars_are_moved_once_at_start(storage: ObjectStorageService) -> None:
    storage.put_object(LEGACY, "user-1-a.png", b"old")
    storage.put_object(LEGACY, "user-2-b.png", b"other")
    storage.put_object(NEW, "user-2-b.png", b"newer")

    assert auth_adapter.move_legacy_avatars(storage) == 2

    assert storage.get_object(NEW, "user-1-a.png") == b"old"
    # One already there is kept, the legacy copy goes.
    assert storage.get_object(NEW, "user-2-b.png") == b"newer"
    assert not _exists(storage, LEGACY, "user-1-a.png")
    assert not _exists(storage, LEGACY, "user-2-b.png")
    assert auth_adapter.move_legacy_avatars(storage) == 0


def test_a_missing_avatar_is_not_found(storage: ObjectStorageService) -> None:
    with pytest.raises(Exceptions.ObjectNotFound):
        auth_adapter._read_avatar(storage, "nobody.png")


def test_deleting_an_avatar_clears_both_locations(storage: ObjectStorageService) -> None:
    storage.put_object(NEW, "user-1-a.png", b"new")
    storage.put_object(LEGACY, "user-1-a.png", b"old")

    auth_adapter._delete_old_avatar(storage, "/api/auth/avatar/user-1-a.png")

    assert not _exists(storage, NEW, "user-1-a.png")
    assert not _exists(storage, LEGACY, "user-1-a.png")


def test_drive_pictures_are_never_deleted_as_legacy(storage: ObjectStorageService) -> None:
    storage.put_object(NEW, "user-1?v=abc", b"kept")

    auth_adapter._delete_old_avatar(storage, "/api/auth/avatar/user/user-1?v=abc")

    assert _exists(storage, NEW, "user-1?v=abc")


def test_each_organization_picture_is_served_from_its_own_file(
    storage: ObjectStorageService,
) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    drive = "naas_abi/my-drive/user-1/.settings/avatar"
    storage.put_object(drive, "avatar_org_org-a.png", b"from-a")
    storage.put_object(drive, "avatar_org_org-b.png", b"from-b")
    app = FastAPI()
    app.include_router(auth_adapter.router)
    app.dependency_overrides[auth_adapter._get_object_storage] = lambda: storage
    client = TestClient(app)

    from naas_abi.apps.nexus.apps.api.app.services.files.drives.utils.versioned_files import (
        digest,
    )

    a, b = digest(b"from-a")[:12], digest(b"from-b")[:12]
    assert client.get(f"/avatar/user/user-1/org/org-a?v={a}").content == b"from-a"
    assert client.get(f"/avatar/user/user-1/org/org-b?v={b}").content == b"from-b"
    assert client.get(f"/avatar/user/user-1/org/org-c?v={a}").status_code == 404
    assert client.get(f"/avatar/user/user-1/org/..%2Fx?v={a}").status_code == 404


def _avatar_client(storage: ObjectStorageService):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.include_router(auth_adapter.router)
    app.dependency_overrides[auth_adapter._get_object_storage] = lambda: storage
    return TestClient(app)


@pytest.mark.parametrize(
    ("basename", "path"),
    [
        ("avatar", "/avatar/user/user-1"),
        ("avatar_org", "/avatar/user/user-1/org"),
        ("avatar_org_org-a", "/avatar/user/user-1/org/org-a"),
    ],
)
def test_a_picture_is_served_only_by_its_stored_url(
    storage: ObjectStorageService, basename: str, path: str
) -> None:
    """#904 An4: knowing a user id is not enough to fetch their picture; the URL
    Nexus stored (and shows to those who see the person) carries its digest."""
    from naas_abi.apps.nexus.apps.api.app.services.files.drives.utils.versioned_files import (
        digest,
    )

    storage.put_object("naas_abi/my-drive/user-1/.settings/avatar", f"{basename}.png", b"face")
    client = _avatar_client(storage)
    v = digest(b"face")[:12]

    assert client.get(f"{path}?v={v}").content == b"face"
    assert client.get(path).status_code == 404
    assert client.get(f"{path}?v=000000000000").status_code == 404
    assert client.get(f"{path}?v={digest(b'face')}").status_code == 404


def test_one_bad_legacy_entry_does_not_stop_the_move(storage: ObjectStorageService) -> None:
    """A folder entry, a file another process moved meanwhile, a write that
    fails: each is skipped and logged, the others move, and only real moves count."""
    storage.put_object(LEGACY, "user-1-a.png", b"one")
    storage.put_object(LEGACY, "user-3-c.png", b"three")
    storage.put_object(f"{LEGACY}/folder", "inner.png", b"nested")
    listed = storage.list_objects(LEGACY)
    real_list = storage.list_objects
    real_put = storage.put_object

    def list_objects(prefix="", queue=None):
        if prefix == LEGACY:
            # As if another process took user-2 between the listing and the read.
            return [*listed, f"{LEGACY}/user-2-gone.png"]
        return real_list(prefix, queue)

    def put_object(prefix, key, content):
        if key == "user-1-a.png":
            raise OSError("storage refused the write")
        return real_put(prefix, key, content)

    storage.list_objects = list_objects  # type: ignore[method-assign]
    storage.put_object = put_object  # type: ignore[method-assign]

    assert auth_adapter.move_legacy_avatars(storage) == 1

    assert storage.get_object(NEW, "user-3-c.png") == b"three"
    assert not _exists(storage, LEGACY, "user-3-c.png")
    # The one that could not be written stays where it is, still served from there.
    assert _exists(storage, LEGACY, "user-1-a.png")
    assert _exists(storage, f"{LEGACY}/folder", "inner.png")
