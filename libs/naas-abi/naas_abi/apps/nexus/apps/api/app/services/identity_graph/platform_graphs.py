"""The platform's graphs (#2235): what the platform is made of and what each workspace is
allowed, for its administrators to read.

- ``PLATFORM_GRAPH``: every organization, for the platform's administrators;
- ``organization_graph_uri(id)``: one organization, for its admins. Nothing of another.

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

import asyncio
import datetime
import hashlib
import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.identity_graph import iris
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.platform_terms import terms_of
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.port import (
    IdentityGraphStorePort,
    IdentityOffer,
    IdentitySnapshot,
    PlatformGraph,
    PlatformGraphAccessPort,
    PlatformGraphCatalogPort,
    PlatformSnapshot,
)
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.service import IdentityGraphBuilder
from naas_abi.apps.nexus.graph_policy_config import PLATFORM_GRAPH, organization_graph
from naas_abi.ontologies.modules.NexusPlatformOntology import (
    Agent,
    AIModel,
    DeploymentSite,
    KnowledgeGraph,
    MarketplaceApps,
    Ontology,
    OntologyModule,
)
from rdflib import Graph, URIRef

logger = logging.getLogger(__name__)

EVERY = "*"
REALIZES = URIRef("http://ontology.naas.ai/abi/realizes")
HAS_PARTICIPANT = URIRef("http://ontology.naas.ai/abi/hasParticipant")


def scoped(snapshot: IdentitySnapshot, organization_id: str) -> IdentitySnapshot:
    """``snapshot`` as one organization's admins may read it: it, its workspaces, the
    people of either and what the workspaces offer. No one else is named, not even the
    account that made a workspace when it does not belong to the organization, and no one's
    platform role."""
    organizations = [o for o in snapshot.organizations if o.id == organization_id]
    workspaces = [w for w in snapshot.workspaces if w.organization_id == organization_id]
    inside = {w.id for w in workspaces}
    memberships = [m for m in snapshot.memberships if m.workspace_id in inside]
    organization_memberships = [
        m for m in snapshot.organization_memberships if m.organization_id == organization_id
    ]
    people = {m.user_id for m in (*memberships, *organization_memberships)}
    return IdentitySnapshot(
        users=[replace(u, is_superadmin=False) for u in snapshot.users if u.id in people],
        organizations=[_known_owner(o, people) for o in organizations],
        workspaces=[_known_owner(w, people) for w in workspaces],
        memberships=memberships,
        organization_memberships=organization_memberships,
        offers=[o for o in snapshot.offers if o.workspace_id in inside],
        platform=snapshot.platform,
    )


def _known_owner(entity: Any, people: set[str]) -> Any:
    return entity if entity.owner_id in people else replace(entity, owner_id=None)


def _last_segment(iri: str) -> str:
    return iri.rstrip("/").rsplit("/", 1)[-1] or iri


class PlatformGraphBuilder(IdentityGraphBuilder):
    def __init__(self, snapshot: IdentitySnapshot, vocabulary: Graph):
        super().__init__(replace(snapshot, app_configs=[], agent_configs=[]))
        self.vocabulary = vocabulary
        self.organization_of = {w.id: w.organization_id for w in snapshot.workspaces}
        # A role names what grants it: the configuration is not in these graphs.
        self.config = None
        # What is offered, described once however many workspaces offer it.
        self._described: set[URIRef] = set()

    def build(self) -> Graph:
        super().build()
        for offer in self.snapshot.offers:
            self.offer(offer)
        self.graph += self.vocabulary
        return self.graph

    def platform_configuration(self, platform: PlatformSnapshot) -> None:
        """Where the setup processes occur; not its settings nor its branding."""
        self.add(DeploymentSite(_uri=str(self.site), label=platform.host))
        self.platform = replace(platform, workspace_seeds={})

    # --- the setup processes, each bucket Nexus knows ------------------------

    def process(
        self, cls: type, iri: URIRef, label: str, at: datetime.datetime | None, **links: Any
    ) -> URIRef:
        """The process with its participants, its time and what it is known by said with
        the properties an event's are (``abi:hasParticipant``...), beside Nexus's own."""
        people = [*links.get("created_for", ()), *links.get("created_by", ())]
        links["has_participant"] = [*links.get("has_participant", ()), *dict.fromkeys(people)]
        return super().process(
            cls,
            iri,
            label,
            at,
            occupies_temporal_region=self.instant(at),
            concretizes=links["creates"],
            **links,
        )

    def _where_and_why(
        self,
        process: URIRef,
        *,
        workspace_id: str | None = None,
        organization_id: str | None = None,
        role: URIRef | None = None,
    ) -> None:
        if workspace_id is not None:
            organization_id = self.organization_of.get(workspace_id)
            self.graph.add(
                (process, iris.NEXUS.occursInWorkspace, iris.workspace_iri(workspace_id))
            )
        if organization_id is not None:
            self.graph.add(
                (process, iris.NEXUS.occursInOrganization, iris.organization_iri(organization_id))
            )
        if role is not None:
            self.graph.add((process, REALIZES, role))

    def organization(self, organization: Any) -> None:
        super().organization(organization)
        self._where_and_why(
            iris.process_iri("create-organization", organization.id),
            organization_id=organization.id,
        )

    def organization_membership(self, membership: Any) -> None:
        super().organization_membership(membership)
        if membership.role is None:
            return
        scope = (membership.organization_id, membership.user_id)
        self._where_and_why(
            iris.process_iri("add-user-to-organization", *scope),
            organization_id=membership.organization_id,
            role=iris.organization_role_iri(*scope),
        )

    def workspace(self, workspace: Any) -> None:
        super().workspace(workspace)
        self._where_and_why(
            iris.process_iri("create-workspace", workspace.id), workspace_id=workspace.id
        )
        if workspace.organization_id:
            # Who takes part, when the account that made it is not to be named here.
            process = iris.process_iri("create-workspace", workspace.id)
            organization = iris.organization_iri(workspace.organization_id)
            self.graph.add((process, HAS_PARTICIPANT, organization))

    def workspace_membership(self, membership: Any) -> None:
        super().workspace_membership(membership)
        scope = (membership.workspace_id, membership.user_id)
        self._where_and_why(
            iris.process_iri("add-user-to-workspace", *scope),
            workspace_id=membership.workspace_id,
            role=iris.workspace_role_iri(*scope),
        )

    # --- what a workspace offers ----------------------------------------------

    def offer(self, offer: IdentityOffer) -> None:
        workspace = iris.workspace_iri(offer.workspace_id)

        def give(things: Iterable[URIRef], prop: URIRef = iris.NEXUS.hasPart) -> None:
            for thing in things:
                self.graph.add((workspace, prop, thing))

        # A feature the deployment does not have is nobody's to use, offered or not.
        enabled = set(self.platform.enabled_features) if self.platform is not None else None
        give(iris.feature_iri(key) for key in offer.features if enabled is None or key in enabled)
        give(self._item(Agent, iris.agent_iri, "agent", *item) for item in offer.agents)
        give(
            (self._item(MarketplaceApps, iris.app_iri, "app", *item) for item in offer.apps),
            iris.NEXUS.hasMarketplaceApps,
        )
        give(self._ontology(ref) for ref in offer.ontologies)
        give(self._model(model) for model in offer.models)
        give(self._thing(KnowledgeGraph, g, _last_segment(g)) for g in offer.graphs)
        organization = self.organization_of.get(offer.workspace_id)
        if offer.every_graph and organization is not None:
            name = self.organization_names.get(organization, organization)
            every = iris.organization_graphs_iri(organization)
            give([self._thing(KnowledgeGraph, every, f"Every graph of {name}")])

    def _thing(self, cls: type, iri: str, label: str, **fields: Any) -> URIRef:
        thing = URIRef(iri)
        if thing not in self._described:
            self._described.add(thing)
            self.add(cls(_uri=str(iri), label=label, **fields))
        return thing

    def _item(self, cls: type, iri: Any, what: str, module: str, name: str) -> URIRef:
        label = f"Every {what} of {module}" if name == EVERY else name
        return self._thing(cls, iri(module, name), label)

    def _ontology(self, ref: str) -> URIRef:
        if ref.startswith(("http://", "https://", "urn:")):
            return self._thing(Ontology, ref, _last_segment(ref))
        label = "Every ontology" if ref == EVERY else ref
        return self._thing(OntologyModule, iris.ontology_module_iri(ref), label)

    def _model(self, model: str) -> URIRef:
        label = "Every model" if model == EVERY else model
        return self._thing(AIModel, iris.ai_model_iri(model), label, model_id=model)


def build_platform_graph(snapshot: IdentitySnapshot, vocabulary: Graph) -> Graph:
    return PlatformGraphBuilder(snapshot, vocabulary).build()


def build_organization_graph(
    snapshot: IdentitySnapshot, organization_id: str, vocabulary: Graph
) -> Graph:
    return PlatformGraphBuilder(scoped(snapshot, organization_id), vocabulary).build()


def platform_graphs(snapshot: IdentitySnapshot) -> list[PlatformGraph]:
    """The graphs ``snapshot`` calls for: the platform's, then one per organization."""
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
    ]


