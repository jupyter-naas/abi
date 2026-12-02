import re
from abc import ABC, abstractmethod
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import numpy as np

STREAM_PAGE = 500  # documents per list_vectors call when streaming by default

# A collection name is one identifier, never a path: letters, digits, ``_``,
# ``.``, ``-`` and ``~`` (``<module id>~<name>`` is how a module's default grant
# names its own), starting with a letter, digit or ``_``. Backends put it in URL
# paths and file names, so it is checked before authorization and again by them.
COLLECTION_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.~-]{0,254}")


class InvalidCollectionNameError(ValueError):
    """A collection name outside ``COLLECTION_NAME`` (wire code ``INVALID_ARGUMENT``)."""


def check_collection_name(collection_name: object) -> str:
    """``collection_name`` if it is a valid collection name, else ``InvalidCollectionNameError``."""
    if not isinstance(collection_name, str) or not COLLECTION_NAME.fullmatch(
        collection_name
    ):
        raise InvalidCollectionNameError(
            f"Invalid collection name {collection_name!r}: letters, digits, "
            "'_', '.', '-' and '~' only, starting with a letter, digit or '_'"
        )
    return collection_name


class CollectionNotFoundError(LookupError):
    """No such collection, or one the caller may not see (wire code
    ``COLLECTION_NOT_FOUND``)."""

    def __init__(self, collection_name: str, message: str | None = None) -> None:
        self.collection_name = collection_name
        super().__init__(message or f"Collection {collection_name!r} not found")


@dataclass
class VectorDocument:
    id: str
    vector: np.ndarray
    metadata: dict[str, Any]
    payload: dict[str, Any] | None = None


@dataclass
class VectorPage:
    """One page of a collection's documents, in a stable adapter-defined order.

    ``next_cursor`` is opaque: pass it back as ``cursor`` to continue from the
    first document of the next page; ``None`` means this was the last page.
    """

    documents: list[VectorDocument]
    next_cursor: str | None = None


@dataclass
class CollectionInfo:
    name: str
    dimension: int | None
    distance_metric: str | None
    size: int


@dataclass
class SearchResult:
    id: str
    score: float
    vector: np.ndarray | None = None
    metadata: dict[str, Any] | None = None
    payload: dict[str, Any] | None = None


# Keyword search (``search_text``): the payload fields searched when none are named.
DEFAULT_TEXT_FIELDS = ("text",)
# The key under which the Qdrant adapters keep a document's ``payload`` in a point; a
# bare field name is looked up in the metadata (the point's top level), then there.
PAYLOAD_KEY = "payload"


def field_paths(field: str) -> list[str]:
    """Where a field of a keyword search or of its filter is looked up: a bare name in
    the metadata, then in the payload (``text`` and ``payload.text``); a dotted path as
    written."""
    if "." in field:
        return [field]
    return [field, f"{PAYLOAD_KEY}.{field}"]


def _resolve(document: VectorDocument, path: str) -> Any:
    value: Any = {**(document.metadata or {}), PAYLOAD_KEY: document.payload or {}}
    for part in path.split("."):
        if not isinstance(value, dict) or part not in value:
            return None
        value = value[part]
    return value


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, (list, tuple)):
        return [item for item in value if isinstance(item, str)]
    return []


def _equals(value: Any, wanted: Any) -> bool:
    if isinstance(value, (list, tuple)):
        return any(item == wanted for item in value)
    return value == wanted


def text_matches(
    document: VectorDocument,
    query: str,
    fields: list[str] | tuple[str, ...],
    filter: dict[str, Any] | None = None,
) -> bool:
    """Whether a document answers a keyword search, as the scanning adapters decide it:
    every word of ``query`` appears, case ignored, in one of the ``fields`` (a string,
    or a string of a list), and every ``filter`` key equals its value (any element of a
    list)."""
    for key, wanted in (filter or {}).items():
        if not any(_equals(_resolve(document, p), wanted) for p in field_paths(key)):
            return False
    words = query.lower().split()
    if not words:
        return False
    for field in fields:
        for path in field_paths(field):
            for text in _strings(_resolve(document, path)):
                lowered = text.lower()
                if all(word in lowered for word in words):
                    return True
    return False


