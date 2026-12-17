from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator


class GraphInfo(BaseModel):
    id: str
    uri: str
    label: str
    role_label: str = "unknown"
    can_write: bool = False


class GraphPack(BaseModel):
    role_label: str
    graphs: list[GraphInfo]


class GraphAccessTarget(BaseModel):
    """One target of the create form's Access section: another workspace (to read or
    to write) or the creating workspace's organization (to read)."""

    kind: Literal["workspace", "organization"]
    id: str = Field(..., min_length=1, max_length=100)
    access: Literal["read", "write"] = "read"


class GraphCreate(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=100)
    label: str = Field(..., min_length=1, max_length=200)
    description: str | None = Field(None, min_length=1, max_length=200)
    role_label: str = Field(default="unknown", min_length=1, max_length=100)
    # Who else the graph is given to; the creating workspace always holds it.
    access: list[GraphAccessTarget] = Field(default_factory=list, max_length=200)


class GraphDetail(BaseModel):
    id: str
    uri: str
    label: str
    description: str | None = None
    role_label: str = "unknown"


class GraphUpdate(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=100)
    uri: str = Field(..., min_length=1)
    label: str = Field(..., min_length=1, max_length=200)
    description: str | None = Field(None, max_length=200)
    role_label: str = Field(default="unknown", min_length=1, max_length=100)


class GraphClear(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=100)
    uri: str = Field(..., min_length=1)


class GraphDelete(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=100)
    uri: str = Field(..., min_length=1)


class IndividualRelationItem(BaseModel):
    predicate_uri: str = Field(..., min_length=1)
    other_uri: str = Field(..., min_length=1)


class IndividualCreate(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=100)
    graph_uri: str = Field(..., min_length=1)
    label: str = Field(..., min_length=1, max_length=500)
    class_uri: str | None = Field(default=None, min_length=1)
    properties: dict[str, str] = Field(default_factory=dict)
    relations: list[IndividualRelationItem] = Field(default_factory=list)


class DiscoveryRangeOption(BaseModel):
    uri: str
    label: str
    kind: str  # "class" | "individual"


class DiscoveryClassObjectProperty(BaseModel):
    uri: str
    label: str
    range_options: list[DiscoveryRangeOption] = Field(default_factory=list)


class DiscoveryRelationTargetsRequest(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=100)
    graph_uri: str = Field(..., min_length=1)
    range_class_uris: list[str] = Field(default_factory=list)
    individual_uris: list[str] = Field(default_factory=list)
    search: str = ""
    limit: int = Field(default=200, ge=1, le=1000)


class DiscoveryRelationTarget(BaseModel):
    uri: str
    label: str
    class_uri: str = ""
    class_label: str = ""


class DiscoveryClassMeta(BaseModel):
    class_uri: str
    class_label: str
    bfo_parent_iri: str = ""
    bfo_parent_label: str = ""


class IndividualDelete(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=100)
    graph_uri: str = Field(..., min_length=1)
    individual_uri: str = Field(..., min_length=1)
    # Remove instance's typed count: removed only when that many triples are there still.
    expected_triples: int | None = Field(default=None, ge=0)


class IndividualValueItem(BaseModel):
    predicate_uri: str = Field(..., min_length=1)
    value: str
    kind: Literal["literal", "iri"] = "literal"
    # "in": an incoming relation, (value, predicate, individual).
    direction: Literal["out", "in"] = "out"


class IndividualSave(BaseModel):
    """An individual's page saved: its triples to remove, then those to insert."""

    workspace_id: str = Field(..., min_length=1, max_length=100)
    graph_uri: str = Field(..., min_length=1)
    individual_uri: str = Field(..., min_length=1)
    remove: list[IndividualValueItem] = Field(default_factory=list, max_length=500)
    add: list[IndividualValueItem] = Field(default_factory=list, max_length=500)


class GraphLogoUpdate(BaseModel):
    """A graph's logo: a URL (``kind="url"``), a storage path (``"path"``), or none."""

    workspace_id: str = Field(..., min_length=1, max_length=100)
    graph_uri: str = Field(..., min_length=1)
    kind: Literal["url", "path"] | None = None
    value: str = Field(default="", max_length=2048)


