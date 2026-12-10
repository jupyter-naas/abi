from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol


class FilesDomainError(Exception):
    pass


class InvalidPathError(FilesDomainError):
    pass


class AlreadyExistsError(FilesDomainError):
    pass


class NotFoundError(FilesDomainError):
    pass


class IsDirectoryError(FilesDomainError):
    pass


class NotTextError(FilesDomainError):
    pass


class UnsupportedPreviewError(FilesDomainError):
    pass


class PreviewUnavailableError(FilesDomainError):
    pass


class PreviewConversionError(FilesDomainError):
    pass


class UploadTooLargeError(FilesDomainError):
    def __init__(self, max_size_bytes: int):
        self.max_size_bytes = max_size_bytes
        super().__init__(f"File too large. Max size is {max_size_bytes // (1024 * 1024)}MB")


def format_bytes(size: int) -> str:
    """``size`` for a person: ``500 MB``, ``3.2 GB`` (binary units, as the web app)."""
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            break
        value /= 1024
    if unit == "B":
        return f"{size} B"
    text = f"{value:.1f}".removesuffix(".0")
    return f"{text} {unit}"


class ArchiveTooLargeError(FilesDomainError):
    """A folder past the synchronous archive limits, found before any byte is sent.

    ``truncated``: the listing stopped at the first object past a limit, so
    ``file_count`` and ``total_bytes`` are what was counted so far ("more than").
    """

    code = "archive_too_large"

    def __init__(
        self,
        *,
        file_count: int,
        total_bytes: int,
        max_files: int,
        max_bytes: int,
        truncated: bool = False,
        prepared: bool = False,
    ):
        self.file_count = file_count
        self.total_bytes = total_bytes
        self.max_files = max_files
        self.max_bytes = max_bytes
        self.truncated = truncated
        self.prepared = prepared
        if file_count > max_files:
            found = f"more than {max_files:,} files" if truncated else f"{file_count:,} files"
        elif total_bytes > max_bytes:
            found = (
                f"more than {format_bytes(max_bytes)}"
                if truncated
                else f"{format_bytes(total_bytes)}"
            )
        else:
            found = "more than the limits allow"
        # ``prepared``: past the limits of an archive prepared in the background (S2).
        what = "prepare as an archive" if prepared else "download at once"
        super().__init__(
            f"This folder is too large to {what}: {found} "
            f"(limit {max_files:,} files or {format_bytes(max_bytes)}). "
            "Download a sub-folder instead."
        )


class StorageQuotaExceededError(FilesDomainError):
    """A write would take a drive past its storage quota."""

    def __init__(self, quota_bytes: int):
        self.quota_bytes = quota_bytes
        super().__init__(
            f"These files are at their storage quota ({quota_bytes // (1024 * 1024)} MB): "
            "delete some before adding more"
        )


class ArchiveStreamError(FilesDomainError):
    """An archive could not be finished after its first bytes were sent: the
    stream ends there (the client sees an interrupted download)."""


class ArchiveCancelledError(FilesDomainError):
    """An archive being built was stopped (cancelled, or its worker stopping):
    raised by its progress between entries, it ends the build."""


class ArchiveProgress(Protocol):
    """What ``FilesService.iter_folder_archive`` tells of its progress: the bytes
    of each read, then each entry written. Either may raise
    ``ArchiveCancelledError`` to stop the archive."""

    def read(self, size: int) -> None: ...

    def entry_done(self, entry: ArchiveEntry) -> None: ...


class ExtractTooLargeError(FilesDomainError):
    def __init__(self, *, reason: str):
        self.reason = reason
        super().__init__(reason)


class InvalidArchiveError(FilesDomainError):
    pass


class UnsupportedArchiveError(FilesDomainError):
    pass


@dataclass(frozen=True)
class ArchiveLimits:
    """What a folder archive may hold: built while the client waits (the
    defaults), or ``prepared`` in the background (S2, larger limits)."""

    max_files: int = 2_000
    max_bytes: int = 500 * 1024 * 1024
    prepared: bool = False


@dataclass(frozen=True)
class ArchiveEntry:
    """One file of a planned archive: its path in the drive, its name in the zip."""

    path: str
    arcname: str
    size: int
    modified: datetime | None = None


@dataclass(frozen=True)
class ArchivePlan:
    """A folder archive checked against the limits, ready to stream."""

    filename: str
    entries: tuple[ArchiveEntry, ...]
    file_count: int
    total_bytes: int


@dataclass(frozen=True)
class FolderStatsLimits:
    """How far a folder's count goes (#1786 S3): past ``max_objects`` files the
    listing stops and the answer is ``truncated`` ("more than")."""

    max_objects: int = 10_000


@dataclass(frozen=True)
class FolderStats:
    """A folder's files and their bytes, as one listing found them at
    ``computed_at`` (UTC). ``truncated``: the count stopped at the limit, so the
    folder holds more than ``file_count`` files and ``total_bytes`` bytes.
    Folder markers and prepared archives (``EXPORTS_ROOT``) are not counted."""

    file_count: int
    total_bytes: int
    truncated: bool
    computed_at: datetime


@dataclass(frozen=True)
class FileInfoData:
    name: str
    path: str
    type: str
    size: int | None = None
    modified: datetime | None = None
    content_type: str | None = None


@dataclass(frozen=True)
class FileContentData:
    path: str
    content: str
    content_type: str


@dataclass(frozen=True)
class FileListResponseData:
    files: list[FileInfoData]
    path: str
    # Total number of entries in the directory (before limit/offset paging).
    # Defaults to len(files) when the caller does not paginate.
    total: int = 0


@dataclass(frozen=True)
class RawFileData:
    content: bytes
    media_type: str
    filename: str


@dataclass(frozen=True)
class PdfPreviewData:
    content: bytes
    filename: str
