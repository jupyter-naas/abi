from __future__ import annotations

import datetime
from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from rdflib import Graph, URIRef


@dataclass(frozen=True)
class IdentityUser:
    id: str
    name: str
    email: str
    created_at: datetime.datetime
    avatar: str | None = None
    organization: str | None = None
    # users.job_title: what the user typed in their profile (not an access role).
    job_title: str | None = None
    bio: str | None = None
    is_superadmin: bool = False


@dataclass(frozen=True)
class IdentityOrganization:
    id: str
    name: str
    slug: str
    owner_id: str | None
    created_at: datetime.datetime
    # Branding columns, keyed by column name (logo_url, primary_color, ...).
    profile: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class IdentityOrganizationMembership:
    id: str
    organization_id: str
    user_id: str
    # None: linked through one of the organization's workspaces, no org role.
    role: str | None
    # None: held through a group, which does not say since when (#1587).
    created_at: datetime.datetime | None


@dataclass(frozen=True)
class IdentityWorkspace:
    id: str
    name: str
    owner_id: str | None
    created_at: datetime.datetime
    slug: str | None = None
    organization_id: str | None = None
    # Workspace columns, keyed by column name (logo_url, primary_color, ...).
    settings: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class IdentityMembership:
    id: str
    workspace_id: str
    user_id: str
    role: str
    # None: held through a group, which does not say since when (#1587).
    created_at: datetime.datetime | None


@dataclass(frozen=True)
class IdentityAppConfig:
    workspace_id: str
    app_id: str


@dataclass(frozen=True)
class IdentityAgentConfig:
    id: str
    workspace_id: str
    name: str
    class_name: str | None = None
    module_path: str | None = None
    model_id: str | None = None
    provider: str | None = None
    is_default: bool = False


@dataclass(frozen=True)
class IdentityWorkspaceSeed:
    """What the platform configuration says about one workspace (by slug)."""

    default_agent: str | None = None
    agents: list[str] = field(default_factory=list)
    apps: list[str] = field(default_factory=list)
    ontologies: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class IdentityOffer:
    """What a workspace offers its people ("<W> access", ``workspace_offer.Offer``), as
    the platform's graphs say it. Agents and apps are ``(module, name)``, the name ``*``
    for a whole module; a model or an ontology ``*`` is every one."""

    workspace_id: str
    features: tuple[str, ...] = ()
    agents: tuple[tuple[str, str], ...] = ()
    apps: tuple[tuple[str, str], ...] = ()
    # By ref: ``module:file.ttl``, or a created ontology's IRI.
    ontologies: tuple[str, ...] = ()
    models: tuple[str, ...] = ()
    # The graphs it is given outside its own, by IRI.
    graphs: tuple[str, ...] = ()
    # "Read all graphs, including future graphs" of its organization.
    every_graph: bool = False
    # Every graph of the workspace itself: said to a person who reads them all.
    own_graphs: bool = False


@dataclass
class PlatformSnapshot:
    """The naas_abi module configuration a deployment runs with. No secrets."""

    host: str
    applied_at: datetime.datetime
    enabled_features: list[str] = field(default_factory=list)
    tenant: dict[str, Any] = field(default_factory=dict)
    settings: dict[str, str] = field(default_factory=dict)
    # workspace slug -> seed
    workspace_seeds: dict[str, IdentityWorkspaceSeed] = field(default_factory=dict)


@dataclass
class IdentitySnapshot:
    """Everything the identity graph is built from, read in one go."""

    users: list[IdentityUser] = field(default_factory=list)
    workspaces: list[IdentityWorkspace] = field(default_factory=list)
    memberships: list[IdentityMembership] = field(default_factory=list)
    organizations: list[IdentityOrganization] = field(default_factory=list)
    organization_memberships: list[IdentityOrganizationMembership] = field(default_factory=list)
    app_configs: list[IdentityAppConfig] = field(default_factory=list)
    agent_configs: list[IdentityAgentConfig] = field(default_factory=list)
    # One per workspace IAM knows an offer of; none for the others (nothing is said).
    offers: list[IdentityOffer] = field(default_factory=list)
    platform: PlatformSnapshot | None = None


class IdentitySourcePort(ABC):
    """Where Nexus users, organizations, workspaces and memberships are read from."""

    @abstractmethod
    async def load_snapshot(self) -> IdentitySnapshot:
        raise NotImplementedError


