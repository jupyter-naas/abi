from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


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


class ArchiveTooLargeError(FilesDomainError):
    def __init__(
        self,
        file_count: int = 0,
        max_files: int = 0,
        *,
        total_bytes: int | None = None,
        max_bytes: int | None = None,
    ):
        self.file_count = file_count
        self.max_files = max_files
        self.total_bytes = total_bytes
        self.max_bytes = max_bytes
        if total_bytes is not None and max_bytes is not None:
            message = (
                f"Folder is too large to archive: {total_bytes} bytes (limit {max_bytes} bytes)"
            )
        else:
            message = f"Folder is too large to archive: {file_count} files (limit {max_files})"
        super().__init__(message)


class StorageQuotaExceededError(FilesDomainError):
    """A write would take a drive past its storage quota."""

    def __init__(self, quota_bytes: int):
        self.quota_bytes = quota_bytes
        super().__init__(
            f"These files are at their storage quota ({quota_bytes // (1024 * 1024)} MB): "
            "delete some before adding more"
        )


class ExtractTooLargeError(FilesDomainError):
    def __init__(self, *, reason: str):
        self.reason = reason
        super().__init__(reason)


class InvalidArchiveError(FilesDomainError):
    pass


class UnsupportedArchiveError(FilesDomainError):
    pass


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
