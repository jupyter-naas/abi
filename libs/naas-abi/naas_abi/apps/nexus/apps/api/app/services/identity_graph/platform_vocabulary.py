"""What the platform's graphs say of the platform itself, the same in each of them: its
services and their permissions, the features that gate them, the built-in policies and the
permissions each one grants, the event types those actions record (#2235).

Read from the code's IAM catalogs with the terms of the platform ontology (#2234,
``iam/iam_ontology``). No person, and no event: only their types.

A page of a graph draws individuals, never classes, and an action's type is a class: a
permission is the individual that a service defines, a policy grants and a feature gates
(#2236, ADR ``20261227_user_graphs``).

The permissions of a role are the ones its built-in policy holds (``roles.role_policy``),
not those of its levels: a few actions within a level are not the role's (deleting a
workspace is its owner's, IAM's own actions are the admins'). They are said of the policy,
once, and each person's role leads to it (``abi:isGrantedBy``). The ones no workspace role
holds (the platform administrator's, and those the workspace's offer gives one by one:
using a feature, an agent, a model) are left out.

What a workspace role may do in *its* workspace is that, less the actions of the features
the workspace does not offer. It is read, not written, for writing it would make workspaces
x roles x actions (100 x 4 x 300) triples: ``ALLOWED_ACTIONS``.
"""

from __future__ import annotations

from collections.abc import Iterable
from functools import lru_cache

from naas_abi.apps.nexus.apps.api.app.services.event_log.bridge import platform_catalogs
from naas_abi.apps.nexus.apps.api.app.services.event_log.summary import label_of
from naas_abi.apps.nexus.apps.api.app.services.iam import iam_ontology
from naas_abi.apps.nexus.apps.api.app.services.iam.catalog import FEATURE_OF, NEXUS_CATALOG
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.iris import (
    ABI,
    NEXUS,
    iam_group_iri,
)
from naas_abi.ontologies.modules.NexusPlatformOntology import Feature
from naas_abi_core.services.iam import roles
from naas_abi_core.services.iam.action_types import action_iri, permission_iri
from naas_abi_core.services.iam.catalog import ActionCatalog, CatalogRegistry
from naas_abi_core.services.iam.names import split_action
from rdflib import OWL, RDF, RDFS, Graph, Literal, URIRef

# The actions each person's role allows in its workspace: its policy's, less those gated by
# a feature the workspace does not offer.
ALLOWED_ACTIONS = f"""PREFIX abi: <{ABI}>
PREFIX nexus: <{NEXUS}>
SELECT DISTINCT ?workspace ?role ?action WHERE {{
  ?role abi:concretizes/nexus:isMembershipOfWorkspace ?workspace ;
        abi:isGrantedBy/abi:grantsPermission ?permission .
  ?permission abi:permitsAction ?action .
  FILTER NOT EXISTS {{
    ?feature nexus:gatesPermission ?permission .
    FILTER NOT EXISTS {{ ?workspace nexus:hasPart ?feature }}
  }}
}}"""


def actions_of_roles(catalogs: Iterable[ActionCatalog]) -> dict[str, frozenset[str]]:
    """The actions each built-in role's policy holds, qualified (``nexus:ListFiles``)."""
    registry = CatalogRegistry()
    for catalog in catalogs:
        registry.register(catalog)
    return {
        role: frozenset(
            action
            for statement in roles.role_policy(role, registry).document.statements
            for action in statement.actions
        )
        for role in roles.ROLES
    }


