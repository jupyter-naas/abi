"""The platform's graphs (#2235): what the platform is made of and what each workspace is
allowed, for its administrators to read.

- ``PLATFORM_GRAPH``: every organization, for the platform's administrators;
- ``organization_graph(id)``: one organization, for its admins. Nothing of another;
- ``workspace_graph(id)``: one workspace, for its admins and its organization's. Nothing of
  another workspace.

Built from the identity graph's snapshot, with its builder, and rebuilt by the same sync.
They add to it what each workspace offers (its features, agents, apps, ontologies, models
and given graphs), what the roles allow (``platform_vocabulary``), and complete each setup
process: who took part, where, when, what it is known by, and the role it gave. They leave
out what is not about people and access: the deployment's settings and branding.

An agent, an app, a model or an ontology is one individual, which each workspace offering
it links to, and a whole module offered is one too, never a node per agent: a graph grows
by one triple per thing offered (#1494 was a row per agent per workspace).
"""

from __future__ import annotations

import datetime
import logging
from collections.abc import Iterable
from dataclasses import replace
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.graph.explorer import local_name
from naas_abi.apps.nexus.apps.api.app.services.iam.iam_ontology import NEXUS_ROLES
from naas_abi.apps.nexus.apps.api.app.services.identity_graph import iris
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.platform_vocabulary import (
    describe_policy,
    platform_vocabulary,
)
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.port import (
    IdentityOffer,
    IdentitySnapshot,
    PlatformGraph,
    PlatformSnapshot,
)
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.service import IdentityGraphBuilder
from naas_abi.apps.nexus.graph_policy_config import (
    PLATFORM_GRAPH,
    organization_graph,
    workspace_graph,
)
from naas_abi.ontologies.modules.NexusPlatformOntology import (
    AddUserToOrganization,
    AddUserToWorkspace,
    Agent,
    AIModel,
    CreateWorkspace,
    DeploymentSite,
    Feature,
    KnowledgeGraph,
    MarketplaceApps,
    Ontology,
    OntologyModule,
)
from naas_abi_core.services.iam.roles import PLATFORM_ADMIN
from rdflib import RDF, Graph, URIRef

logger = logging.getLogger(__name__)

EVERY = "*"


def without_settings(snapshot: IdentitySnapshot) -> IdentitySnapshot:
    """People and access, not the deployment's settings."""
    if snapshot.platform is not None:
        platform = replace(snapshot.platform, tenant={}, settings={}, workspace_seeds={})
        snapshot = replace(snapshot, platform=platform)
    return replace(snapshot, app_configs=[], agent_configs=[])


def scoped(
    snapshot: IdentitySnapshot,
    organization_id: str | None = None,
    workspace_id: str | None = None,
) -> IdentitySnapshot:
    """What of ``snapshot`` a graph says: people and access, not the deployment's settings.

    With an organization, as its admins may read it: it, its workspaces, the people of
    either and what the workspaces offer. No one else is named, not even the account that
    made a workspace when it does not belong to the organization, and no one's platform
    role. With a workspace, the same of it alone: its organization is named, not the
    people or roles there."""
    snapshot = without_settings(snapshot)
    if organization_id is None and workspace_id is None:
        return snapshot
    organizations = [o for o in snapshot.organizations if o.id == organization_id]
    workspaces = [
        w
        for w in snapshot.workspaces
        if (w.id == workspace_id if workspace_id else w.organization_id == organization_id)
    ]
    inside = {w.id for w in workspaces}
    memberships = [m for m in snapshot.memberships if m.workspace_id in inside]
    organization_memberships = [
        m
        for m in snapshot.organization_memberships
        if m.organization_id == organization_id and workspace_id is None
    ]
    people = {m.user_id for m in (*memberships, *organization_memberships)}
    return replace(
        snapshot,
        users=[replace(u, is_superadmin=False) for u in snapshot.users if u.id in people],
        # Who made the organization is not the workspace's to know either.
        organizations=[known_owner(o, set() if workspace_id else people) for o in organizations],
        workspaces=[known_owner(w, people) for w in workspaces],
        memberships=memberships,
        organization_memberships=organization_memberships,
        offers=[o for o in snapshot.offers if o.workspace_id in inside],
    )


