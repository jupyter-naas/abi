"""What the platform's graphs say of the platform itself, the same in each of them: its
services and their permissions, the features that gate them, the built-in policies and the
permissions each one grants, the event types those actions record (#2235).

Read from the code's IAM catalogs with the terms of the platform ontology (#2234,
``iam/iam_ontology``): types only, never an event.

A permission is the individual an action's type is not (#2236): a graph's pages list, draw
and follow individuals, never classes, so a service, a role and a feature meet at what they
define, grant and gate. No individual of these graphs stands alone.

The permissions of a role are the ones its built-in policy holds (``roles.role_policy``),
not those of its levels: a few actions within a level are not the role's (deleting a
workspace is its owner's, IAM's own actions are the admins'). ``abi:grantsPermission`` says
it, from the policy that grants the role (``abi:isGrantedBy``), once whoever bears it. The
ones no workspace role holds (the platform administrator's, and those the workspace's offer
gives one by one: using a feature, an agent, a model) are left out.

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
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.iris import ABI, NEXUS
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
    graph = Graph()
    held = actions_of_roles(catalogs)
    reached = frozenset().union(*held.values())

    for policy, levels in iam_ontology.ROLE_LEVELS.items():
        name = policy.removeprefix("builtin.").replace("_", " ")
        role = _named(graph, iam_ontology.role_iri(policy), OWL.Class, f"built-in {name} role")
        graph.add((role, RDFS.subClassOf, ABI.BuiltInRole))
        graph.add((role, ABI.iamPolicy, Literal(policy)))
        for level in levels:
            graph.add((role, ABI.allowsActionLevel, Literal(level)))
        for nexus_role in iam_ontology.NEXUS_ROLES[policy]:
            graph.add((NEXUS[nexus_role], RDFS.subClassOf, role))
        if policy in held:
            grant(graph, describe_policy(graph, policy), held[policy])

    for catalog in catalogs:
        actions = [a for a in catalog.actions if catalog.qualified(a.name) in reached]
        if not actions:
            continue
        for spec in actions:
            qualified = catalog.qualified(spec.name)
            action = _permission(graph, qualified, spec.level)
            # A feature that gates nothing is said by the workspaces that offer it alone.
            feature = gate_of(qualified)
            if feature is not None:
                _gate(graph, feature, qualified)
            for event_type in spec.events:
                event = _named(graph, event_type, OWL.Class, label_of(event_type))
                graph.add((event, RDFS.subClassOf, ABI.LogProcess))
                graph.add((event, ABI.realizesAction, action))
    return graph


def access_vocabulary(actions: Iterable[str], features: Iterable[str]) -> Graph:
    """What a graph of what someone may do says of the permissions to run ``actions``
    (qualified), and which of ``features`` gate them: the same terms as
    ``platform_vocabulary``, less the event types."""
    graph = Graph()
    usable = set(features)
    levels = _levels()
    for qualified in set(actions):
        _permission(graph, qualified, levels.get(qualified))
        feature = gate_of(qualified)
        if feature in usable:
            _gate(graph, feature, qualified)
    return graph


def permission(qualified: str) -> URIRef:
    """The permission to run an action (``nexus:ListFiles``)."""
    return URIRef(permission_iri(*split_action(qualified)))


def grant(graph: Graph, holder: URIRef, actions: Iterable[str]) -> None:
    """The permissions to run ``actions`` a role or a policy gives, and their services."""
    for qualified in actions:
        service, _ = split_action(qualified)
        graph.add((holder, ABI.grantsPermission, permission(qualified)))
        graph.add((holder, ABI.opensService, URIRef(iam_ontology.service_iri(service))))


def describe_policy(graph: Graph, policy: str) -> URIRef:
    return _individual(graph, iam_ontology.policy_iri(policy), ABI.IAMPolicy, policy)


# The built-in policy that grants each of Nexus's access roles.
POLICY_OF: dict[URIRef, str] = {
    NEXUS[role]: policy
    for policy, nexus_roles in iam_ontology.NEXUS_ROLES.items()
    for role in nexus_roles
}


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


def _gate(graph: Graph, feature: str, qualified: str) -> None:
    gate = URIRef(iam_ontology.feature_iri(feature))
    if (gate, RDF.type, None) not in graph:
        graph += Feature(_uri=str(gate), label=feature, feature_key=feature).rdf()
        # Offered nowhere, it is still a part of Nexus.
        nexus = URIRef(iam_ontology.service_iri(NEXUS_CATALOG.service))
        graph.add((nexus, NEXUS.hasPart, gate))
    graph.add((gate, NEXUS.gatesPermission, permission(qualified)))


def _permission(graph: Graph, qualified: str, level: str | None) -> URIRef:
    """The permission to run an action, the service it is of and the action's type, which it
    returns. No level: a remote module's, whose catalog is not in the code."""
    service, name = split_action(qualified)
    allowed = _individual(graph, permission(qualified), ABI.Permission, qualified)
    if level is not None:
        graph.add((allowed, ABI.actionLevel, Literal(level)))
    of = _individual(graph, iam_ontology.service_iri(service), ABI.Service, service)
    graph.add((of, NEXUS.hasPart, allowed))
    # Its label is the permission's: said once, a graph has hundreds.
    action = URIRef(action_iri(service, name))
    graph.add((action, RDF.type, OWL.Class))
    graph.add((action, RDFS.subClassOf, ABI.ActionType))
    graph.add((allowed, ABI.permitsAction, action))
    return action