def signature(graph: Graph) -> str:
    """What ``graph`` says, as a digest: the same for the same triples, in any order."""
    digest = hashlib.sha256()
    for line in sorted(f"{s.n3()} {p.n3()} {o.n3()}" for s, p, o in graph):
        digest.update(line.encode())
        digest.update(b"\n")
    return digest.hexdigest()


@dataclass(frozen=True)
class PlatformGraphsResult:
    written: tuple[str, ...]
    unchanged: tuple[str, ...]
    dropped: tuple[str, ...]


class PlatformGraphsService:
    """Keeps the platform's graphs from the identity graph's snapshot. A graph that says
    what it said is not written again: a change in one organization writes its graph and
    the platform's, whatever the number of the others."""

    def __init__(
        self,
        store: IdentityGraphStorePort,
        access: PlatformGraphAccessPort,
        catalog: PlatformGraphCatalogPort,
        vocabulary: Callable[[], Graph],
        ontologies: Callable[[], Graph],
    ) -> None:
        self._store = store
        self._access = access
        self._catalog = catalog
        self._vocabulary = vocabulary
        self._ontologies = ontologies

    async def sync(self, snapshot: IdentitySnapshot) -> PlatformGraphsResult:
        graphs = platform_graphs(snapshot)
        stored = await asyncio.to_thread(self._store.signatures, PLATFORM_GRAPH)
        wanted = {g.uri for g in graphs}
        gone = [uri for uri in sorted(stored) if uri not in wanted]
        foreign = await self._access.foreign([*wanted, *gone])
        for uri in sorted(foreign):
            logger.error(
                "The graph %s belongs to a workspace: the platform's graph of that name is "
                "not written. Move or delete it.",
                uri,
            )
        graphs = [g for g in graphs if g.uri not in foreign]
        gone = [uri for uri in gone if uri not in foreign]

        def write() -> tuple[list[str], list[str]]:
            written, unchanged = [], []
            for graph in graphs:
                content = self._content(snapshot, graph)
                said = signature(content)
                if stored.get(graph.uri) == said:
                    unchanged.append(str(graph.uri))
                    continue
                self._store.replace_graph(graph.uri, content, said)
                written.append(str(graph.uri))
            for uri in gone:
                self._store.drop_graph(uri)
            return written, unchanged

        written, unchanged = await asyncio.to_thread(write)
        await self._access.allow(graphs)
        await self._catalog.record(graphs, written)
        return PlatformGraphsResult(
            tuple(written), tuple(unchanged), tuple(str(uri) for uri in gone)
        )

    def _content(self, snapshot: IdentitySnapshot, graph: PlatformGraph) -> Graph:
        vocabulary = self._vocabulary()
        content = (
            build_platform_graph(snapshot, vocabulary)
            if graph.organization_id is None
            else build_organization_graph(snapshot, graph.organization_id, vocabulary)
        )
        return content + terms_of(content, self._ontologies())
