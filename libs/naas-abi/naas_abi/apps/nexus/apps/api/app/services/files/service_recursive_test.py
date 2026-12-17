from __future__ import annotations

import os
import time

from naas_abi.apps.nexus.apps.api.app.services.files.service import FilesService
from naas_abi_core.services.object_storage.adapters.secondary.ObjectStorageSecondaryAdapterFS import (  # noqa: E501
    ObjectStorageSecondaryAdapterFS,
)
from naas_abi_core.services.object_storage.ObjectStorageService import ObjectStorageService


def _service(tmp_path) -> FilesService:
    return FilesService(
        storage=ObjectStorageService(ObjectStorageSecondaryAdapterFS(str(tmp_path)))
    )


def _touch(tmp_path, path: str, age_seconds: int) -> None:
    moment = time.time() - age_seconds
    os.utime(tmp_path / path, (moment, moment))


def _seed(tmp_path) -> FilesService:
    service = _service(tmp_path)
    for path, age in (
        ("drive/old.txt", 500),
        ("drive/a/mid.txt", 300),
        ("drive/a/b/new.txt", 10),
        ("drive/.hidden/secret.txt", 5),
        ("drive/a/.dot.txt", 4),
        ("other/outside.txt", 1),
    ):
        service.create_file(path=path, content="x", content_type="text/plain")
        _touch(tmp_path, path, age)
    service.create_folder(path="drive/empty")
    return service


def test_every_file_beneath_the_path_at_any_depth_and_no_folder(tmp_path) -> None:
    files, truncated = _seed(tmp_path).list_files_recursive("drive")
    assert truncated is False
    assert sorted(f.path for f in files) == [
        "drive/.hidden/secret.txt",
        "drive/a/.dot.txt",
        "drive/a/b/new.txt",
        "drive/a/mid.txt",
        "drive/old.txt",
    ]
    assert {f.type for f in files} == {"file"}
    assert all(f.modified is not None and f.size == 1 for f in files)


def test_hidden_files_and_folders_can_be_left_out(tmp_path) -> None:
    files, _ = _seed(tmp_path).list_files_recursive("drive", include_hidden=False)
    assert sorted(f.name for f in files) == ["mid.txt", "new.txt", "old.txt"]


def test_search_matches_the_file_name(tmp_path) -> None:
    files, _ = _seed(tmp_path).list_files_recursive("drive", search="NEW")
    assert [f.path for f in files] == ["drive/a/b/new.txt"]


def test_the_newest_first_paged_with_the_full_total(tmp_path) -> None:
    service = _seed(tmp_path)
    files, _ = service.list_files_recursive("drive", include_hidden=False)
    first = service.page_files(files, path="drive", sort_by="modified", sort_dir="desc", limit=2)
    assert first.total == 3
    assert [f.name for f in first.files] == ["new.txt", "mid.txt"]
    rest = service.page_files(
        files, path="drive", sort_by="modified", sort_dir="desc", limit=2, offset=2
    )
    assert [f.name for f in rest.files] == ["old.txt"]


def test_the_listing_stops_at_its_cap_and_says_so(tmp_path) -> None:
    files, truncated = _seed(tmp_path).list_files_recursive("drive", max_objects=2)
    assert truncated is True
    assert len(files) <= 3


def test_a_missing_folder_lists_nothing(tmp_path) -> None:
    assert _seed(tmp_path).list_files_recursive("nowhere") == ([], False)
