from __future__ import annotations

import io
import os
import shutil
import stat
import tarfile
import tempfile
import zipfile
from collections.abc import Callable, Collection, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import PurePosixPath

from naas_abi.apps.nexus.apps.api.app.services.files.files__schema import (
    AlreadyExistsError,
    ArchiveTooLargeError,
    ExtractTooLargeError,
    FileContentData,
    FileInfoData,
    FileListResponseData,
    InvalidArchiveError,
    InvalidPathError,
    IsDirectoryError,
    NotFoundError,
    NotTextError,
    PdfPreviewData,
    PreviewConversionError,
    PreviewUnavailableError,
    RawFileData,
    UnsupportedArchiveError,
    UnsupportedPreviewError,
    UploadTooLargeError,
)
from naas_abi.apps.nexus.apps.api.app.services.files.office_conversion import (
    ConversionFailed,
    convert_to_pdf,
)
from naas_abi_core.services.object_storage.ObjectStoragePort import Exceptions
from naas_abi_core.services.object_storage.ObjectStorageService import ObjectStorageService

# Folders carry no timestamp and sort as the oldest entries.
_UNKNOWN_MODIFIED = datetime.min.replace(tzinfo=UTC)


def _modified_sort_key(info: FileInfoData) -> datetime:
    """Comparable ``modified`` for every entry.

    S3/MinIO report a timezone-aware ``LastModified`` while the filesystem adapter
    and ``datetime.now()`` give naive values; a naive one is taken as UTC so a
    folder mixing both still sorts instead of raising ``TypeError``.
    """
    if info.modified is None:
        return _UNKNOWN_MODIFIED
    if info.modified.tzinfo is None:
        return info.modified.replace(tzinfo=UTC)
    return info.modified