def known_owner(entity: Any, people: set[str]) -> Any:
    return entity if entity.owner_id in people else replace(entity, owner_id=None)


class PlatformGraphBuilder(IdentityGraphBuilder):
    """Builds the graph of a ``scoped`` snapshot."""

    def __init__(self, snapshot: IdentitySnapshot):
        super().__init__(snapshot)
        self.organization_of = {w.id: w.organization_id for w in snapshot.workspaces}
        # A role names what grants it: the configuration is not in these graphs.
        self.config = None

    def build(self) -> Graph:
        super().build()
        for offer in self.snapshot.offers:
            self.offer(offer)
        self.vocabulary()
        return self.graph

    def vocabulary(self) -> None:
        """What the graph says of the platform itself, which each role borne leads to by the
        built-in policy that grants it."""
        said = platform_vocabulary()
        for policy, nexus_roles in NEXUS_ROLES.items():
            classes = [iris.NEXUS[name] for name in nexus_roles]
            borne = [role for cls in classes for role in self.graph.subjects(RDF.type, cls)]
            if not borne:
                continue
            granting = describe_policy(self.graph, policy)
            for role in borne:
                self.graph.add((role, iris.ABI.isGrantedBy, granting))
            if policy == PLATFORM_ADMIN:
                # It allows everything: the services say it, not each permission.
                for service in said.subjects(RDF.type, iris.ABI.Service):
                    self.graph.add((granting, iris.ABI.opensService, service))
        self.graph += said

    def platform_configuration(self, platform: PlatformSnapshot) -> None:
        """Where the setup processes occur; not its settings nor its branding."""
        self.add(DeploymentSite(_uri=str(self.site), label=platform.host))

    def process(
        self, cls: type, iri: URIRef, label: str, at: datetime.datetime | None, **links: Any
    ) -> URIRef:
        """The process with each bucket Nexus knows, said with the properties an event's
        are (``abi:hasParticipant``...), beside Nexus's own."""
        workspace, user = links.get("target_workspace_id"), links.get("target_user_id")
        organization = (
            self.organization_of.get(workspace)
            if workspace is not None
            else links.get("target_organization_id")
        )
        who = [
            *links.get("has_participant", ()),
            *links.get("created_for", ()),
            *links.get("created_by", ()),
        ]
        if cls is CreateWorkspace and organization is not None:
            # Who takes part, when the account that made it is not to be named here.
            who.append(iris.organization_iri(organization))
        if cls is AddUserToWorkspace:
            links["realizes"] = [iris.workspace_role_iri(workspace, user)]
        elif cls is AddUserToOrganization:
            links["realizes"] = [iris.organization_role_iri(organization, user)]
        links["has_participant"] = list(dict.fromkeys(who))
        process = super().process(
            cls,
            iri,
            label,
            at,
            occupies_temporal_region=self.instant(at),
            concretizes=links["creates"],
            **links,
        )
        if workspace is not None:
            where = iris.workspace_iri(workspace)
            self.graph.add((process, iris.NEXUS.occursInWorkspace, where))
        if organization is not None:
            where = iris.organization_iri(organization)
            self.graph.add((process, iris.NEXUS.occursInOrganization, where))
        return process

    # --- what a workspace offers ----------------------------------------------

    def offer(self, offer: IdentityOffer) -> None:
        workspace = iris.workspace_iri(offer.workspace_id)

        def give(things: Iterable[URIRef], prop: URIRef = iris.NEXUS.hasPart) -> None:
            for thing in things:
                self.graph.add((workspace, prop, thing))

        # A feature the deployment does not have is nobody's to use, offered or not.
        enabled = set(self.platform.enabled_features) if self.platform is not None else None
        give(
            self._thing(Feature, iris.feature_iri(key), key, feature_key=key)
            for key in offer.features
            if enabled is None or key in enabled
        )
        give(self._item(Agent, iris.agent_iri, "agent", *item) for item in offer.agents)
        give(
            (self._item(MarketplaceApps, iris.app_iri, "app", *item) for item in offer.apps),
            iris.NEXUS.hasMarketplaceApps,
        )
        give(self._ontology(ref) for ref in offer.ontologies)
        give(self._model(model) for model in offer.models)
        give(self._thing(KnowledgeGraph, g, local_name(g)) for g in offer.graphs)

        def give_every_graph(iri: URIRef, name: str) -> None:
            give([self._thing(KnowledgeGraph, iri, f"Every graph of {name}")])

        organization = self.organization_of.get(offer.workspace_id)
        if offer.every_graph and organization is not None:
            name = self.organization_names.get(organization, organization)
            give_every_graph(iris.organization_graphs_iri(organization), name)
        if offer.own_graphs:
            name = self.workspace_names.get(offer.workspace_id, offer.workspace_id)
            give_every_graph(iris.workspace_graphs_iri(offer.workspace_id), name)

    def _thing(self, cls: type, iri: str, label: str, **fields: Any) -> URIRef:
        thing = URIRef(iri)
        # Described once, however many workspaces offer it.
        if (thing, RDF.type, None) not in self.graph:
            self.add(cls(_uri=str(iri), label=label, **fields))
        return thing

    def _item(self, cls: type, iri: Any, what: str, module: str, name: str) -> URIRef:
        label = f"Every {what} of {module}" if name == EVERY else name
        return self._thing(cls, iri(module, name), label)

    def _ontology(self, ref: str) -> URIRef:
        if ref.startswith(("http://", "https://", "urn:")):
            return self._thing(Ontology, ref, local_name(ref))
        label = "Every ontology" if ref == EVERY else ref
        return self._thing(OntologyModule, iris.ontology_module_iri(ref), label)

    def _model(self, model: str) -> URIRef:
        label = "Every model" if model == EVERY else model
        return self._thing(AIModel, iris.ai_model_iri(model), label, model_id=model)


