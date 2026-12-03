"""The vectors domain's data and errors, free of FastAPI."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

# The distance metrics every vector store adapter supports.
DISTANCES = ("cosine", "euclidean", "l2", "dot", "l1")

# Where a collection's embedding model comes from: the setting Nexus stores, the model
# its first vector records (``metadata.embedding_model``), or nowhere.
ModelSource = Literal["setting", "vectors", "none"]


@dataclass(frozen=True)
class VectorCollectionData:
    """A collection as a workspace sees it. ``workspace_id``: the workspace it is
    placed in, None for the platform's. ``embedding_model``: the model a text query is
    embedded with (``model_source`` says where it comes from), None when it has none.
    ``keyword_search``: whether the store searches it by keyword."""

    name: str
    dimension: int | None
    distance: str | None
    vectors: int
    workspace_id: str | None = None
    embedding_model: str | None = None
    model_source: ModelSource = "none"
    keyword_search: bool = False


@dataclass(frozen=True)
class VectorDocumentData:
    id: str
    metadata: dict[str, Any] = field(default_factory=dict)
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
    vector: list[float] | None = None


@dataclass(frozen=True)
class EmbeddingModel:
    """The model a collection's vectors were embedded with, and its dimension."""

    name: str
    dimension: int


@dataclass(frozen=True)
class CollectionModelSetting:
    """The embedding model Nexus records for a collection (table
    ``vector_collection_models``): a model registry id and its dimension."""

    collection: str
    embedding_model: str
    dimension: int | None
    updated_by: str | None = None
    updated_at: datetime | None = None


@dataclass(frozen=True)
class RegistryEmbeddingModel:
    """An embedding model of the engine's model registry. ``dimension`` is None when
    the registry does not say it."""

    id: str
    name: str
    provider: str
    dimension: int | None
    default: bool = False


@dataclass(frozen=True)
class QueryInstruction:
    """How the model registry says a model expects a search query: ``template`` names
    ``{text}`` and optionally ``{task}``; ``task`` None takes the generic retrieval
    task (``query_instructions.RETRIEVAL_TASK``)."""

    template: str
    task: str | None = None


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


class UnknownEmbeddingModelError(ValueError):
    """No embedding model of that id in the model registry (400)."""

    def __init__(self, model_id: str) -> None:
        self.model_id = model_id
        super().__init__(f"No embedding model {model_id!r} in the model registry")


class ModelDimensionMismatchError(ValueError):
    """The model's dimension is not the collection's (409)."""

    def __init__(self, model_id: str, model_dimension: int, dimension: int) -> None:
        self.model_id = model_id
        super().__init__(
            f"The embedding model {model_id} writes vectors of {model_dimension}; "
            f"the collection holds vectors of {dimension}"
        )


__all__ = [
    "DISTANCES",
    "CollectionModelSetting",
    "EmbeddingFailedError",
    "EmbeddingModel",
    "ModelDimensionMismatchError",
    "ModelSource",
    "QueryInstruction",
    "RegistryEmbeddingModel",
    "UnknownEmbeddingModelError",
    "VectorCollectionData",
    "VectorCollectionExistsError",
    "VectorDocumentData",
    "VectorHitData",
    "VectorNotFoundError",
    "VectorPageData",
    "VectorRequestError",
    "VectorServiceUnavailableError",
]
