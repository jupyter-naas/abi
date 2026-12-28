from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class DatasetColumn(BaseModel):
    name: str
    type: str


class DatasetPartition(BaseModel):
    column: str
    transform: str


class DatasetInfo(BaseModel):
    name: str
    namespace: str
    columns: list[DatasetColumn]
    partitions: list[DatasetPartition]
    primary_key: list[str]
    snapshot_id: int
    location: str
    # On a table's page and after a write, best effort: None when the count failed.
    # The list leaves it None: its counts come from ``/rows``, per namespace.
    rows: int | None = None
    # When the last snapshot that changed the table was committed, and the size of
    # its live files (rows inlined in the catalog not counted). Null when unknown.
    updated_at: datetime | None = None
    size_bytes: int | None = None


class DatasetSnapshot(BaseModel):
    snapshot_id: int
    created_at: datetime


class DatasetHistoryResponse(BaseModel):
    snapshots: list[DatasetSnapshot]


class DatasetNamespaceAbout(BaseModel):
    """What the deployment says of a namespace (``dataset_namespaces``): its label and
    description, shown on the Datasets pages."""

    namespace: str
    label: str | None = None
    description: str | None = None


class DatasetListResponse(BaseModel):
    datasets: list[DatasetInfo]
    total: int
    # The namespaces of the listing the deployment says something of (#1935).
    namespaces: list[DatasetNamespaceAbout] = Field(default_factory=list)


class DatasetRowsResponse(BaseModel):
    """Rows per table of one namespace, for the tables the caller may list; a
    table whose count failed is left out."""

    namespace: str
    rows: dict[str, int]


class DatasetQueryRequest(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=100)
    sql: str = Field(..., min_length=1, max_length=20_000)
    snapshot_id: int | None = Field(default=None, ge=0)
    limit: int | None = Field(default=None, ge=1, le=5_000)


class DatasetQueryResponse(BaseModel):
    columns: list[str]
    rows: list[dict[str, Any]]
    truncated: bool = False
    limit: int = 0