@lru_cache(maxsize=1)
def platform_vocabulary() -> Graph:
    """The running code's. Shared: read it, never change it."""
    catalogs = platform_catalogs()
    held = actions_of_roles(catalogs)
    reached = frozenset().union(*held.values())
    graph = Graph()
    describe_access(graph, reached, FEATURE_OF.values())

    # Offered nowhere, a feature that gates something is still a part of Nexus.
    nexus = URIRef(iam_ontology.service_iri(NEXUS_CATALOG.service))
    for key in set(FEATURE_OF.values()):
        feature = iam_ontology.feature_iri(key)
        graph += Feature(_uri=feature, label=key, feature_key=key).rdf()
        graph.add((nexus, NEXUS.hasPart, URIRef(feature)))

    for policy, nexus_roles in iam_ontology.NEXUS_ROLES.items():
        name = policy.removeprefix("builtin.").replace("_", " ")
        role = _named(graph, iam_ontology.role_iri(policy), OWL.Class, f"built-in {name} role")
        graph.add((role, RDFS.subClassOf, ABI.BuiltInRole))
        for nexus_role in nexus_roles:
            graph.add((NEXUS[nexus_role], RDFS.subClassOf, role))
        # The platform administrator's is not a role's: said where someone bears it.
        if policy in held:
            grant(graph, describe_policy(graph, policy), held[policy])

    for catalog in catalogs:
        for spec in catalog.actions:
            if catalog.qualified(spec.name) not in reached:
                continue
            for event_type in spec.events:
                event = _named(graph, event_type, OWL.Class, label_of(event_type))
                graph.add((event, RDFS.subClassOf, ABI.LogProcess))
                action = URIRef(action_iri(catalog.service, spec.name))
                graph.add((event, ABI.realizesAction, action))
    return graph


def describe_access(graph: Graph, actions: Iterable[str], features: Iterable[str]) -> None:
    """The permissions to run ``actions`` (qualified), and which of ``features`` gate them."""
    usable = set(features)
    levels = _levels()
    for qualified in set(actions):
        allowed = _permission(graph, qualified, levels.get(qualified))
        feature = gate_of(qualified)
        if feature in usable:
            gate = URIRef(iam_ontology.feature_iri(feature))
            graph.add((gate, NEXUS.gatesPermission, allowed))


def permission(qualified: str) -> URIRef:
    """The permission to run an action (``nexus:ListFiles``)."""
    return URIRef(permission_iri(*split_action(qualified)))


def grant(
    graph: Graph, holder: URIRef, actions: Iterable[str], how: URIRef = ABI.grantsPermission
) -> None:
    """The permissions to run ``actions`` a role or a policy gives, and their services."""
    services = set()
    for qualified in actions:
        graph.add((holder, how, permission(qualified)))
        services.add(split_action(qualified)[0])
    for service in services:
        graph.add((holder, ABI.opensService, URIRef(iam_ontology.service_iri(service))))


def describe_policy(graph: Graph, policy: str, name: str | None = None) -> URIRef:
    return _individual(graph, iam_ontology.policy_iri(policy), ABI.IAMPolicy, name or policy)


def describe_group(graph: Graph, group: str, name: str) -> URIRef:
    return _individual(graph, iam_group_iri(group), ABI.IAMGroup, name)


def gate_of(qualified: str) -> str | None:
    """The feature that gates an action, if one does."""
    service, name = split_action(qualified)
    return FEATURE_OF.get(name) if service == NEXUS_CATALOG.service else None


@lru_cache(maxsize=1)
def _levels() -> dict[str, str]:
    return {c.qualified(a.name): a.level for c in platform_catalogs() for a in c.actions}


def _named(graph: Graph, iri: str, kind: URIRef, label: str) -> URIRef:
    subject = URIRef(iri)
    graph.add((subject, RDF.type, kind))
    graph.add((subject, RDFS.label, Literal(label)))
    return subject


def _individual(graph: Graph, iri: str, kind: URIRef, label: str) -> URIRef:
    subject = _named(graph, iri, kind, label)
    graph.add((subject, RDF.type, OWL.NamedIndividual))
    return subject


def _permission(graph: Graph, qualified: str, level: str | None) -> URIRef:
    """The permission to run an action, the service it is of and the action's type. No
    level: a remote module's, whose catalog is not in the code."""
    service, name = split_action(qualified)
    allowed = _individual(graph, permission(qualified), ABI.Permission, qualified)
    if level is not None:
        graph.add((allowed, ABI.actionLevel, Literal(level)))
    of = _individual(graph, iam_ontology.service_iri(service), ABI.Service, service)
    graph.add((of, NEXUS.hasPart, allowed))
    # No label: its permission carries it.
    action = URIRef(action_iri(service, name))
    graph.add((action, RDF.type, OWL.Class))
    graph.add((action, RDFS.subClassOf, ABI.ActionType))
    graph.add((allowed, ABI.permitsAction, action))
    return allowed