def scan_text(
    documents: Iterator[VectorDocument],
    query: str,
    fields: list[str] | tuple[str, ...],
    k: int,
    filter: dict[str, Any] | None = None,
    include_vectors: bool = False,
) -> list[SearchResult]:
    """The first ``k`` documents that answer a keyword search, in the order given
    (``list_vectors`` order); unranked: every score is 1.0."""
    found: list[SearchResult] = []
    for document in documents:
        if not text_matches(document, query, fields, filter):
            continue
        found.append(
            SearchResult(
                id=document.id,
                score=1.0,
                vector=document.vector
                if include_vectors
                and document.vector is not None
                and document.vector.size
                else None,
                metadata=document.metadata,
                payload=document.payload,
            )
        )
        if len(found) >= k:
            break
    return found


class IVectorStorePort(ABC):
    @abstractmethod
    def initialize(self) -> None:
        pass

    @abstractmethod
    def create_collection(
        self,
        collection_name: str,
        dimension: int,
        distance_metric: str = "cosine",
        **kwargs,
    ) -> None:
        pass

    @abstractmethod
    def delete_collection(self, collection_name: str) -> None:
        pass

    @abstractmethod
    def list_collections(self) -> list[str]:
        pass

    @abstractmethod
    def store_vectors(
        self, collection_name: str, documents: list[VectorDocument]
    ) -> None:
        pass

    @abstractmethod
    def search(
        self,
        collection_name: str,
        query_vector: np.ndarray,
        k: int = 10,
        filter: dict[str, Any] | None = None,
        include_vectors: bool = False,
        include_metadata: bool = True,
    ) -> list[SearchResult]:
        pass

    @abstractmethod
    def search_text(
        self,
        collection_name: str,
        query: str,
        fields: list[str] | None = None,
        k: int = 10,
        filter: dict[str, Any] | None = None,
        include_vectors: bool = False,
    ) -> list[SearchResult]:
        """Keyword search: the documents whose text ``fields`` (``DEFAULT_TEXT_FIELDS``
        when None; see ``field_paths``) hold every word of ``query``, narrowed by exact
        ``filter`` values, at most ``k``. Unranked (every score is 1.0), metadata and
        payload included.

        A backend that cannot do it raises ``NotImplementedError`` and says so in
        ``supports_text_search``.
        """

    def supports_text_search(self) -> bool:
        """Whether ``search_text`` answers; False when it raises ``NotImplementedError``."""
        return False

    @abstractmethod
    def get_vector(
        self, collection_name: str, vector_id: str, include_vector: bool = True
    ) -> VectorDocument | None:
        pass

    @abstractmethod
    def update_vector(
        self,
        collection_name: str,
        vector_id: str,
        vector: np.ndarray | None = None,
        metadata: dict[str, Any] | None = None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        pass

    @abstractmethod
    def delete_vectors(self, collection_name: str, vector_ids: list[str]) -> None:
        pass

    @abstractmethod
    def count_vectors(self, collection_name: str) -> int:
        pass

    @abstractmethod
    def list_vectors(
        self,
        collection_name: str,
        limit: int = 100,
        cursor: str | None = None,
        include_vectors: bool = False,
    ) -> VectorPage:
        """Page through every document, metadata and payload included.

        Without ``include_vectors`` each document's vector is an empty array.
        """

    @contextmanager
    def list_vectors_stream(
        self, collection_name: str, *, include_vectors: bool = False
    ) -> Iterator[Iterator[VectorDocument]]:
        """Every document of the collection, in ``list_vectors`` order, read
        lazily inside the block. Read it once; leaving the block releases it.

        This default walks ``list_vectors`` pages of ``STREAM_PAGE`` documents,
        so memory holds one page and no lock is held between pages; adapters
        override it only when they can do better.
        """

        def documents() -> Iterator[VectorDocument]:
            cursor = None
            while True:
                page = self.list_vectors(
                    collection_name,
                    limit=STREAM_PAGE,
                    cursor=cursor,
                    include_vectors=include_vectors,
                )
                yield from page.documents
                if page.next_cursor is None:
                    return
                cursor = page.next_cursor

        yield documents()

    @abstractmethod
    def get_collection_info(self, collection_name: str) -> CollectionInfo:
        """Dimension and distance metric (``None`` when unknown) and size."""

    @abstractmethod
    def close(self) -> None:
        pass
