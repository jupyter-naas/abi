import dataclasses
import re
import warnings
from abc import ABC, abstractmethod
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import InitVar, dataclass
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


# A collection's embedding model: the name of the model its vectors come from, an
# attribute of the collection (docs/adr/20261203_vector_collection_model_in_core.md).
# One per collection; the store never embeds, it records the name and returns it.
EMBEDDING_MODEL_KEY = "embedding_model"
MAX_EMBEDDING_MODEL_LENGTH = 255


class InvalidEmbeddingModelError(ValueError):
    """An embedding model name that is not None nor a non-empty string without
    surrounding spaces, at most 255 characters (wire code ``INVALID_ARGUMENT``)."""


def check_embedding_model(embedding_model: object) -> str | None:
    """``embedding_model`` if it is None or a valid model name, else
    ``InvalidEmbeddingModelError``."""
    if embedding_model is None:
        return None
    if (
        not isinstance(embedding_model, str)
        or not embedding_model.strip()
        or embedding_model != embedding_model.strip()
        or len(embedding_model) > MAX_EMBEDDING_MODEL_LENGTH
    ):
        raise InvalidEmbeddingModelError(
            f"Invalid embedding model {embedding_model!r}: a non-empty name without "
            f"surrounding spaces, at most {MAX_EMBEDDING_MODEL_LENGTH} characters"
        )
    return embedding_model


class EmbeddingModelLockedError(Exception):
    """The embedding model recorded on a collection holding vectors cannot change
    nor be cleared: its vectors would no longer be comparable with new ones. Re-embed into a new
    collection instead (wire code ``EMBEDDING_MODEL_LOCKED``)."""

    def __init__(
        self,
        collection_name: str,
        current: str | None = None,
        requested: str | None = None,
        size: int | None = None,
        message: str | None = None,
    ) -> None:
        self.collection_name = collection_name
        self.current = current
        self.requested = requested
        self.size = size
        super().__init__(
            message
            or (
                f"Collection {collection_name!r} holds {size} vectors made with "
                f"{current!r}: its embedding model cannot change to {requested!r}. "
                "Re-embed into a new collection."
            )
        )


def must_write_embedding_model(
    collection_name: str,
    current: str | None,
    wanted: str | None,
    size: int,
    correct: bool = False,
) -> bool:
    """The rule of ``set_collection_embedding_model``, for the adapters: False when
    ``wanted`` is already recorded (nothing to do); True for a first model on a
    collection that records none, filled or not (it says what its vectors already
    are), and for any change on an empty collection (write it);
    ``EmbeddingModelLockedError`` for a recorded model replaced or cleared while the
    collection holds vectors, unless ``correct``: the record was wrong, and is
    corrected (the vectors are left as they are)."""
    if current == wanted:
        return False
    if current is None:
        return True
    if size > 0 and not correct:
        raise EmbeddingModelLockedError(collection_name, current, wanted, size)
    return True


# The data attached to a vector is its ``metadata``: the term of Pinecone, Chroma,
# LangChain, LlamaIndex and sqlite-vec. Each adapter maps it to its backend's own term
# (Qdrant: the point's payload). Older code also kept a nested dict, ``payload``, which
# the Qdrant adapters stored under this key of the point (sqlite-vec: a column); it is
# read back merged into the metadata, and never written any more
# (docs/adr/20261203_vector_store_metadata.md). A metadata key named ``payload`` holding
# a dict is therefore read back flattened: don't use that key.
LEGACY_PAYLOAD_KEY = "payload"


def merge_legacy_payload(
    metadata: dict[str, Any] | None, payload: Any
) -> dict[str, Any]:
    """``metadata`` with the keys of a legacy nested ``payload`` added: metadata keys win
    on a clash. A ``payload`` that is not a dict is no legacy payload: it is kept as the
    ``payload`` metadata key it is."""
    merged = dict(metadata or {})
    if isinstance(payload, dict):
        return {**payload, **merged}
    if payload is not None:
        merged.setdefault(LEGACY_PAYLOAD_KEY, payload)
    return merged