def build_platform_graph(
    snapshot: IdentitySnapshot,
    organization_id: str | None = None,
    workspace_id: str | None = None,
) -> Graph:
    """The platform's graph; an organization's; or, with both, that of a workspace of the
    organization (a workspace in none has no ``organization_id``)."""
    return PlatformGraphBuilder(scoped(snapshot, organization_id, workspace_id)).build()


def platform_graphs(snapshot: IdentitySnapshot) -> list[PlatformGraph]:
    """The graphs ``snapshot`` calls for: the platform's, one per organization, one per
    workspace."""
    return [
        PlatformGraph(
            uri=URIRef(PLATFORM_GRAPH),
            label="Platform",
            description=(
                "Every organization and workspace of the platform: their people, their "
                "roles, what each workspace offers and what its roles allow. Read only, "
                "kept by Nexus."
            ),
        ),
        *(
            PlatformGraph(
                uri=URIRef(organization_graph(organization.id)),
                label=organization.name,
                description=(
                    f"The workspaces of {organization.name}: their people, their roles, what "
                    "each workspace offers and what its roles allow. Read only, kept by Nexus."
                ),
                organization_id=organization.id,
            )
            for organization in snapshot.organizations
        ),
        *(
            PlatformGraph(
                uri=URIRef(workspace_graph(workspace.id)),
                label=workspace.name,
                description=(
                    f"The workspace {workspace.name}: its people, their roles, what it "
                    "offers and what its roles allow. For its admins, read only, kept by "
                    "Nexus."
                ),
                organization_id=workspace.organization_id,
                workspace_id=workspace.id,
            )
            for workspace in snapshot.workspaces
        ),
    ]
