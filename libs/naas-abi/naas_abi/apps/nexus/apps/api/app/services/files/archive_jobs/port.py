"""Folder archives prepared in the background (#1786 S2).

A folder past the limits of a download built while the client waits (S1) is
prepared as a job: the API checks the caller may read it and plans it (one
listing), a worker builds the zip into object storage, off the API's event loop
and outside request handling, and the owner downloads it until it expires.

Three ports, so each part can be replaced on its own:

* ``ArchiveJobStorePort``: the jobs, in the Nexus database (``sql.py``) or in
  memory (``memory.py``, tests). Every call is one short transaction: no
  connection is held across storage I/O.
* ``ArchiveExportsPort``: where the zips are kept (``object_storage_exports.py``,
  under ``naas_abi/.exports/<user_id>/<job_id>.zip``). Synchronous: storage I/O,
  called from worker threads only.
* ``ArchiveRunnerPort``: who builds them. Today a worker in each API process
  (``in_process_runner.py``: its own small thread pool, jobs claimed from the
  store); an engine-side worker (#1789) can take its place and claim from the
  same store.

Lifecycle: ``pending`` (queued) → ``running`` → ``ready`` | ``failed`` |
``cancelled``; a finished job is ``expired`` once its ``expires_at`` passed and
the purge removed its zip.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterator
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime
from typing import BinaryIO

from naas_abi.apps.nexus.apps.api.app.services.files.files__schema import FilesDomainError

PENDING = "pending"
RUNNING = "running"
READY = "ready"
FAILED = "failed"
CANCELLED = "cancelled"
EXPIRED = "expired"
STATUSES = (PENDING, RUNNING, READY, FAILED, CANCELLED, EXPIRED)
# Waiting or being built: what the per-person cap counts, what a cancel stops.
IN_FLIGHT = (PENDING, RUNNING)
# Over, and kept until ``expires_at``.
FINISHED = (READY, FAILED, CANCELLED)

# Why a job failed (``error_code``): the web words each one.
ERROR_TOO_LARGE = "archive_too_large"  # the folder grew past the limits since it was asked
ERROR_NOT_FOUND = "folder_not_found"  # the folder is gone
ERROR_READ = "read_failed"  # a file of the folder could not be read
ERROR_STORAGE = "storage_failed"  # the zip could not be written
ERROR_INTERRUPTED = "interrupted"  # its worker stopped (a restart) before it finished


@dataclass(frozen=True)
class ArchiveJob:
    """A folder archive asked for by ``user_id``. Datetimes are naive UTC."""

    id: str
    user_id: str
    workspace_id: str | None
    scope: str
    # The folder's storage path (the scope's root included), as authorized.
    path: str
    # The zip's name: the folder's, ``<folder>.zip``.
    filename: str
    status: str
    file_count: int
    total_bytes: int
    done_files: int
    done_bytes: int
    created_at: datetime
    updated_at: datetime
    # Where the zip is written: an ``ArchiveExportsPort`` key.
    storage_key: str
    # The zip's own size, once it is ready.
    archive_bytes: int | None = None
    error_code: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    expires_at: datetime | None = None

    @property
    def in_flight(self) -> bool:
        return self.status in IN_FLIGHT


class ArchiveJobNotFoundError(FilesDomainError):
    """No such job for this person (another person's is not found either)."""


class ArchiveBusyError(FilesDomainError):
    """The person has ``max_per_user`` archives waiting or being built."""

    code = "archive_busy"

    def __init__(self, *, in_flight: int, max_per_user: int) -> None:
        self.in_flight = in_flight
        self.max_per_user = max_per_user
        archives = "archive" if max_per_user == 1 else "archives"
        super().__init__(
            f"You already have {in_flight} {archives} being prepared (at most "
            f"{max_per_user}). Wait for one to finish, or cancel it, then try again."
        )


class ArchiveExpiredError(FilesDomainError):
    """The archive was kept until its ``expires_at``, and is gone."""

    code = "archive_expired"


class ArchiveNotReadyError(FilesDomainError):
    """The archive is not (or no longer) there to download: still being built,
    failed, or cancelled."""

    code = "archive_not_ready"

    def __init__(self, status: str) -> None:
        self.status = status
        super().__init__(
            "This archive is still being prepared."
            if status in IN_FLIGHT
            else f"This archive is not available ({status})."
        )


class ArchiveJobStorePort(ABC):
    """The jobs. Each method is one short transaction."""

    @abstractmethod
    async def create(self, job: ArchiveJob) -> None: ...

    @abstractmethod
    async def get(self, job_id: str) -> ArchiveJob | None: ...

    @abstractmethod
    async def list_for_user(self, user_id: str, *, now: datetime) -> list[ArchiveJob]:
        """The person's jobs that have not expired, newest first."""

    @abstractmethod
    async def count_in_flight(self, user_id: str) -> int: ...

    @abstractmethod
    async def next_pending(self) -> ArchiveJob | None:
        """The oldest job waiting to be built."""

    @abstractmethod
    async def transition(
        self,
        job_id: str,
        from_statuses: tuple[str, ...],
        to_status: str,
        *,
        now: datetime,
        **fields: object,
    ) -> ArchiveJob | None:
        """Move the job to ``to_status`` (and set ``fields``) only while it is in
        one of ``from_statuses``: the job as it is now, or None when it was not
        (another worker took it, it was cancelled, it is gone)."""

    @abstractmethod
    async def report_progress(
        self,
        job_id: str,
        *,
        done_files: int,
        done_bytes: int,
        now: datetime,
        file_count: int | None = None,
        total_bytes: int | None = None,
    ) -> bool:
        """Record a running job's progress; False when it is not running any more."""

    @abstractmethod
    async def delete(self, job_id: str) -> None: ...

    @abstractmethod
    async def finished_until(self, now: datetime) -> list[ArchiveJob]:
        """Finished jobs whose ``expires_at`` is past."""

    @abstractmethod
    async def running_idle_since(self, before: datetime) -> list[ArchiveJob]:
        """Running jobs whose worker reported nothing since ``before``."""

    @abstractmethod
    async def delete_expired_before(self, before: datetime) -> int:
        """Forget the expired jobs whose ``expires_at`` is before ``before``."""


class ArchiveExportsPort(ABC):
    """Where the zips are kept. Storage I/O: called off the event loop only."""

    @abstractmethod
    def key_for(self, user_id: str, job_id: str) -> str: ...

    @abstractmethod
    def write(self, key: str, chunks: Iterator[bytes]) -> int:
        """Write the zip from ``chunks`` (read as they come, never whole); its size."""

    @abstractmethod
    def open(self, key: str) -> AbstractContextManager[BinaryIO]:
        """The zip, to read a chunk at a time."""

    @abstractmethod
    def size(self, key: str) -> int: ...

    @abstractmethod
    def delete(self, key: str) -> None:
        """Remove the zip; nothing when it is not there."""


class ArchiveRunnerPort(ABC):
    """Who builds the jobs. The service tells it when a job is queued or cancelled."""

    @abstractmethod
    async def start(self) -> None: ...

    @abstractmethod
    async def stop(self) -> None: ...

    @abstractmethod
    def wake(self) -> None:
        """A job was queued: look for work now."""

    @abstractmethod
    def cancel(self, job_id: str) -> None:
        """Stop building ``job_id`` at the next entry, if this runner builds it."""