def metadata_from_stored(
    stored: dict[str, Any] | None, hidden: frozenset[str] = frozenset()
) -> dict[str, Any]:
    """The metadata of a stored object holding it at its root (a Qdrant point's
    payload): its keys but the ``hidden`` ones, with a legacy nested ``payload`` merged
    in (root keys win)."""
    stored = stored or {}
    root = {
        key: value
        for key, value in stored.items()
        if key != LEGACY_PAYLOAD_KEY and key not in hidden
    }
    return merge_legacy_payload(root, stored.get(LEGACY_PAYLOAD_KEY))


def warn_payload_deprecated(argument: str, stacklevel: int = 3) -> None:
    """The ``DeprecationWarning`` of a caller still passing a nested payload."""
    warnings.warn(
        f"{argument} is deprecated: pass the keys in metadata instead (they are "
        "merged into it, metadata keys win). It will be removed.",
        DeprecationWarning,
        stacklevel=stacklevel,
    )


@dataclass
class VectorDocument:
    """A vector and its metadata.

    ``payload=`` is deprecated: it warns and is merged into ``metadata`` (metadata keys
    win); the document keeps no ``payload``.
    """

    id: str
    vector: np.ndarray
    metadata: dict[str, Any] = dataclasses.field(default_factory=dict)
    payload: InitVar[dict[str, Any] | None] = None

    def __post_init__(self, payload: dict[str, Any] | None) -> None:
        if payload is not None:
            warn_payload_deprecated("VectorDocument(payload=...)", stacklevel=4)
            self.metadata = merge_legacy_payload(self.metadata, payload)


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
    # The model its vectors come from; None when nothing is recorded.
    embedding_model: str | None = None


@dataclass
class SearchResult:
    """A hit: ``metadata`` is None when it was not asked for.

    ``payload=`` is deprecated, as on ``VectorDocument``."""

    id: str
    score: float
    vector: np.ndarray | None = None
    metadata: dict[str, Any] | None = None
    payload: InitVar[dict[str, Any] | None] = None

    def __post_init__(self, payload: dict[str, Any] | None) -> None:
        if payload is not None:
            warn_payload_deprecated("SearchResult(payload=...)", stacklevel=4)
            self.metadata = merge_legacy_payload(self.metadata, payload)


# Keyword search (``search_text``): the metadata fields searched when none are named.
DEFAULT_TEXT_FIELDS = ("text",)


def field_paths(field: str) -> list[str]:
    """Where a field of a keyword search or of a filter is looked up in a stored point:
    a bare name at the metadata's top level, then in a legacy nested payload (``text``
    and ``payload.text``, for points written before metadata was the one field); a
    dotted path as written. Adapters that read the metadata merged
    (``metadata_from_stored``) only need the first."""
    if "." in field:
        return [field]
    return [field, f"{LEGACY_PAYLOAD_KEY}.{field}"]


def _resolve(document: VectorDocument, path: str) -> Any:
    value: Any = document.metadata or {}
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
        embedding_model: str | None = None,
        **kwargs,
    ) -> None:
        """Create the collection, recording ``embedding_model`` (None: nothing)."""

    @abstractmethod
    def set_collection_embedding_model(
        self,
        collection_name: str,
        embedding_model: str | None,
        correct: bool = False,
    ) -> None:
        """Record the collection's embedding model (None clears it). The model already
        recorded is a no-op; a first model on a collection that records none is
        written, filled or not; replacing or clearing a recorded one only while the
        collection holds no vector, else ``EmbeddingModelLockedError``, unless
        ``correct`` (a wrong record corrected; ``must_write_embedding_model``)."""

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
        ``filter`` values, at most ``k``. Unranked (every score is 1.0), metadata
        included.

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
        """Page through every document, metadata included.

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
        """Dimension and distance metric (``None`` when unknown), size and embedding
        model (``None`` when nothing is recorded)."""

    @abstractmethod
    def close(self) -> None:
        pass