class PlatformConfigurationSourcePort(ABC):
    """Where the running platform configuration is read from."""

    @abstractmethod
    def load_platform(self) -> PlatformSnapshot | None:
        raise NotImplementedError


class IdentityGraphStorePort(ABC):
    """Where the identity graph and the platform's graphs are written. Blocking; called
    off the event loop."""

    @abstractmethod
    def replace_graph(self, graph_uri: URIRef, graph: Graph, signature: str | None = None) -> None:
        """Make ``graph_uri`` hold ``graph`` and nothing else. ``signature`` is written
        last: a graph that has one was written to the end."""
        raise NotImplementedError

    @abstractmethod
    def signatures(self, prefix: str) -> dict[URIRef, str | None]:
        """The stored graphs whose IRI is ``prefix`` or below it (``prefix/...``), each
        with the signature it was written with (None: without, or cut short)."""
        raise NotImplementedError

    @abstractmethod
    def drop_graph(self, graph_uri: URIRef) -> None:
        raise NotImplementedError


@dataclass(frozen=True)
class AccessSource:
    """Where some of what a person may do at a place comes from: a policy, by id and name,
    the group it reaches them through (None: attached to them, or everyone's), and the
    actions it allows them there by itself."""

    policy_id: str
    policy: str
    group_id: str | None = None
    group: str | None = None
    actions: tuple[str, ...] = ()


@dataclass(frozen=True)
class HeldAccess:
    """What a person may do at one place (a workspace, an organization, the platform): the
    actions IAM allows them (qualified, ``nexus:ListFiles``), on everything there or on
    some things only (their own, or named ones), and where they come from."""

    actions: tuple[str, ...] = ()
    on_some: tuple[str, ...] = ()
    sources: tuple[AccessSource, ...] = ()

    @property
    def every_action(self) -> tuple[str, ...]:
        return (*self.actions, *self.on_some)


@dataclass(frozen=True)
class PersonAccess:
    """What one person may do and use now, where they hold a role (#2236, #2347)."""

    user_id: str
    # By workspace, and by organization, id.
    workspaces: dict[str, HeldAccess] = field(default_factory=dict)
    organizations: dict[str, HeldAccess] = field(default_factory=dict)
    # On the platform itself: a platform administrator's.
    platform: HeldAccess = field(default_factory=HeldAccess)
    # Of what each workspace offers, what they can use there: one per workspace.
    usable: tuple[IdentityOffer, ...] = ()


class PersonAccessPort(ABC):
    """What each person may do, as IAM decides it."""

    @abstractmethod
    async def access(self, snapshot: IdentitySnapshot) -> list[PersonAccess]:
        """That of each user of ``snapshot`` IAM knows, where they hold a role."""
        raise NotImplementedError


@dataclass(frozen=True)
class PlatformGraph:
    """One of the platform's graphs (#2235): the platform's own, an organization's, a
    workspace's, or one person's (#2236)."""

    uri: URIRef
    label: str
    description: str
    # The organization it is about, or the one its workspace is in.
    organization_id: str | None = None
    workspace_id: str | None = None
    # The person it is about, their access in it.
    person: PersonAccess | None = None


class PlatformGraphAccessPort(ABC):
    """Who reads the platform's graphs."""

    @abstractmethod
    async def foreign(self, graph_uris: Sequence[URIRef]) -> set[URIRef]:
        """Those of ``graph_uris`` that are not the platform's: a graph someone made under
        that name is placed in a workspace, and the sync must never replace it."""
        raise NotImplementedError

    @abstractmethod
    async def allow(self, graphs: Sequence[PlatformGraph]) -> None:
        """Let the admins of an organization read its graph and those of its workspaces,
        the admins of a workspace read its own, and take away the right to read any other
        (a deleted organization's or workspace's). A person's needs nothing: IAM lets them
        alone read it."""
        raise NotImplementedError


class PlatformGraphCatalogPort(ABC):
    """The knowledge graph catalog the Graph pages list."""

    @abstractmethod
    async def record(self, graphs: Sequence[PlatformGraph], rewritten: Sequence[str] = ()) -> None:
        """List ``graphs`` under their labels, and no other platform graph; what the pages
        keep of the ones ``rewritten`` (by IRI) is out of date."""
        raise NotImplementedError
