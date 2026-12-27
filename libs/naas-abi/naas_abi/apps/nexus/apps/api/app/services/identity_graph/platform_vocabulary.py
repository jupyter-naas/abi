"""What the platform's graphs say of the platform itself, the same in each of them: its
services and their actions, the features that gate them, the built-in roles and the
actions each one holds, the event types those actions record (#2235).

Read from the code's IAM catalogs with the terms of the platform ontology (#2234,
``iam/iam_ontology``): types only, never an event.

The actions of a role are the ones its built-in policy holds (``roles.role_policy``), not
those of its levels: a few actions within a level are not the role's (deleting a workspace
is its owner's, IAM's own actions are the admins'). ``abi:hasRealization`` says it, from
the role to each type of process that realizes it, the reverse of the ``abi:realizes``
(WHY) of an event. The actions no workspace role holds (the platform administrator's, and
those the workspace's offer gives one by one: using a feature, an agent, a model) are left
out.

What a workspace role may do in *its* workspace is that, less the actions of the features
the workspace does not offer. It is read, not written, for writing it would make workspaces
x roles x actions (100 x 4 x 300) triples: ``ALLOWED_ACTIONS``.
"""

from __future__ import annotations

from collections.abc import Iterable
from functools import lru_cache

from naas_abi.apps.nexus.apps.api.app.core.feature_flags import KNOWN_FEATURE_KEYS
from naas_abi.apps.nexus.apps.api.app.services.event_log.bridge import platform_catalogs
from naas_abi.apps.nexus.apps.api.app.services.event_log.summary import label_of
from naas_abi.apps.nexus.apps.api.app.services.iam import iam_ontology
from naas_abi.apps.nexus.apps.api.app.services.iam.catalog import FEATURE_OF, NEXUS_CATALOG
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.iris import ABI, NEXUS
from naas_abi.ontologies.modules.NexusPlatformOntology import Feature
from naas_abi_core.services.iam import roles
from naas_abi_core.services.iam.action_types import action_iri
from naas_abi_core.services.iam.catalog import ActionCatalog, CatalogRegistry
from naas_abi_core.services.iam.names import split_action
from rdflib import OWL, RDF, RDFS, Graph, Literal, URIRef

# The actions each person's role allows in its workspace: the role's, less those gated by
# a feature the workspace does not offer.
ALLOWED_ACTIONS = f"""PREFIX rdfs: <{RDFS}>
PREFIX abi: <{ABI}>
PREFIX nexus: <{NEXUS}>
SELECT DISTINCT ?workspace ?role ?action WHERE {{
  ?role abi:concretizes/nexus:isMembershipOfWorkspace ?workspace ;
        a/rdfs:subClassOf ?builtin .
  ?builtin abi:hasRealization ?action .
  FILTER NOT EXISTS {{
    ?feature nexus:gatesAction ?action .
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
        for action in held.get(policy, ()):
            graph.add((role, ABI.hasRealization, URIRef(action_iri(*split_action(action)))))

    for key in KNOWN_FEATURE_KEYS:
        graph += _feature(key)

    for catalog in catalogs:
        actions = [a for a in catalog.actions if catalog.qualified(a.name) in reached]
        if not actions:
            continue
        for spec in actions:
            action = _action(graph, catalog.service, spec.name, spec.level)
            feature = gate_of(catalog.qualified(spec.name))
            if feature is not None:
                gate = URIRef(iam_ontology.feature_iri(feature))
                graph.add((gate, NEXUS.gatesAction, action))
            for event_type in spec.events:
                event = _named(graph, event_type, OWL.Class, label_of(event_type))
                graph.add((event, RDFS.subClassOf, ABI.LogProcess))
                graph.add((event, ABI.realizesAction, action))
    return graph


def access_vocabulary(actions: Iterable[str], features: Iterable[str]) -> Graph:
    """What a graph of what someone may do says of ``actions`` (qualified) and
    ``features``, and of nothing else: the same terms as ``platform_vocabulary``, less
    the event types."""
    graph = Graph()
    usable = set(features)
    levels = _levels()
    for key in usable:
        graph += _feature(key)
    for qualified in set(actions):
        service, name = split_action(qualified)
        action = _action(graph, service, name, levels.get(qualified))
        feature = gate_of(qualified)
        if feature in usable:
            graph.add((URIRef(iam_ontology.feature_iri(feature)), NEXUS.gatesAction, action))
    return graph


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


def _feature(key: str) -> Graph:
    return Feature(_uri=iam_ontology.feature_iri(key), label=key, feature_key=key).rdf()


def _action(graph: Graph, service: str, name: str, level: str | None) -> URIRef:
    """An action's type, and the service it is of. No level: a remote module's, whose
    catalog is not in the code."""
    action = _named(graph, action_iri(service, name), OWL.Class, f"{service}:{name}")
    graph.add((action, RDFS.subClassOf, ABI.ActionType))
    if level is not None:
        graph.add((action, ABI.actionLevel, Literal(level)))
    of = _named(graph, iam_ontology.service_iri(service), ABI.Service, service)
    graph.add((of, RDF.type, OWL.NamedIndividual))
    graph.add((of, ABI.hasAction, action))
    return action
