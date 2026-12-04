import mimetypes
import os
import stat
import tempfile
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from queue import Queue
from typing import BinaryIO

from naas_abi_core.services.object_storage.ObjectStoragePort import (
    Exceptions,
    IObjectStorageAdapter,
    ObjectMetaData,
    ObjectSummaries,
    ObjectSummary,
    collect_summaries,
)


class ObjectStorageSecondaryAdapterFS(IObjectStorageAdapter):
    def __init__(self, base_path: str):
        self.base_path = base_path
        self._lock = threading.RLock()
        self.__create_path(base_path)

    def __create_path(self, prefix: str) -> None:
        os.makedirs(os.path.join(self.base_path, prefix), exist_ok=True)

    def __path_exists(self, prefix: str, key: str | None = None) -> bool:
        if key is None:
            exists = os.path.exists(os.path.join(self.base_path, prefix))
        else:
            exists = os.path.exists(os.path.join(self.base_path, prefix, key))

        if not exists:
            raise Exceptions.ObjectNotFound(f"Object {prefix}/{key} not found")

        return exists

    def get_object(self, prefix: str, key: str) -> bytes:
        with self._lock:
            self.__path_exists(prefix, key)

            with open(os.path.join(self.base_path, prefix, key), "rb") as f:
                return f.read()

    @contextmanager
    def get_object_stream(self, prefix: str, key: str) -> Iterator[BinaryIO]:
        # Existence check happens under the lock, but the file handle is
        # held *outside* it — holding the RLock for the lifetime of a
        # multi-GB read would serialize every other storage operation.
        with self._lock:
            self.__path_exists(prefix, key)
        with open(os.path.join(self.base_path, prefix, key), "rb") as f:
            yield f

    def put_object(self, prefix: str, key: str, content: bytes) -> None:
        with self._lock:
            self.__create_path(prefix)
            target_path = os.path.join(self.base_path, prefix, key)
            os.makedirs(os.path.dirname(target_path), exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="wb",
                dir=os.path.join(self.base_path, prefix),
                delete=False,
            ) as temp_file:
                temp_file.write(content)
                temp_path = temp_file.name

            os.replace(temp_path, target_path)

    def put_object_stream(self, prefix: str, key: str, stream: BinaryIO) -> None:
        """Written into a temporary file outside the lock (a stream may take long:
        a zip built as it is written, reading this storage), then moved into place
        under it. A stream that fails leaves nothing behind."""
        with self._lock:
            self.__create_path(prefix)
            target_path = os.path.join(self.base_path, prefix, key)
            os.makedirs(os.path.dirname(target_path), exist_ok=True)
        temp_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb",
                dir=os.path.dirname(target_path),
                prefix=".upload-",
                delete=False,
            ) as temp_file:
                temp_path = temp_file.name
                while True:
                    chunk = stream.read(1024 * 1024)
                    if not chunk:
                        break
                    temp_file.write(chunk)
            with self._lock:
                os.replace(temp_path, target_path)
            temp_path = None
        finally:
            if temp_path is not None:
                try:
                    os.remove(temp_path)
                except FileNotFoundError:
                    pass

    def delete_object(self, prefix: str, key: str) -> None:
        with self._lock:
            self.__path_exists(prefix, key)

            os.remove(os.path.join(self.base_path, prefix, key))

    def list_objects(self, prefix: str, queue: Queue | None = None) -> list[str]:
        with self._lock:
            self.__path_exists(prefix)
            objects = [
                os.path.join(prefix, f)
                for f in os.listdir(os.path.join(self.base_path, prefix))
            ]
            if queue:
                for obj in objects:
                    queue.put(obj)
            return objects

    def folders(self, entries: list[str]) -> set[str]:
        """Its listings name directories without a trailing ``/``."""
        return {
            entry
            for entry in entries
            if os.path.isdir(os.path.join(self.base_path, entry))
        }

    def list_objects_recursive(
        self, prefix: str, queue: Queue | None = None
    ) -> list[str]:
        with self._lock:
            self.__path_exists(prefix)
            root = os.path.join(self.base_path, prefix)
            objects = []
            for dirpath, _dirnames, filenames in os.walk(root):
                for filename in filenames:
                    absolute = os.path.join(dirpath, filename)
                    objects.append(
                        os.path.join(prefix, os.path.relpath(absolute, root))
                    )
            objects.sort()
            if queue:
                for obj in objects:
                    queue.put(obj)
            return objects

    def list_objects_recursive_summaries(
        self,
        prefix: str,
        max_objects: int | None = None,
        max_bytes: int | None = None,
    ) -> ObjectSummaries:
        with self._lock:
            self.__path_exists(prefix)
            root = os.path.join(self.base_path, prefix)

            def walk() -> Iterator[ObjectSummary]:
                # Sorted at every level, so a listing stopped at a limit is
                # the same prefix of the tree each time.
                for dirpath, dirnames, filenames in os.walk(root):
                    dirnames.sort()
                    for filename in sorted(filenames):
                        absolute = os.path.join(dirpath, filename)
                        try:
                            info = os.stat(absolute)
                        except FileNotFoundError:
                            continue  # removed while listed
                        yield ObjectSummary(
                            path=os.path.join(prefix, os.path.relpath(absolute, root)),
                            size_bytes=info.st_size,
                            modified_time=datetime.fromtimestamp(info.st_mtime, tz=UTC),
                        )

            return collect_summaries(walk(), max_objects, max_bytes)

    def get_object_metadata(self, prefix: str, key: str) -> ObjectMetaData:
        self.__path_exists(prefix, key)

        file_path = os.path.join(self.base_path, prefix, key)
        stat_info = os.stat(file_path)

        mime_type, encoding = mimetypes.guess_type(file_path)

        return ObjectMetaData(
            file_path=os.path.abspath(file_path),
            file_name=os.path.basename(file_path),
            file_size_bytes=stat_info.st_size,
            created_time=datetime.fromtimestamp(stat_info.st_ctime, tz=UTC),
            modified_time=datetime.fromtimestamp(stat_info.st_mtime, tz=UTC),
            accessed_time=datetime.fromtimestamp(stat_info.st_atime, tz=UTC),
            permissions=stat.filemode(stat_info.st_mode),
            mime_type=mime_type,
            encoding=encoding,
        )
