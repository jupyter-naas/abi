from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, model_validator

Distance = Literal["cosine", "euclidean", "l2", "dot", "l1"]
ModelSource = Literal["setting", "vectors", "none"]
SearchMode = Literal["vector", "id", "text", "keyword"]

MAX_DIMENSION = 65_536
MAX_PAGE = 500
MAX_K = 100
MAX_DELETE = 1_000
MAX_FIELDS = 20


class VectorCollection(BaseModel):
    name: str
    # None when the backend cannot say (named vectors, for instance).
    dimension: int | None = None
    distance: str | None = None
    vectors: int
    # The workspace it is placed in; None for the platform's (or an organization's).
    workspace_id: str | None = None
    # The model a semantic search embeds the query with (a model registry id), and where
    # it comes from: the setting Nexus stores, the first vector's metadata, or none
    # (``text_search`` false).
    embedding_model: str | None = None
    model_source: ModelSource = "none"
    text_search: bool = False
    # Whether the store searches it by keyword (``keyword`` in a search).
    keyword_search: bool = False


class VectorCollectionListResponse(BaseModel):
    collections: list[VectorCollection]
    total: int


class PlatformVectorCollection(VectorCollection):
    """A collection as Platform Settings lists it (``/admin/collections``): with the name
    of the workspace it is placed in (None: the platform's, or a name the database lacks)."""

    workspace_name: str | None = None


class PlatformVectorCollectionListResponse(BaseModel):
    collections: list[PlatformVectorCollection]
    total: int


class VectorDocument(BaseModel):
    id: str
    metadata: dict[str, Any] = Field(default_factory=dict)
    payload: dict[str, Any] | None = None
    # Only with ``include_vectors=true``.
    vector: list[float] | None = None


class VectorPageResponse(BaseModel):
    vectors: list[VectorDocument]
    # Pass back as ``cursor`` for the next page; null on the last one.
    next_cursor: str | None = None
    limit: int


class VectorSearchRequest(BaseModel):
    """Exactly one of ``vector`` (the query itself), ``id`` (a stored vector's: "more like
    this", itself left out), ``text`` (semantic: embedded with the collection's model) or
    ``keyword`` (every word in the text ``fields``, metadata keys, ``text`` by default,
    narrowed by exact ``filters``, ``metadata key = value``; unranked). A key missing from
    the metadata is looked up in the legacy nested ``payload`` (``payload.<key>`` names it
    there; S5 drops it). ``min_score`` keeps the nearer hits of a vector search."""

    vector: list[float] | None = Field(default=None, min_length=1, max_length=MAX_DIMENSION)
    id: str | None = Field(default=None, min_length=1, max_length=512)
    text: str | None = Field(default=None, min_length=1, max_length=8_000)
    keyword: str | None = Field(default=None, min_length=1, max_length=1_000)
    # Metadata keys.
    fields: list[Annotated[str, Field(min_length=1, max_length=255)]] | None = Field(
        default=None, max_length=MAX_FIELDS
    )
    filters: dict[str, str | int | float | bool] | None = Field(default=None, max_length=MAX_FIELDS)
    min_score: float | None = None
    k: int = Field(default=10, ge=1, le=MAX_K)
    include_vectors: bool = False

    @model_validator(mode="after")
    def _one_mode(self) -> VectorSearchRequest:
        given = [m for m in ("vector", "id", "text", "keyword") if getattr(self, m) is not None]
        if len(given) != 1:
            raise ValueError("Search by exactly one of vector, id, text or keyword")
        return self

    @property
    def mode(self) -> SearchMode:
        if self.vector is not None:
            return "vector"
        if self.id is not None:
            return "id"
        return "text" if self.text is not None else "keyword"


class VectorHit(BaseModel):
    """A search hit: its score is 1 for an unranked keyword hit."""

    id: str
    score: float
    metadata: dict[str, Any] | None = None
    payload: dict[str, Any] | None = None
    vector: list[float] | None = None


class VectorSearchResponse(BaseModel):
    mode: SearchMode
    hits: list[VectorHit]


class CreateVectorCollectionRequest(BaseModel):
    """``dimension``, or an ``embedding_model`` (a registry id) that says it: the
    collection then records the model, and a text query is embedded with it."""

    name: str = Field(..., min_length=1, max_length=255)
    dimension: int | None = Field(default=None, ge=1, le=MAX_DIMENSION)
    distance: Distance = "cosine"
    embedding_model: str | None = Field(default=None, min_length=1, max_length=255)


class SetCollectionModelRequest(BaseModel):
    """The collection's embedding model, a registry id; null forgets the setting."""

    embedding_model: str | None = Field(default=None, min_length=1, max_length=255)


class EmbeddingModelOption(BaseModel):
    """An embedding model of the model registry. ``dimension`` is null when it does not
    say it; ``default``: the registry's default embedding model."""

    id: str
    name: str
    provider: str
    dimension: int | None = None
    default: bool = False


class EmbeddingModelListResponse(BaseModel):
    models: list[EmbeddingModelOption]


class DeleteVectorsRequest(BaseModel):
    ids: list[str] = Field(..., min_length=1, max_length=MAX_DELETE)