class FilesService:
    object_storage_prefix = ""
    folder_marker = ".nexus_folder"
    max_upload_size = 50 * 1024 * 1024
    max_archive_files = 10_000
    # Bytes of files one archive may hold (``usage_limits.archive_max_bytes``).
    max_archive_bytes = 2 * 1024 * 1024 * 1024
    # Every member of an archive counts: files, folders and anything else.
    max_extract_files = 10_000
    max_extract_uncompressed_bytes = 512 * 1024 * 1024
    max_extract_member_bytes = 100 * 1024 * 1024
    # Past ``max_extract_ratio_floor`` bytes, what an archive holds is at most
    # ``max_extract_ratio`` times its own size.
    max_extract_ratio = 100
    max_extract_ratio_floor = 16 * 1024 * 1024
    archive_chunk_size = 64 * 1024

    _EXTRACTABLE_SUFFIXES = (
        ".tar.gz",
        ".tgz",
        ".tar",
        ".zip",
    )

    _content_types = {
        ".py": "text/x-python",
        ".js": "text/javascript",
        ".ts": "text/typescript",
        ".json": "application/json",
        ".md": "text/markdown",
        ".txt": "text/plain",
        ".yaml": "text/yaml",
        ".yml": "text/yaml",
        ".pdf": "application/pdf",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".gif": "image/gif",
        ".webp": "image/webp",
        ".svg": "image/svg+xml",
        ".zip": "application/zip",
        ".tar": "application/x-tar",
        ".gz": "application/gzip",
        ".tgz": "application/gzip",
    }

    _text_content_types = {
        ".py": "text/x-python",
        ".js": "text/javascript",
        ".ts": "text/typescript",
        ".json": "application/json",
        ".md": "text/markdown",
        ".txt": "text/plain",
        ".yaml": "text/yaml",
        ".yml": "text/yaml",
    }

    def __init__(self, storage: ObjectStorageService):
        self.storage = storage

    @staticmethod
    def normalize_relative_path(path: str, allow_empty: bool = False) -> str:
        raw = (path or "").strip()
        if not raw:
            if allow_empty:
                return ""
            raise InvalidPathError("Path is required")

        path_obj = PurePosixPath(raw)
        parts = [part for part in path_obj.parts if part not in ("", ".")]
        if any(part == ".." for part in parts):
            raise InvalidPathError("Invalid path")

        normalized = "/".join(parts).strip("/")
        if not normalized and not allow_empty:
            raise InvalidPathError("Path is required")
        return normalized

    _SORT_KEYS = frozenset({"name", "size", "modified"})

    def list_files(
        self,
        path: str = "",
        limit: int | None = None,
        offset: int = 0,
        search: str | None = None,
        sort_by: str = "name",
        sort_dir: str = "asc",
        include_hidden: bool = True,
    ) -> FileListResponseData:
        """List a directory's entries.

        ``_list_directory`` returns a stable, alphabetically sorted listing, so
        we can slice it with ``offset``/``limit`` *before* categorizing entries
        or reading metadata. This is what keeps large folders (e.g. 200+ files)
        responsive: only the requested page pays the per-entry storage cost.
        ``limit=None`` returns every entry (unchanged legacy behavior).

        ``search`` filters entries by a case-insensitive substring of their name
        (the final path segment) before paging, so ``total`` reflects the number
        of matches and pagination walks the filtered set — the same folder-scoped
        match the UI used to do client-side.

        ``sort_by`` (``name`` | ``size`` | ``modified``) and ``sort_dir``
        (``asc`` | ``desc``) order the full filtered listing before paging, so
        the sort spans every page rather than just the current one. Sorting by
        name needs no per-entry metadata, so only the returned page is stat-ed;
        sorting by size or modified must stat every entry to compare them.

        ``include_hidden=False`` drops system entries (names starting with
        ``.``) before paging, so ``total`` counts only what is shown.
        """
        normalized_path = self.normalize_relative_path(path, allow_empty=True)
        entries = self._list_directory(normalized_path)

        if not include_hidden:
            entries = [entry for entry in entries if not entry.split("/")[-1].startswith(".")]

        needle = search.strip().lower() if search else ""
        if needle:
            entries = [entry for entry in entries if needle in entry.split("/")[-1].lower()]

        total = len(entries)
        sort_key = sort_by if sort_by in self._SORT_KEYS else "name"
        reverse = sort_dir == "desc"
        start = max(offset, 0)

        if sort_key == "name":
            entries.sort(key=lambda entry: entry.split("/")[-1].lower(), reverse=reverse)
            page = entries[start : start + limit] if limit is not None else entries[start:]
            files = [info for entry in page if (info := self._build_file_info(entry)) is not None]
        else:
            infos = [
                info for entry in entries if (info := self._build_file_info(entry)) is not None
            ]
            if sort_key == "size":
                infos.sort(
                    key=lambda info: info.size if info.size is not None else -1,
                    reverse=reverse,
                )
            else:  # modified
                infos.sort(key=_modified_sort_key, reverse=reverse)
            files = infos[start : start + limit] if limit is not None else infos[start:]

        return FileListResponseData(files=files, path=normalized_path, total=total)

    def _build_file_info(self, entry: str) -> FileInfoData | None:
        """Resolve a single directory entry into a ``FileInfoData``.

        Returns ``None`` when the entry vanished between listing and stat (a
        concurrent delete). Files carry real size/modified metadata pulled via a
        cheap ``stat`` — no full object read. Folders have no tracked timestamp,
        so ``modified`` is left unset.

        If a storage adapter cannot produce metadata for an object, the listing
        must still succeed: the file is returned without size/modified rather
        than dropped or raised (size/modified sorts then treat it as unknown).
        """
        name = entry.split("/")[-1]
        if self._is_directory(entry):
            return FileInfoData(name=name, path=entry, type="folder")
        ext = PurePosixPath(entry).suffix.lower()
        content_type = self._content_types.get(ext, "application/octet-stream")
        try:
            size, modified = self._stat_file(entry)
        except Exceptions.ObjectNotFound:
            return None
        except Exception:
            # Never let a metadata hiccup on one object break the whole listing.
            return FileInfoData(name=name, path=entry, type="file", content_type=content_type)
        return FileInfoData(
            name=name,
            path=entry,
            type="file",
            size=size,
            modified=modified,
            content_type=content_type,
        )

    def _size_or_zero(self, path: str) -> int:
        try:
            return self._stat_file(path)[0] or 0
        except Exception:
            return 0  # a file that cannot be stat'ed is counted as it is read

    def file_size(self, path: str) -> int:
        """The size of the file ``path`` (0 when it cannot be read)."""
        return self._size_or_zero(self.normalize_relative_path(path))

    def total_bytes(self, path: str) -> int:
        """Bytes of every file below the folder ``path`` (0 when there is none)."""
        normalized = self.normalize_relative_path(path, allow_empty=True)
        if not self._is_directory(normalized):
            return 0
        files, _dirs = self._collect_directory_tree(normalized)
        return sum(self._size_or_zero(file_path) for file_path in files)

    def _stat_file(self, path: str) -> tuple[int, datetime | None]:
        prefix, key = self._split_file_path(path)
        meta = self.storage.get_object_metadata(prefix, key)
        return meta.file_size_bytes, meta.modified_time

    def create_file(
        self, path: str, content: str = "", content_type: str = "text/plain"
    ) -> FileInfoData:
        normalized_path = self.normalize_relative_path(path)
        if self._is_directory(normalized_path) or self._file_exists(normalized_path):
            raise AlreadyExistsError("File already exists")

        content_bytes = content.encode("utf-8")
        self._write_bytes(normalized_path, content_bytes)
        return FileInfoData(
            name=normalized_path.split("/")[-1],
            path=normalized_path,
            type="file",
            size=len(content_bytes),
            modified=datetime.now(),
            content_type=content_type,
        )

    def create_folder(self, path: str) -> FileInfoData:
        normalized_path = self.normalize_relative_path(path)
        if self._is_directory(normalized_path) or self._file_exists(normalized_path):
            raise AlreadyExistsError("Folder already exists")

        self._create_folder_marker(normalized_path)
        return FileInfoData(
            name=normalized_path.split("/")[-1],
            path=normalized_path,
            type="folder",
            modified=datetime.now(),
        )

    def rename(self, old_path: str, new_path: str) -> FileInfoData:
        normalized_old_path = self.normalize_relative_path(old_path)
        normalized_new_path = self.normalize_relative_path(new_path)

        if normalized_old_path == normalized_new_path:
            raise InvalidPathError("old_path and new_path must be different")

        target_exists = self._file_exists(normalized_new_path) or self._is_directory(
            normalized_new_path
        )
        if target_exists:
            raise AlreadyExistsError("Target path already exists")

        if self._is_directory(normalized_old_path):
            files, dirs = self._collect_directory_tree(normalized_old_path)
            if not files and not dirs:
                raise NotFoundError("File or folder not found")

            old_root = f"{normalized_old_path}/"
            for file_path in files:
                relative = file_path[len(old_root) :] if file_path.startswith(old_root) else ""
                destination = (
                    f"{normalized_new_path}/{relative}" if relative else normalized_new_path
                )
                self._write_bytes(destination, self._read_bytes(file_path))
                self._delete_file(file_path)

            for source_dir in dirs:
                relative = source_dir[len(old_root) :] if source_dir.startswith(old_root) else ""
                destination_dir = (
                    f"{normalized_new_path}/{relative}" if relative else normalized_new_path
                )
                self._create_folder_marker(destination_dir)

            for source_dir in reversed(dirs):
                self._delete_folder_marker(source_dir)

            return FileInfoData(
                name=normalized_new_path.split("/")[-1],
                path=normalized_new_path,
                type="folder",
                modified=datetime.now(),
            )

        if not self._file_exists(normalized_old_path):
            raise NotFoundError("File or folder not found")

        content = self._read_bytes(normalized_old_path)
        self._write_bytes(normalized_new_path, content)
        self._delete_file(normalized_old_path)
        return FileInfoData(
            name=normalized_new_path.split("/")[-1],
            path=normalized_new_path,
            type="file",
            size=len(content),
            modified=datetime.now(),
        )

    def upload_file(
        self,
        filename: str,
        path: str,
        content: bytes,
        content_type: str | None,
    ) -> FileInfoData:
        safe_filename = PurePosixPath(filename or "untitled").name
        if not safe_filename:
            raise InvalidPathError("Invalid file name")

        base_path = self.normalize_relative_path(path, allow_empty=True)
        full_path = f"{base_path}/{safe_filename}" if base_path else safe_filename
        normalized_path = self.normalize_relative_path(full_path)

        if len(content) > self.max_upload_size:
            raise UploadTooLargeError(max_size_bytes=self.max_upload_size)

        self._write_bytes(normalized_path, content)
        return FileInfoData(
            name=safe_filename,
            path=normalized_path,
            type="file",
            size=len(content),
            modified=datetime.now(),
            content_type=content_type or "application/octet-stream",
        )

    # Office-style formats LibreOffice can render to PDF for preview.
    PDF_PREVIEW_EXTENSIONS: frozenset[str] = frozenset(
        {
            ".ppt",
            ".pptx",
            ".odp",
            ".doc",
            ".docx",
            ".odt",
            ".rtf",
            ".xls",
            ".xlsx",
            ".xlsm",
            ".xlsb",
            ".ods",
        }
    )

    def preview_file_as_pdf(self, path: str) -> PdfPreviewData:
        normalized_path = self.normalize_relative_path(path)
        ext = PurePosixPath(normalized_path).suffix.lower()
        if ext not in self.PDF_PREVIEW_EXTENSIONS:
            raise UnsupportedPreviewError("PDF preview is not supported for this file type")
        if self._is_directory(normalized_path):
            raise IsDirectoryError("Cannot preview a directory")

        pdf_path = (
            f"{normalized_path[:-5]}.pdf"
            if normalized_path.lower().endswith(".pptx")
            else str(PurePosixPath(normalized_path).with_suffix(".pdf"))
        )
        if self._file_exists(pdf_path):
            try:
                _deck_size, deck_modified = self._stat_file(normalized_path)
                _pdf_size, pdf_modified = self._stat_file(pdf_path)
                pdf_fresh = pdf_modified is not None and (
                    deck_modified is None
                    or _modified_sort_key(
                        FileInfoData(
                            name="",
                            path=pdf_path,
                            type="file",
                            modified=pdf_modified,
                        )
                    )
                    >= _modified_sort_key(
                        FileInfoData(
                            name="",
                            path=normalized_path,
                            type="file",
                            modified=deck_modified,
                        )
                    )
                )
                if pdf_fresh:
                    return PdfPreviewData(
                        content=self._read_bytes(pdf_path),
                        filename=PurePosixPath(pdf_path).name,
                    )
            except Exceptions.ObjectNotFound:
                pass
            except Exception:
                pass

        try:
            content_bytes = self._read_bytes(normalized_path)
        except Exceptions.ObjectNotFound as exc:
            raise NotFoundError("File not found") from exc

        soffice = shutil.which("soffice") or shutil.which("libreoffice")
        if not soffice:
            raise PreviewUnavailableError(
                "Office preview is unavailable: LibreOffice is not installed on the API service."
            )

        output_name = f"{PurePosixPath(normalized_path).stem}.pdf"
        try:
            pdf = convert_to_pdf(
                soffice,
                PurePosixPath(normalized_path).name,
                content_bytes,
                wrapper=os.environ.get("NEXUS_OFFICE_CONVERTER_WRAPPER", ""),
            )
        except ConversionFailed as exc:
            raise PreviewConversionError("Failed to convert presentation to PDF preview.") from exc
        return PdfPreviewData(content=pdf, filename=output_name)

    def tree(self, path: str) -> FileTree:
        """What an operation on ``path`` reaches: the folder itself and every folder
        and file below it, or the one file. Empty when nothing is there."""
        normalized_path = self.normalize_relative_path(path)
        if self._is_directory(normalized_path):
            files, dirs = self._collect_directory_tree(normalized_path)
            return FileTree(path=normalized_path, dirs=tuple(dirs), files=tuple(files))
        if self._file_exists(normalized_path):
            return FileTree(path=normalized_path, dirs=(), files=(normalized_path,))
        return FileTree(path=normalized_path, dirs=(), files=())

    def stream_folder_archive(
        self,
        path: str,
        *,
        files: Collection[str] | None = None,
        max_bytes: int | None = None,
    ) -> tuple[str, Iterator[bytes]]:
        """A zip of the folder ``path``: every file below it, or those of ``files``
        (listed by ``tree`` and narrowed to what the caller may read) below it.

        At most ``max_archive_files`` files and ``max_bytes`` (default
        ``max_archive_bytes``; 0: no cap) bytes of them: their sizes are added up
        before anything is read, and a file that grew meanwhile ends the archive."""
        normalized_path = self.normalize_relative_path(path, allow_empty=True)
        if not self._is_directory(normalized_path):
            raise NotFoundError("Folder not found")

        root_prefix = f"{normalized_path}/" if normalized_path else ""
        if files is None:
            listed, _dirs = self._collect_directory_tree(normalized_path)
        else:
            listed = [file for file in files if file.startswith(root_prefix)]
        if len(listed) > self.max_archive_files:
            raise ArchiveTooLargeError(file_count=len(listed), max_files=self.max_archive_files)
        byte_cap = self.max_archive_bytes if max_bytes is None else max_bytes
        if byte_cap > 0:
            total = sum(self._size_or_zero(file_path) for file_path in listed)
            if total > byte_cap:
                raise ArchiveTooLargeError(total_bytes=total, max_bytes=byte_cap)

        folder_name = normalized_path.rsplit("/", 1)[-1] if normalized_path else "files"
        archive_filename = f"{folder_name}.zip"

        # Built whole before the response starts, so a refusal is still a 413; in
        # an anonymous temporary file, gone once closed, read or not.
        handle = tempfile.TemporaryFile(suffix=".zip")
        written = 0
        try:
            with zipfile.ZipFile(handle, mode="w", compression=zipfile.ZIP_DEFLATED) as zip_file:
                for file_path in listed:
                    if root_prefix and file_path.startswith(root_prefix):
                        arcname = file_path[len(root_prefix) :]
                    else:
                        arcname = file_path
                    if not arcname:
                        continue
                    content = self._read_bytes(file_path)
                    written += len(content)
                    if byte_cap > 0 and written > byte_cap:
                        raise ArchiveTooLargeError(total_bytes=written, max_bytes=byte_cap)
                    zip_file.writestr(arcname, content)
            handle.seek(0)
        except BaseException:
            handle.close()
            raise

        def _iter_archive() -> Iterator[bytes]:
            try:
                while chunk := handle.read(self.archive_chunk_size):
                    yield chunk
            finally:
                handle.close()

        return archive_filename, _iter_archive()

    def extract_archive(
        self, path: str, *, before_write: Callable[[int], None] | None = None
    ) -> FileInfoData:
        """Extract a stored archive into a sibling folder next to the archive.

        Destination is named after the archive stem (``foo.zip`` -> ``foo``).
        If that name is taken, uses the UI collision style ``foo-1``, ``foo-2``, ...
        Rejects zip-slip paths, symlinks, and archives that exceed size/count caps.
        On failure after the destination folder was created, deletes that folder.
        """
        normalized_path = self.normalize_relative_path(path)
        if self._is_directory(normalized_path):
            raise IsDirectoryError("Cannot extract a directory")
        if not self._file_exists(normalized_path):
            raise NotFoundError("File not found")

        archive_name = PurePosixPath(normalized_path).name
        fmt = self._detect_archive_format(archive_name)
        if fmt is None:
            raise UnsupportedArchiveError(
                "Unsupported archive type. Supported: .zip, .tar, .tar.gz, .tgz"
            )

        try:
            archive_bytes = self._read_bytes(normalized_path)
        except Exceptions.ObjectNotFound as exc:
            raise NotFoundError("File not found") from exc

        parent = str(PurePosixPath(normalized_path).parent)
        if parent == ".":
            parent = ""
        stem = self._archive_stem(archive_name)
        destination = self._unique_sibling_folder(parent, stem)

        # Every member is checked (paths, kinds, counts, declared sizes) before
        # the destination is created, so an invalid archive leaves no folder
        # behind. Then members are read and written one at a time: at most one
        # member's bytes are held at once.
        budget = _ExtractBudget(self, len(archive_bytes))
        try:
            if fmt == "zip":
                archive, entries = self._plan_zip_extract(archive_bytes, destination, budget)
            else:
                archive, entries = self._plan_tar_extract(archive_bytes, destination, budget)
        except (InvalidArchiveError, ExtractTooLargeError, UnsupportedArchiveError):
            raise
        except Exception as exc:
            raise InvalidArchiveError("Failed to read archive") from exc

        # What it will write is known now (each member's declared size: a zip
        # member is never read past it, a tar member's is exact): the caller may
        # refuse it (a storage quota) before anything is written.
        if before_write is not None:
            before_write(budget.total)
        written = _ExtractBudget(self, len(archive_bytes))
        self._create_folder_marker(destination)
        try:
            with archive:
                for kind, target, member in entries:
                    self._ensure_parent_folders(target, under=destination)
                    if kind == "dir":
                        if not self._is_directory(target):
                            self._create_folder_marker(target)
                        continue
                    try:
                        data = self._read_member(archive, member, target, written)
                    except (InvalidArchiveError, ExtractTooLargeError):
                        raise
                    except Exception as exc:  # the archive, not the storage
                        raise InvalidArchiveError(
                            f"Failed to read archive member: {target.rsplit('/', 1)[-1]}"
                        ) from exc
                    self._write_bytes(target, data)
        except Exception:
            try:
                self.delete_path(destination)
            except Exception:
                pass
            raise

        return FileInfoData(
            name=destination.split("/")[-1],
            path=destination,
            type="folder",
            modified=datetime.now(),
        )

    @classmethod
    def _detect_archive_format(cls, filename: str) -> str | None:
        lower = filename.lower()
        if lower.endswith(".tar.gz") or lower.endswith(".tgz"):
            return "tar"
        if lower.endswith(".tar"):
            return "tar"
        if lower.endswith(".zip"):
            return "zip"
        return None

    @classmethod
    def _archive_stem(cls, filename: str) -> str:
        lower = filename.lower()
        for suffix in cls._EXTRACTABLE_SUFFIXES:
            if lower.endswith(suffix):
                return filename[: -len(suffix)]
        return PurePosixPath(filename).stem

    def _unique_sibling_folder(self, parent: str, stem: str) -> str:
        safe_stem = PurePosixPath(stem).name.strip() or "archive"
        if safe_stem in (".", "..") or "/" in safe_stem:
            raise InvalidPathError("Invalid archive name")

        def _taken(path: str) -> bool:
            # Directory check first: FS adapter raises IsADirectoryError on get_object.
            return self._is_directory(path) or self._file_exists(path)

        candidate = f"{parent}/{safe_stem}" if parent else safe_stem
        if not _taken(candidate):
            return candidate

        # Match browse UI getUniqueName: base, base-1, base-2, ...
        counter = 1
        while True:
            name = f"{safe_stem}-{counter}"
            candidate = f"{parent}/{name}" if parent else name
            if not _taken(candidate):
                return candidate
            counter += 1

    def _safe_extract_member_path(self, member_name: str, destination: str) -> str | None:
        """Return a storage path under ``destination``, or None to skip.

        Rejects absolute paths, ``..`` segments, empty names, and anything that
        would resolve outside the destination folder (zip-slip).
        """
        raw = (member_name or "").replace("\\", "/").strip()
        if not raw or raw.endswith("/"):
            return None
        if raw.startswith("/") or PurePosixPath(raw).is_absolute():
            raise InvalidArchiveError(f"Archive member has an absolute path: {member_name}")

        parts = [part for part in PurePosixPath(raw).parts if part not in ("", ".")]
        if not parts:
            return None
        if any(part == ".." for part in parts):
            raise InvalidArchiveError(
                f"Archive member escapes destination (path traversal): {member_name}"
            )

        relative = "/".join(parts)
        full = f"{destination}/{relative}"
        dest_prefix = f"{destination}/"
        if full != destination and not full.startswith(dest_prefix):
            raise InvalidArchiveError(f"Archive member escapes destination: {member_name}")
        return full

    @staticmethod
    def _zip_member_is_symlink(info: zipfile.ZipInfo) -> bool:
        mode = (info.external_attr >> 16) & 0xFFFF
        if mode and stat.S_ISLNK(mode):
            return True
        return False

    @staticmethod
    def _zip_member_mode(info: zipfile.ZipInfo) -> int:
        return (info.external_attr >> 16) & 0xFFFF

    def _plan_zip_extract(
        self, archive_bytes: bytes, destination: str, budget: _ExtractBudget
    ) -> tuple[zipfile.ZipFile, list[tuple[str, str, zipfile.ZipInfo]]]:
        try:
            zf = zipfile.ZipFile(io.BytesIO(archive_bytes))
        except zipfile.BadZipFile as exc:
            raise InvalidArchiveError("Invalid or corrupted ZIP archive") from exc

        entries: list[tuple[str, str, zipfile.ZipInfo]] = []
        try:
            for info in zf.infolist():
                name = info.filename
                budget.count_member()
                if self._zip_member_is_symlink(info):
                    raise InvalidArchiveError(
                        f"Archive contains a symlink which is not allowed: {name}"
                    )
                mode = self._zip_member_mode(info)
                if mode and stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR):
                    raise InvalidArchiveError(
                        f"Archive contains a special member which is not allowed: {name}"
                    )

                if name.endswith("/") or info.is_dir():
                    dir_rel = name.rstrip("/").replace("\\", "/")
                    if dir_rel:
                        dir_full = self._safe_extract_member_path(dir_rel, destination)
                        if dir_full is not None:
                            entries.append(("dir", dir_full, info))
                    continue

                target = self._safe_extract_member_path(name, destination)
                if target is None:
                    continue
                budget.add(name, info.file_size)
                entries.append(("file", target, info))
        except BaseException:
            zf.close()
            raise
        return zf, entries

    def _plan_tar_extract(
        self, archive_bytes: bytes, destination: str, budget: _ExtractBudget
    ) -> tuple[tarfile.TarFile, list[tuple[str, str, tarfile.TarInfo]]]:
        try:
            tf = tarfile.open(fileobj=io.BytesIO(archive_bytes), mode="r:*")
        except tarfile.TarError as exc:
            raise InvalidArchiveError("Invalid or corrupted tar archive") from exc

        entries: list[tuple[str, str, tarfile.TarInfo]] = []
        try:
            # One header at a time (not ``getmembers()``), so the count stops
            # the read of a table of any size.
            for member in tf:
                name = member.name
                budget.count_member()
                if member.issym() or member.islnk():
                    raise InvalidArchiveError(
                        f"Archive contains a link which is not allowed: {name}"
                    )
                if member.isdir():
                    dir_full = self._safe_extract_member_path(name, destination)
                    if dir_full is not None:
                        entries.append(("dir", dir_full, member))
                    continue
                if not member.isfile():
                    raise InvalidArchiveError(
                        f"Archive contains a special member which is not allowed: {name}"
                    )

                target = self._safe_extract_member_path(name, destination)
                if target is None:
                    continue
                budget.add(name, member.size)
                entries.append(("file", target, member))
        except tarfile.TarError as exc:
            tf.close()
            raise InvalidArchiveError("Invalid or corrupted tar archive") from exc
        except BaseException:
            tf.close()
            raise
        return tf, entries

    def _read_member(
        self,
        archive: zipfile.ZipFile | tarfile.TarFile,
        member: zipfile.ZipInfo | tarfile.TarInfo,
        name: str,
        budget: _ExtractBudget,
    ) -> bytes:
        """A member's bytes, read in chunks and counted as they come: a size
        its header understates stops the read."""
        if isinstance(archive, zipfile.ZipFile):
            assert isinstance(member, zipfile.ZipInfo)
            stream = archive.open(member)
        else:
            assert isinstance(member, tarfile.TarInfo)
            stream = archive.extractfile(member)
            if stream is None:
                return b""
        chunks: list[bytes] = []
        size = 0
        with stream:
            while True:
                chunk = stream.read(self.archive_chunk_size)
                if not chunk:
                    break
                size += len(chunk)
                budget.add_read(name, size, len(chunk))
                chunks.append(chunk)
        return b"".join(chunks)

    def _ensure_parent_folders(self, file_path: str, *, under: str) -> None:
        """Create missing ancestor folders between ``under`` and ``file_path``."""
        parent = str(PurePosixPath(file_path).parent)
        if parent in ("", ".") or parent == under:
            return
        under_prefix = f"{under}/"
        if not parent.startswith(under_prefix):
            return
        relative = parent[len(under_prefix) :]
        current = under
        for part in PurePosixPath(relative).parts:
            current = f"{current}/{part}"
            if not self._is_directory(current):
                self._create_folder_marker(current)

    def read_file_raw(self, path: str) -> RawFileData:
        normalized_path = self.normalize_relative_path(path)
        if self._is_directory(normalized_path):
            raise IsDirectoryError("Cannot read a directory")

        try:
            content_bytes = self._read_bytes(normalized_path)
        except Exceptions.ObjectNotFound as exc:
            raise NotFoundError("File not found") from exc

        ext = PurePosixPath(normalized_path).suffix.lower()
        filename = PurePosixPath(normalized_path).name
        return RawFileData(
            content=content_bytes,
            media_type=self._content_types.get(ext, "application/octet-stream"),
            filename=filename,
        )

    def read_file(self, path: str) -> FileContentData:
        normalized_path = self.normalize_relative_path(path)
        if self._is_directory(normalized_path):
            raise IsDirectoryError("Cannot read a directory")

        try:
            content_bytes = self._read_bytes(normalized_path)
        except Exceptions.ObjectNotFound as exc:
            raise NotFoundError("File not found") from exc

        try:
            content = content_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise NotTextError("File is not text") from exc

        ext = PurePosixPath(normalized_path).suffix.lower()
        content_type = self._text_content_types.get(ext, "text/plain")
        return FileContentData(
            path=normalized_path,
            content=content,
            content_type=content_type,
        )

    def update_file(self, path: str, content: str, content_type: str) -> FileInfoData:
        normalized_path = self.normalize_relative_path(path)
        if self._is_directory(normalized_path):
            raise IsDirectoryError("Cannot update a directory")
        if not self._file_exists(normalized_path):
            raise NotFoundError("File not found")

        content_bytes = content.encode("utf-8")
        self._write_bytes(normalized_path, content_bytes)
        return FileInfoData(
            name=normalized_path.split("/")[-1],
            path=normalized_path,
            type="file",
            size=len(content_bytes),
            modified=datetime.now(),
            content_type=content_type,
        )

    def delete_path(self, path: str) -> dict[str, str]:
        normalized_path = self.normalize_relative_path(path)
        if self._is_directory(normalized_path):
            files, dirs = self._collect_directory_tree(normalized_path)
            for file_path in files:
                self._delete_file(file_path)
            for directory in reversed(dirs):
                self._delete_folder_marker(directory)
            return {"message": "Folder deleted", "path": normalized_path}

        if not self._file_exists(normalized_path):
            raise NotFoundError("File or folder not found")

        self._delete_file(normalized_path)
        return {"message": "File deleted", "path": normalized_path}

    def _directory_prefix(self, path: str) -> str:
        relative = self.normalize_relative_path(path, allow_empty=True)
        if relative:
            return f"{self.object_storage_prefix}/{relative}".strip("/")
        return self.object_storage_prefix

    def _split_file_path(self, path: str) -> tuple[str, str]:
        relative = self.normalize_relative_path(path)
        if "/" in relative:
            parent, name = relative.rsplit("/", 1)
            return self._directory_prefix(parent), name
        return self._directory_prefix(""), relative

    def _relative_from_storage_path(self, full_path: str) -> str:
        normalized = full_path.strip("/")
        if normalized == self.object_storage_prefix:
            return ""

        prefix = f"{self.object_storage_prefix}/"
        if normalized.startswith(prefix):
            return normalized[len(prefix) :]
        return normalized

    def _file_exists(self, path: str) -> bool:
        prefix, key = self._split_file_path(path)
        try:
            self.storage.get_object(prefix, key)
            return True
        except Exceptions.ObjectNotFound:
            return False

    def _is_directory(self, path: str) -> bool:
        try:
            self.storage.list_objects(self._directory_prefix(path))
            return True
        except Exceptions.ObjectNotFound:
            return False
        except (NotADirectoryError, OSError):
            # Some adapters (e.g. local filesystem) surface "this is a file,
            # not a directory" as a low-level OSError rather than as
            # ObjectNotFound — treat that as "not a directory" too.
            return False

    def _list_directory(self, path: str) -> list[str]:
        prefix = self._directory_prefix(path)
        try:
            raw_paths = self.storage.list_objects(prefix)
        except Exceptions.ObjectNotFound:
            return []

        children: set[str] = set()
        for raw_path in raw_paths:
            relative = self._relative_from_storage_path(raw_path).strip("/")
            if not relative:
                continue
            if relative == self.folder_marker or relative.endswith(f"/{self.folder_marker}"):
                continue
            children.add(relative)
        return sorted(children)

    def _read_bytes(self, path: str) -> bytes:
        prefix, key = self._split_file_path(path)
        return self.storage.get_object(prefix, key)

    def _write_bytes(self, path: str, content: bytes) -> None:
        prefix, key = self._split_file_path(path)
        self.storage.put_object(prefix, key, content)

    def _delete_file(self, path: str) -> None:
        prefix, key = self._split_file_path(path)
        self.storage.delete_object(prefix, key)

    def _create_folder_marker(self, path: str) -> None:
        self.storage.put_object(self._directory_prefix(path), self.folder_marker, b"")

    def _delete_folder_marker(self, path: str) -> None:
        try:
            self.storage.delete_object(self._directory_prefix(path), self.folder_marker)
        except Exceptions.ObjectNotFound:
            pass

    def _collect_directory_tree(self, root_path: str) -> tuple[list[str], list[str]]:
        all_files: list[str] = []
        all_dirs: list[str] = []
        queue = [self.normalize_relative_path(root_path)]
        seen = set(queue)

        while queue:
            current = queue.pop(0)
            all_dirs.append(current)
            for child in self._list_directory(current):
                if self._is_directory(child):
                    if child not in seen:
                        seen.add(child)
                        queue.append(child)
                else:
                    all_files.append(child)

        return all_files, all_dirs


