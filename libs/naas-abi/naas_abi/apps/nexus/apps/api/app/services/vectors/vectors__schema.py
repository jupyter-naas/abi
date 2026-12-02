"""The vectors domain's data and errors, free of FastAPI."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# The distance metrics every vector store adapter supports.
DISTANCES = ("cosine", "euclidean", "l2", "dot", "l1")


@dataclass(frozen=True)
class VectorCollectionData:
    """A collection as a workspace sees it. ``workspace_id``: the workspace it is
    placed in, None for the platform's. ``embedding_model``: the model its vectors
    record (``metadata.embedding_model``), None when they record none."""

    name: str
    dimension: int | None
    distance: str | None
    vectors: int
    workspace_id: str | None = None
    embedding_model: str | None = None


@dataclass(frozen=True)
class VectorDocumentData:
    id: str
    metadata: dict[str, Any] = field(default_factory=dict)
    payload: dict[str, Any] | None = None
    vector: list[float] | None = None


@dataclass(frozen=True)
class VectorPageData:
    documents: list[VectorDocumentData]
    next_cursor: str | None


@dataclass(frozen=True)
class VectorHitData:
    id: str
    score: float
    metadata: dict[str, Any] | None = None
    payload: dict[str, Any] | None = None
    vector: list[float] | None = None


@dataclass(frozen=True)
class EmbeddingModel:
    """The model a collection's vectors were embedded with, and its dimension."""

    name: str
    dimension: int


class VectorServiceUnavailableError(RuntimeError):
    def __init__(self) -> None:
        super().__init__("This deployment has no vector store")


class VectorRequestError(ValueError):
    """A request the collection cannot answer as asked (400): a vector of the wrong
    dimension, a text search on a collection that records no embedding model."""


class VectorNotFoundError(LookupError):
    """No vector of that id in the collection (404)."""

    def __init__(self, collection: str, vector_id: str) -> None:
        self.collection = collection
        self.vector_id = vector_id
        super().__init__(f"No vector {vector_id!r} in collection {collection!r}")


class VectorCollectionExistsError(ValueError):
    """A collection of that name exists already (409)."""

    def __init__(self, name: str) -> None:
        self.name = name
        super().__init__(f"A collection named {name} already exists")


class EmbeddingFailedError(RuntimeError):
    """The collection's embedding model did not embed the query (502)."""


__all__ = [
    "DISTANCES",
    "EmbeddingFailedError",
    "EmbeddingModel",
    "VectorCollectionData",
    "VectorCollectionExistsError",
    "VectorDocumentData",
    "VectorHitData",
    "VectorNotFoundError",
    "VectorPageData",
    "VectorRequestError",
    "VectorServiceUnavailableError",
]