class TermDefinitionsRequest(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=100)
    graph_uri: str = Field(..., min_length=1)
    iris: list[str] = Field(default_factory=list, max_length=500)


class IndividualTriplesRequest(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=100)
    graph_uri: str = Field(..., min_length=1)
    individual_uri: str = Field(..., min_length=1)


class AddDataPropertyRequest(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=100)
    graph_uri: str = Field(..., min_length=1)
    individual_uri: str = Field(..., min_length=1)
    predicate_uri: str = Field(..., min_length=1)
    value: str = Field(..., min_length=1)


class DeleteDataPropertyRequest(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=100)
    graph_uri: str = Field(..., min_length=1)
    individual_uri: str = Field(..., min_length=1)
    predicate_uri: str = Field(..., min_length=1)
    value: str


class UpdateDataPropertyRequest(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=100)
    graph_uri: str = Field(..., min_length=1)
    individual_uri: str = Field(..., min_length=1)
    predicate_uri: str = Field(..., min_length=1)
    old_value: str
    new_value: str = Field(..., min_length=1)


class AddObjectPropertyRequest(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=100)
    graph_uri: str = Field(..., min_length=1)
    individual_uri: str = Field(..., min_length=1)
    predicate_uri: str = Field(..., min_length=1)
    other_uri: str = Field(..., min_length=1)


class DeleteObjectPropertyRequest(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=100)
    graph_uri: str = Field(..., min_length=1)
    individual_uri: str = Field(..., min_length=1)
    predicate_uri: str = Field(..., min_length=1)
    other_uri: str = Field(..., min_length=1)


class UpdateObjectPropertyRequest(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=100)
    graph_uri: str = Field(..., min_length=1)
    individual_uri: str = Field(..., min_length=1)
    old_predicate_uri: str = Field(..., min_length=1)
    old_other_uri: str = Field(..., min_length=1)
    new_predicate_uri: str = Field(..., min_length=1)
    new_other_uri: str = Field(..., min_length=1)


class GraphOverview(BaseModel):
    kpis: dict[str, Any]
    instances_by_class: list[dict[str, Any]]


class GraphNode(BaseModel):
    id: str
    workspace_id: str
    type: str
    label: str
    properties: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime | None = None
    updated_at: datetime | None = None


class GraphEdge(BaseModel):
    id: str
    workspace_id: str
    source_id: str
    target_id: str
    source_label: str
    target_label: str
    type: str
    properties: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime | None = None
    updated_at: datetime | None = None


class GraphData(BaseModel):
    nodes: list[GraphNode]
    edges: list[GraphEdge]


# ── Discovery schemas ────────────────────────────────────────────────────────


class DiscoveryClass(BaseModel):
    uri: str
    label: str
    count: int


class DiscoveryProperty(BaseModel):
    uri: str
    label: str
    kind: str


class DiscoveryInstance(BaseModel):
    uri: str
    label: str
    class_uri: str
    class_label: str
    properties: dict[str, str] = Field(default_factory=dict)
    object_properties: dict[str, dict[str, str]] = Field(default_factory=dict)
    domain_relations_count: int = 0
    range_relations_count: int = 0
    properties_count: int = 0
    bfo_bucket_uri: str = ""
    bfo_bucket_label: str = ""


class DiscoveryDataPropertyItem(BaseModel):
    predicate_uri: str
    predicate_label: str
    value: str


class DiscoveryInspectorRelationItem(BaseModel):
    role: str
    predicate_uri: str
    predicate_label: str
    other_uri: str
    other_label: str


class DiscoveryInstanceDetail(BaseModel):
    uri: str
    label: str
    class_uri: str
    class_label: str
    data_properties: list[DiscoveryDataPropertyItem] = Field(default_factory=list)
    relations: list[DiscoveryInspectorRelationItem] = Field(default_factory=list)


