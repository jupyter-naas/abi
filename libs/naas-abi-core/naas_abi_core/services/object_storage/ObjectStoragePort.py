from abc import ABC, abstractmethod
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from datetime import datetime
from queue import Queue
from typing import BinaryIO

from pydantic import BaseModel


class Exceptions:
    class ObjectNotFound(Exception):
        pass

    class ObjectAlreadyExists(Exception):
        pass

    class InvalidObjectPath(ValueError):
        """A prefix or key that is not a plain path: it climbs (``..``), is
        absolute or has an empty segment, so the name IAM checks could differ
        from the object a backend opens."""


class ObjectMetaData(BaseModel):
    file_path: str
    file_name: str
    file_size_bytes: int
    created_time: datetime | None
    modified_time: datetime | None
    accessed_time: datetime | None
    permissions: str | None
    mime_type: str | None
    encoding: str | None


class ObjectSummary(BaseModel):
    """One object of a recursive listing, with what planning a read of the
    subtree needs: its path (as ``list_objects_recursive`` names it) and size."""

    path: str
    size_bytes: int
    modified_time: datetime | None = None


class ObjectSummaries(BaseModel):
    """A recursive listing with sizes. ``truncated``: the listing stopped at a
    limit the caller set, so more objects lie under the prefix."""

    objects: list[ObjectSummary]
    truncated: bool = False


def collect_summaries(
    objects: Iterable[ObjectSummary],
    max_objects: int | None = None,
    max_bytes: int | None = None,
) -> ObjectSummaries:
    """``objects`` up to the first one past either limit. Consumes a lazy
    iterable only that far, so a backend stops listing there."""
    listed: list[ObjectSummary] = []
    total = 0
    for obj in objects:
        listed.append(obj)
        total += obj.size_bytes
        if (max_objects is not None and len(listed) > max_objects) or (
            max_bytes is not None and total > max_bytes
        ):
            return ObjectSummaries(objects=listed, truncated=True)
    return ObjectSummaries(objects=listed)


class IObjectStorageAdapter(ABC):
    @abstractmethod
    def get_object(self, prefix: str, key: str) -> bytes:
        pass

    @abstractmethod
    @contextmanager
    def get_object_stream(self, prefix: str, key: str) -> Iterator[BinaryIO]:
        """Open *prefix/key* as a binary stream for incremental reads.

        Returns a context manager yielding a file-like object that supports
        ``read(n)``/iteration. Use this instead of :meth:`get_object` when
        the object may not fit in memory — e.g. multi-gigabyte JSON dumps
        consumed by streaming parsers. The implementation MUST release the
        underlying resource (file handle, HTTP body) on context exit.
        """
        ...  # pragma: no cover — abstract

    @abstractmethod
    def put_object(self, prefix: str, key: str, content: bytes) -> None:
        pass

    @abstractmethod
    def put_object_stream(self, prefix: str, key: str, stream: BinaryIO) -> None:
        """Write *prefix/key* by streaming from ``stream`` (a readable binary
        file-like). Use instead of :meth:`put_object` when the payload may not
        fit in memory — the implementation MUST NOT read the whole stream at once.
        """
        ...  # pragma: no cover — abstract

    @abstractmethod
    def delete_object(self, prefix: str, key: str) -> None:
        pass

    @abstractmethod
    def list_objects(self, prefix: str, queue: Queue | None = None) -> list[str]:
        pass

    def folders(self, entries: list[str]) -> set[str]:
        """Which of a ``list_objects`` listing's entries are folders. By
        default those ending in ``/``, as S3 lists its common prefixes; an
        adapter whose folders carry no marker overrides it."""
        return {entry for entry in entries if entry.endswith("/")}

    @abstractmethod
    def list_objects_recursive(
        self, prefix: str, queue: Queue | None = None
    ) -> list[str]:
        """List every object at or beneath *prefix*, at any nesting depth.

        Unlike :meth:`list_objects`, which returns only the direct children of
        *prefix*, this walks the whole subtree. Returned entries are object keys
        only: directory and common-prefix placeholders never appear. Raises
        :class:`Exceptions.ObjectNotFound` for a prefix that does not exist,
        matching :meth:`list_objects`.
        """
        ...  # pragma: no cover - abstract

    @abstractmethod
    def list_objects_recursive_summaries(
        self,
        prefix: str,
        max_objects: int | None = None,
        max_bytes: int | None = None,
    ) -> ObjectSummaries:
        """Every object at or beneath *prefix* with its size, in one listing.

        The objects of :meth:`list_objects_recursive`, each with its size (and
        modification time when the backend has it), so a caller can plan a
        read of a whole subtree without asking each object for its metadata.
        The listing stops as soon as more than ``max_objects`` objects are
        listed or their sizes add up to more than ``max_bytes``: the object
        that crossed the limit is included and ``truncated`` is set, so the
        caller knows there are more. Raises :class:`Exceptions.ObjectNotFound`
        for a prefix that does not exist, as :meth:`list_objects_recursive`.
        """
        ...  # pragma: no cover - abstract

    @abstractmethod
    def get_object_metadata(self, prefix: str, key: str) -> ObjectMetaData:
        pass


class IObjectStorageDomain(ABC):
    @abstractmethod
    def get_object(self, prefix: str, key: str) -> bytes:
        pass

    @abstractmethod
    @contextmanager
    def get_object_stream(self, prefix: str, key: str) -> Iterator[BinaryIO]:
        """Domain-side mirror of :meth:`IObjectStorageAdapter.get_object_stream`.

        See that method for the streaming-read contract.
        """
        ...  # pragma: no cover — abstract

    @abstractmethod
    def put_object(self, prefix: str, key: str, content: bytes) -> None:
        pass

    @abstractmethod
    def put_object_stream(self, prefix: str, key: str, stream: BinaryIO) -> None:
        """Write *prefix/key* by streaming from ``stream`` (a readable binary
        file-like). Use instead of :meth:`put_object` when the payload may not
        fit in memory — the implementation MUST NOT read the whole stream at once.
        """
        ...  # pragma: no cover — abstract

    @abstractmethod
    def delete_object(self, prefix: str, key: str) -> None:
        pass

    @abstractmethod
    def list_objects(self, prefix: str, queue: Queue | None = None) -> list[str]:
        pass

    @abstractmethod
    def list_objects_recursive(
        self, prefix: str, queue: Queue | None = None
    ) -> list[str]:
        """List every object at or beneath *prefix*, at any nesting depth."""
        ...  # pragma: no cover - abstract

    @abstractmethod
    def list_objects_recursive_summaries(
        self,
        prefix: str,
        max_objects: int | None = None,
        max_bytes: int | None = None,
    ) -> ObjectSummaries:
        """Every object at or beneath *prefix* with its size, in one listing
        (see :meth:`IObjectStorageAdapter.list_objects_recursive_summaries`)."""
        ...  # pragma: no cover - abstract

    @abstractmethod
    def get_object_metadata(self, prefix: str, key: str) -> ObjectMetaData:
        pass
