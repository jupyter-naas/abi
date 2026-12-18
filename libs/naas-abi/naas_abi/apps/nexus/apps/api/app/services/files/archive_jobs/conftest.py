"""Fixtures of the prepared archives: a folder in a storage on disk, the service on
the memory store, a clock the test moves."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta

import pytest
from naas_abi.apps.nexus.apps.api.app.services.files.archive_jobs.adapters.secondary.memory import (  # noqa: E501
    InMemoryArchiveJobStore,
)
from naas_abi.apps.nexus.apps.api.app.services.files.archive_jobs.adapters.secondary.object_storage_exports import (  # noqa: E501
    ObjectStorageArchiveExports,
)
from naas_abi.apps.nexus.apps.api.app.services.files.archive_jobs.service import (
    ArchiveJobService,
    PreparedArchiveSettings,
)
from naas_abi.apps.nexus.apps.api.app.services.files.files__schema import ArchiveLimits
from naas_abi.apps.nexus.apps.api.app.services.files.service import FilesService
from naas_abi_core.services.object_storage.adapters.secondary.ObjectStorageSecondaryAdapterFS import (  # noqa: E501
    ObjectStorageSecondaryAdapterFS,
)
from naas_abi_core.services.object_storage.ObjectStorageService import ObjectStorageService

DRIVE = "naas_abi/workspace-drive/ws-1"
FOLDER = f"{DRIVE}/reports"
T0 = datetime(2026, 12, 4, 9, 0, 0)

FILES = {
    "readme.md": b"# reports",
    "q1/summary.txt": b"q1" * 100,
    "q1/data/rows.csv": b"a,b\n" * 1000,
    "q2/summary.txt": b"q2" * 100,
}


class Clock:
    def __init__(self, now: datetime = T0) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta: float) -> None:
        self.now += timedelta(**delta)


@pytest.fixture
def storage(tmp_path) -> ObjectStorageService:
    store = ObjectStorageService(ObjectStorageSecondaryAdapterFS(str(tmp_path / "storage")))
    for name, data in FILES.items():
        prefix, _, key = f"{FOLDER}/{name}".rpartition("/")
        store.put_object(prefix, key, data)
    return store


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def make_service(storage, clock) -> Callable[..., ArchiveJobService]:
    def make(
        *,
        store=None,
        max_files: int = 1000,
        max_bytes: int = 10**9,
        **settings,
    ) -> ArchiveJobService:
        ids = iter(f"job-{i}" for i in range(1, 1000))
        return ArchiveJobService(
            store or InMemoryArchiveJobStore(),
            ObjectStorageArchiveExports(storage),
            FilesService(
                storage=storage,
                archive_limits=ArchiveLimits(
                    max_files=max_files, max_bytes=max_bytes, prepared=True
                ),
            ),
            PreparedArchiveSettings(**settings),
            clock=clock,
            new_id=lambda: next(ids),
        )

    return make