class DiscoveryInstanceDetailRequest(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=100)
    # An instance's triples can be split across several named graphs (e.g. its
    # rdf:type in one graph, its data properties in another). Pass every selected
    # graph in `graph_uris` so the detail query spans them all. `graph_uri` is
    # kept for back-compat with older callers that send a single graph.
    graph_uri: str | None = Field(default=None, min_length=1)
    graph_uris: list[str] = Field(default_factory=list)
    instance_uri: str = Field(..., min_length=1)

    @model_validator(mode="after")
    def _merge_graph_uris(self) -> DiscoveryInstanceDetailRequest:
        merged: list[str] = []
        for g in [*self.graph_uris, *([self.graph_uri] if self.graph_uri else [])]:
            if g and g not in merged:
                merged.append(g)
        if not merged:
            raise ValueError("at least one of graph_uri or graph_uris is required")
        self.graph_uris = merged
        return self


class DiscoveryRelationType(BaseModel):
    uri: str
    label: str
    count: int


class DiscoveryRelationRow(BaseModel):
    relation_uri: str
    relation_label: str
    domain_uri: str
    domain_label: str
    domain_class_uri: str
    domain_class_label: str
    range_uri: str
    range_label: str
    range_class_uri: str
    range_class_label: str
    role: str = "domain"


class DiscoveryPropertiesRequest(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=100)
    graph_uri: str = Field(..., min_length=1)
    class_uris: list[str] = Field(default_factory=list)


class DiscoveryInstancesRequest(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=100)
    graph_uri: str = Field(..., min_length=1)
    class_uris: list[str] = Field(default_factory=list)
    property_uris: list[str] = Field(default_factory=list)
    search: str = ""
    limit: int | None = Field(default=None, ge=1, le=5000)
    offset: int = Field(default=0, ge=0)
    enrich: bool = True


class DiscoveryRelationTypesRequest(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=100)
    graph_uri: str = Field(..., min_length=1)
    instance_uris: list[str] = Field(default_factory=list)
    graph_level: bool = False


class DiscoveryRelationsRequest(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=100)
    graph_uri: str = Field(..., min_length=1)
    instance_uris: list[str] = Field(default_factory=list)
    relation_uris: list[str] = Field(default_factory=list)
    limit: int = Field(default=5000, ge=1, le=50000)


class DiscoveryTripleInput(BaseModel):
    s: str = Field(..., min_length=1)
    p: str = Field(..., min_length=1)
    o: str = ""
    is_literal: bool = False


class DiscoveryTriplesExportRequest(BaseModel):
    workspace_id: str = Field(..., min_length=1, max_length=100)
    triples: list[DiscoveryTripleInput] = Field(default_factory=list)
    format: str = Field(default="ttl", pattern="^(nt|ttl|owl)$")


class DiscoveryTriplesExportResponse(BaseModel):
    content: str
    filename: str
    media_type: str


class GraphKpis(BaseModel):
    individuals: int
    relations: int
    properties: int
    classes: int
    stale: bool = False
    """Served from an expired cache entry; a refresh is running in the background."""


class GraphAnalysis(BaseModel):
    total_triples: int
    total_subjects: int
    named_individuals_subjects: int
    named_individuals_triples: int
    classes_subjects: int
    classes_triples: int
    object_properties_subjects: int
    object_properties_triples: int
    datatype_properties_subjects: int
    datatype_properties_triples: int
    restrictions_subjects: int
    restrictions_triples: int
    unknown_subjects: int
    unknown_triples: int


# ── Network schema (class-level aggregation) ─────────────────────────────────


class NetworkSchemaNode(BaseModel):
    class_uri: str
    class_label: str
    count: int
    bfo_parent_iri: str = ""


class NetworkSchemaEdge(BaseModel):
    source_class_uri: str
    target_class_uri: str
    relation_uri: str
    relation_label: str
    count: int


class NetworkSchema(BaseModel):
    nodes: list[NetworkSchemaNode]
    edges: list[NetworkSchemaEdge]
    stale: bool = False
    """Served from an expired cache entry; a refresh is running in the background."""


# ── Network node schemas ─────────────────────────────────────────────────────


class NetworkNodePropertiesRequest(BaseModel):
    workspace_id: str
    graph_uri: str
    class_uri: str


class NetworkNodeInstancesRequest(BaseModel):
    workspace_id: str
    graph_uri: str
    class_uri: str
    property_uris: list[str] = []
    limit: int = Field(default=500, ge=1, le=5000)
    enrich: bool = False
