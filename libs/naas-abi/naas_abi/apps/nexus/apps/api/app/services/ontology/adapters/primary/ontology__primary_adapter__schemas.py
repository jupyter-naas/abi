from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class OntologyItem(BaseModel):
    id: str
    name: str
    type: str
    description: str | None = None
    example: str | None = None
    parent_id: str | None = None
    parent_name: str | None = None
    created_at: datetime = Field(default_factory=datetime.now)
    updated_at: datetime = Field(default_factory=datetime.now)


class ReferenceClass(BaseModel):
    iri: str
    label: str
    definition: str | None = None
    examples: str | None = None
    sub_class_of: list[str] | None = None


class ReferenceProperty(BaseModel):
    iri: str
    label: str
    definition: str | None = None
    inverse_of: str | None = None


class ReferenceOntology(BaseModel):
    id: str
    name: str
    file_path: str
    format: str
    classes: list[ReferenceClass]
    properties: list[ReferenceProperty]
    imported_at: datetime


class OntologyFileStats(BaseModel):
    """What the Ontology page counts of one file, computed in the background: its
    declarations (``types``, the ``owl:Ontology`` included) and how many carry a
    label, a definition and an example; ``coverage`` the mean of those three ratios."""

    types: int
    label: int
    definition: int
    example: int
    coverage: float | None = None
    computed_at: str


class OntologyFileItem(BaseModel):
    name: str
    path: str
    module_name: str
    submodule_name: str | None = None
    description: str | None = None
    license: str | None = None
    contributors: list[str] | None = None
    date: str | None = None
    imports: list[str] | None = None
    # ``module``: a module's file, read-only; ``workspace``: created in a workspace.
    source: Literal["module", "workspace"] = "module"
    iri: str | None = None
    # The workspace that made a created ontology, and whether the caller may add
    # classes and properties to it from this workspace.
    workspace_id: str | None = None
    editable: bool = False
    # The read model's counts of this ontology (#1737), None while being computed.
    stats: OntologyFileStats | None = None


class OntologyAccessTarget(BaseModel):
    """One target of the create form's Access section: another workspace or the
    creating workspace's organization, each given the ontology to read."""

    kind: Literal["workspace", "organization"]
    id: str = Field(..., min_length=1, max_length=100)
    access: Literal["read", "write"] = "read"


class OntologyCreate(BaseModel):
    # The PascalCase name of its IRI (``<namespace><Name>``); the form suggests it.
    name: str = Field(..., min_length=1, max_length=100)
    label: str = Field(..., min_length=1, max_length=200)
    description: str | None = Field(None, max_length=2000)
    # Who else it is given to; the creating workspace always holds it.
    access: list[OntologyAccessTarget] = Field(default_factory=list, max_length=200)


class CreatedOntology(BaseModel):
    iri: str
    name: str
    label: str
    description: str | None = None
    path: str
    source: Literal["workspace"] = "workspace"
    workspace_id: str
    created: datetime


class ImportedOntology(CreatedOntology):
    """An ontology imported from a file (#2199): saved, given to its workspace."""

    source_file: str
    triples: int
    classes: int
    properties: int


class ImportLimits(BaseModel):
    """What an import accepts, said before the file is chosen."""

    formats: list[str]
    max_bytes: int


class OntologyUpdate(BaseModel):
    """An ontology's label and description: what is given changes (an empty description
    removes it)."""

    label: str | None = Field(None, min_length=1, max_length=200)
    description: str | None = Field(None, max_length=2000)
    # The version the change was made from (#2200): refused (409) when another came since.
    base_version: int | None = Field(None, ge=1)


class UpdatedOntology(CreatedOntology):
    changed: bool
    # Its latest version after the change (#2200); None where no history is kept.
    version: int | None = None


class TermUpdate(BaseModel):
    """A term of an ontology of this workspace, changed: what is given changes (an empty
    definition removes it; ``parents``, ``domain`` and ``range`` are the named values)."""

    ontology: str = Field(..., min_length=1, max_length=4096, description="The ontology's IRI")
    iri: str = Field(..., min_length=1, max_length=4096, description="The term's IRI")
    label: str | None = Field(None, min_length=1, max_length=200)
    definition: str | None = Field(None, max_length=2000)
    parents: list[str] | None = Field(None, max_length=50)
    domain: list[str] | None = Field(None, max_length=50)
    range: list[str] | None = Field(None, max_length=50)
    # The version the change was made from (#2200): refused (409) when another came since.
    base_version: int | None = Field(None, ge=1)


