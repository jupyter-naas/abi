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

from collections.abc import Iterable, Mapping, Sequence
from functools import lru_cache

from naas_abi.apps.nexus.apps.api.app.core.feature_flags import KNOWN_FEATURE_KEYS
from naas_abi.apps.nexus.apps.api.app.services.event_log.bridge import platform_catalogs
from naas_abi.apps.nexus.apps.api.app.services.event_log.summary import label_of
from naas_abi.apps.nexus.apps.api.app.services.iam import iam_ontology
from naas_abi.apps.nexus.apps.api.app.services.iam.catalog import FEATURE_OF, NEXUS_CATALOG
from naas_abi.ontologies.modules.NexusPlatformOntology import Feature
from naas_abi_core.services.iam import roles
from naas_abi_core.services.iam.action_types import action_iri
from naas_abi_core.services.iam.catalog import ActionCatalog, CatalogRegistry
from rdflib import OWL, RDF, RDFS, Graph, Literal, Namespace, URIRef

ABI = Namespace("http://ontology.naas.ai/abi/")
NEXUS = Namespace("http://ontology.naas.ai/nexus/")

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


def build_vocabulary(
    catalogs: Sequence[ActionCatalog], features: Iterable[str], feature_of: Mapping[str, str]
) -> Graph:
    graph = Graph()

    def named(iri: str, kind: URIRef, label: str) -> URIRef:
        subject = URIRef(iri)
        graph.add((subject, RDF.type, kind))
        graph.add((subject, RDFS.label, Literal(label)))
        return subject

    held = actions_of_roles(catalogs)
    reached = frozenset().union(*held.values())

    for policy, levels in iam_ontology.ROLE_LEVELS.items():
        name = policy.removeprefix("builtin.").replace("_", " ")
        role = named(iam_ontology.role_iri(policy), OWL.Class, f"built-in {name} role")
        graph.add((role, RDFS.subClassOf, ABI.BuiltInRole))
        graph.add((role, ABI.iamPolicy, Literal(policy)))
        for level in levels:
            graph.add((role, ABI.allowsActionLevel, Literal(level)))
        for nexus_role in iam_ontology.NEXUS_ROLES[policy]:
            graph.add((NEXUS[nexus_role], RDFS.subClassOf, role))
        for action in held.get(policy, ()):
            graph.add((role, ABI.hasRealization, URIRef(action_iri(*action.split(":", 1)))))

    for key in features:
        graph += Feature(_uri=iam_ontology.feature_iri(key), label=key, feature_key=key).rdf()

    for catalog in catalogs:
        actions = [a for a in catalog.actions if catalog.qualified(a.name) in reached]
        if not actions:
            continue
        service = named(iam_ontology.service_iri(catalog.service), ABI.Service, catalog.service)
        graph.add((service, RDF.type, OWL.NamedIndividual))
        for spec in actions:
            qualified = catalog.qualified(spec.name)
            action = named(action_iri(catalog.service, spec.name), OWL.Class, qualified)
            graph.add((action, RDFS.subClassOf, ABI.ActionType))
            graph.add((action, ABI.actionLevel, Literal(spec.level)))
            graph.add((service, ABI.hasAction, action))
            feature = feature_of.get(spec.name) if catalog is NEXUS_CATALOG else None
            if feature is not None:
                gate = URIRef(iam_ontology.feature_iri(feature))
                graph.add((gate, NEXUS.gatesAction, action))
            for event_type in spec.events:
                event = named(event_type, OWL.Class, label_of(event_type))
                graph.add((event, RDFS.subClassOf, ABI.LogProcess))
                graph.add((event, ABI.realizesAction, action))
    return graph


@lru_cache(maxsize=1)
def platform_vocabulary() -> Graph:
    """The running code's. Shared: read it, never change it."""
    return build_vocabulary(platform_catalogs(), KNOWN_FEATURE_KEYS, FEATURE_OF)
