from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

Distance = Literal["cosine", "euclidean", "l2", "dot", "l1"]

MAX_DIMENSION = 65_536
MAX_PAGE = 500
MAX_K = 100
MAX_DELETE = 1_000


class VectorCollection(BaseModel):
    name: str
    # None when the backend cannot say (named vectors, for instance).
    dimension: int | None = None
    distance: str | None = None
    vectors: int
    # The workspace it is placed in; None for the platform's (or an organization's).
    workspace_id: str | None = None
    # Its detail only (``GET /{collection}``): the model its vectors record, which a text
    # search embeds the query with; None when they record none (``text_search`` false).
    embedding_model: str | None = None
    text_search: bool = False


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
    this", itself left out) or ``text`` (embedded with the collection's model)."""

    vector: list[float] | None = Field(default=None, min_length=1, max_length=MAX_DIMENSION)
    id: str | None = Field(default=None, min_length=1, max_length=512)
    text: str | None = Field(default=None, min_length=1, max_length=8_000)
    k: int = Field(default=10, ge=1, le=MAX_K)
    include_vectors: bool = False

    @model_validator(mode="after")
    def _one_mode(self) -> VectorSearchRequest:
        given = [m for m in ("vector", "id", "text") if getattr(self, m) is not None]
        if len(given) != 1:
            raise ValueError("Search by exactly one of vector, id or text")
        return self

    @property
    def mode(self) -> Literal["vector", "id", "text"]:
        if self.vector is not None:
            return "vector"
        return "id" if self.id is not None else "text"


class VectorHit(BaseModel):
    id: str
    score: float
    metadata: dict[str, Any] | None = None
    payload: dict[str, Any] | None = None
    vector: list[float] | None = None


class VectorSearchResponse(BaseModel):
    mode: Literal["vector", "id", "text"]
    hits: list[VectorHit]


class CreateVectorCollectionRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    dimension: int = Field(..., ge=1, le=MAX_DIMENSION)
    distance: Distance = "cosine"


class DeleteVectorsRequest(BaseModel):
    ids: list[str] = Field(..., min_length=1, max_length=MAX_DELETE)