@dataclass(frozen=True)
class FileTree:
    """A folder and what is below it (``dirs`` begins with the folder itself), or one
    file: storage paths, as the routes authorize them."""

    path: str
    dirs: tuple[str, ...]
    files: tuple[str, ...]

    @property
    def entries(self) -> tuple[str, ...]:
        return (*self.dirs, *self.files)

    @property
    def below(self) -> FileTree:
        """What is strictly below ``path``."""
        return FileTree(
            path=self.path,
            dirs=tuple(d for d in self.dirs if d != self.path),
            files=tuple(f for f in self.files if f != self.path),
        )

    def moved_to(self, new_path: str) -> tuple[str, ...]:
        """Where each entry lands when ``path`` is renamed ``new_path``."""
        return tuple(new_path + entry[len(self.path) :] for entry in self.entries)


class _ExtractBudget:
    """The limits of one extraction: members, each member's size, the total,
    and the total against the archive's own size."""

    def __init__(self, service: FilesService, archive_size: int) -> None:
        self.service = service
        self.members = 0
        self.total = 0
        self.ceiling = min(
            service.max_extract_uncompressed_bytes,
            max(service.max_extract_ratio_floor, archive_size * service.max_extract_ratio),
        )

    def count_member(self) -> None:
        self.members += 1
        limit = self.service.max_extract_files
        if self.members > limit:
            raise ExtractTooLargeError(reason=f"Archive has too many entries (limit {limit})")

    def _check_member(self, name: str, size: int) -> None:
        limit = self.service.max_extract_member_bytes
        if size > limit:
            raise ExtractTooLargeError(
                reason=f"Archive member is too large: {name} (limit {limit // (1024 * 1024)}MB)"
            )

    def _check_total(self) -> None:
        if self.total > self.ceiling:
            raise ExtractTooLargeError(
                reason=(
                    "Archive uncompressed size exceeds limit "
                    f"({self.ceiling // (1024 * 1024)}MB for this archive)"
                )
            )

    def add(self, name: str, size: int) -> None:
        """A member's declared size."""
        self._check_member(name, size)
        self.total += size
        self._check_total()

    def add_read(self, name: str, member_so_far: int, chunk: int) -> None:
        """Bytes read from a member: its running size and the chunk just read."""
        self._check_member(name, member_so_far)
        self.total += chunk
        self._check_total()
