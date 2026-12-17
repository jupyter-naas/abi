"""Workspace graph grants shared by mounted and standalone Nexus configuration."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

NEXUS_GRAPH = "http://ontology.naas.ai/graph/nexus"
SCHEMA_GRAPH = "http://ontology.naas.ai/graph/schema"
# Nexus's own graph of every organization's people, workspaces and memberships.
NEXUS_IDENTITY_GRAPH = "http://ontology.naas.ai/graph/nexus-identity"


def is_nexus_system_graph(iri: str) -> bool:
    """Nexus's own graphs (``graph/nexus``, ``graph/nexus-<name>``): the platform's
    records, never a workspace's to read, share or be given."""
    return iri == NEXUS_GRAPH or iri.startswith(f"{NEXUS_GRAPH}-")


def without_system_graphs(iris: set[str]) -> set[str]:
    return {iri for iri in iris if not is_nexus_system_graph(iri)}


class WorkspaceGraphPolicyConfig(BaseModel):
    """Exact grants plus an explicit catalog-wide read option; omitted grants remain private."""

    model_config = ConfigDict(extra="forbid")

    read_all: bool = False
    # Write every graph ``read_all`` reads (the schema graph excepted), the ones made
    # later too: needs ``read_all``.
    write_all: bool = False
    read: list[str] = Field(default_factory=list)
    write: list[str] = Field(default_factory=list)
    # The graphs the workspace's organization shares with every one of its workspaces
    # (read only): written by an organization admin, never by the workspace's own editor.
    organization: list[str] = Field(default_factory=list)
    include_owned: bool = True
    allow_create: bool = True

    @field_validator("read", "write", "organization")
    @classmethod
    def validate_graph_iris(cls, values: list[str]) -> list[str]:
        for value in values:
            if not value.startswith(("https://", "http://", "urn:")) or any(
                ord(ch) <= 32 or ch in '<>"{}|^`\\*' for ch in value
            ):
                raise ValueError(
                    "Graph grants must be exact absolute IRIs; wildcards are not allowed"
                )
            if value == NEXUS_GRAPH:
                raise ValueError(
                    "The Nexus application catalog cannot be granted as a data graph"
                )
        return list(dict.fromkeys(values))

    @model_validator(mode="after")
    def protect_schema(self) -> WorkspaceGraphPolicyConfig:
        if SCHEMA_GRAPH in self.write:
            raise ValueError("The schema graph can only be granted read access")
        if self.write_all and not self.read_all:
            raise ValueError("Writing every graph needs reading every graph (read_all)")
        return self
