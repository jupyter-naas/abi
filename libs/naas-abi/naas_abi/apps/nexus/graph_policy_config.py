"""Workspace graph grants shared by mounted and standalone Nexus configuration."""

from __future__ import annotations

from urllib.parse import quote

from naas_abi_core.services.triple_store.iam_catalog import PLATFORM_GRAPH, USER_GRAPHS
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

NEXUS_GRAPH = "http://ontology.naas.ai/graph/nexus"
SCHEMA_GRAPH = "http://ontology.naas.ai/graph/schema"
# Nexus's own graph of every organization's people, workspaces and memberships.
NEXUS_IDENTITY_GRAPH = "http://ontology.naas.ai/graph/nexus-identity"
# What the platform is made of (#2235), for its administrators (``PLATFORM_GRAPH``), and
# below it one graph per organization and one per workspace, for the admins of each, and one
# per person, for that person alone (#2236, ``USER_GRAPHS``). The identity graph sync writes
# them; no one else does (core ``triple_store/iam_catalog.SEALS``).
ORGANIZATION_GRAPHS = f"{PLATFORM_GRAPH}/organization/"
WORKSPACE_GRAPHS = f"{PLATFORM_GRAPH}/workspace/"


def organization_graph(organization_id: str) -> str:
    """The platform's graph of one organization."""
    return f"{ORGANIZATION_GRAPHS}{quote(organization_id, safe='')}"


def workspace_graph(workspace_id: str) -> str:
    """The platform's graph of one workspace."""
    return f"{WORKSPACE_GRAPHS}{quote(workspace_id, safe='')}"


def user_graph(user_id: str) -> str:
    """The platform's graph of one person, by the id their calls name them by (their Nexus
    account's, as for My Drive): what IAM seals it to."""
    return f"{USER_GRAPHS}{quote(user_id, safe='')}"


def is_platform_graph(iri: str) -> bool:
    """The platform's graphs, read only for everyone: ``PLATFORM_GRAPH`` and any below."""
    return iri == PLATFORM_GRAPH or iri.startswith(f"{PLATFORM_GRAPH}/")


def is_nexus_system_graph(iri: str) -> bool:
    """Nexus's own graphs (``graph/nexus``, ``graph/nexus-<name>``, and the platform's:
    ``is_platform_graph``): the platform's records, never a workspace's to share or
    be given. Its admins read the one about it (``workspace_graph``)."""
    return (
        iri == NEXUS_GRAPH
        or iri.startswith(f"{NEXUS_GRAPH}-")
        or is_platform_graph(iri)
    )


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