class AddedTerm(OntologyItem):
    # The version the term's addition made (#2200), for the next change to name.
    version: int | None = None


class UpdatedTerm(OntologyItem):
    changed: bool
    version: int | None = None


class TermReference(BaseModel):
    """A term that names another: what deleting the other takes from it."""

    iri: str
    label: str
    type: str


class DeletedTerm(BaseModel):
    iri: str
    references: list[TermReference]
    version: int | None = None


class SavedToDrive(BaseModel):
    """An ontology written into the workspace drive, as the Files page names it."""

    name: str
    path: str
    size: int


class OntologyOverviewStats(BaseModel):
    name: str
    path: str
    total_items: int
    classes: int
    object_properties: int
    data_properties: int
    named_individuals: int
    imports: int


class OntologyOverviewAggregateStats(BaseModel):
    name: str
    path: str
    ontologies_count: int
    total_items: int
    classes: int
    object_properties: int
    data_properties: int
    named_individuals: int
    imports: int


class OntologyTypeCounts(BaseModel):
    name: str
    path: str
    data_properties: int
    named_individuals: int


class OntologyOverviewGraphNode(BaseModel):
    id: str
    label: str
    type: str | None = None
    properties: dict[str, str | bool | int]


class OntologyOverviewGraphEdge(BaseModel):
    id: str
    source: str
    target: str
    type: str
    label: str
    properties: dict[str, str | bool | int]


class OntologyOverviewGraph(BaseModel):
    nodes: list[OntologyOverviewGraphNode]
    edges: list[OntologyOverviewGraphEdge]
    prefixes: dict[str, str] = {}


class EntityCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200, description="Entity name")
    description: str | None = Field(None, max_length=2000, description="Entity description")
    base_class: str | None = Field(None, max_length=500, description="Base class IRI")
    ontology: str | None = Field(
        None, max_length=4096, description="The created ontology it goes to (its IRI)"
    )
    # The version the change was made from (#2200): refused (409) when another came since.
    base_version: int | None = Field(None, ge=1)


class RelationshipCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200, description="Relationship name")
    description: str | None = Field(None, max_length=2000, description="Relationship description")
    base_property: str | None = Field(None, max_length=500, description="Base property IRI")
    domain: str | None = Field(None, max_length=500, description="Domain class IRI")
    range: str | None = Field(None, max_length=500, description="Range class IRI")
    ontology: str | None = Field(
        None, max_length=4096, description="The created ontology it goes to (its IRI)"
    )
    # The version the change was made from (#2200): refused (409) when another came since.
    base_version: int | None = Field(None, ge=1)


class ImportRequest(BaseModel):
    content: str = Field(
        ..., min_length=1, max_length=5_000_000, description="File content (text, max ~5MB)"
    )
    filename: str = Field(
        ...,
        min_length=1,
        max_length=255,
        pattern=r"^[\w\-. ]+\.\w+$",
        description="Original filename",
    )


# ── Version history (#2200) ───────────────────────────────────────────────────────────


class OntologyVersion(BaseModel):
    """A version of an ontology: who saved it, when (UTC), and what it was."""

    id: str
    number: int
    author_id: str | None = None
    author_name: str = ""
    created_at: datetime
    # created, imported, baseline, added, updated, deleted, renamed, restored
    action: str
    subject: str | None = None
    subject_label: str = ""
    restored_from: int | None = None
    triples: int
    removed_count: int
    added_count: int


class OntologyVersionPage(BaseModel):
    """Versions newest first; ``next_before`` reads the next page (None: the last)."""

    items: list[OntologyVersion]
    total: int
    latest: int | None = None
    next_before: int | None = None


class VersionTermChange(BaseModel):
    iri: str
    label: str
    type: str
    # A changed term's predicates whose values changed.
    properties: list[str] = Field(default_factory=list)


class OntologyVersionComparison(BaseModel):
    """What changed from ``base`` (None: nothing before) to ``target``."""

    base: OntologyVersion | None = None
    target: OntologyVersion
    added: list[VersionTermChange]
    removed: list[VersionTermChange]
    changed: list[VersionTermChange]
    triples_added: int
    triples_removed: int


class VersionRestore(BaseModel):
    # The version the change was made from (#2200): refused (409) when another came since.
    base_version: int | None = Field(None, ge=1)
