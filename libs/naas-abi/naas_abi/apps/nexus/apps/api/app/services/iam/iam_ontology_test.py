"""The IAM ontology, the generated part of the platform ontology (#2234): the committed file is the
code's, every action has exactly one service, every known feature its actions
(``FEATURE_OF``), every built-in role the levels ``roles.py`` gives it."""

from __future__ import annotations

from collections import defaultdict

import pytest
from naas_abi.apps.nexus.apps.api.app.core.feature_flags import KNOWN_FEATURE_KEYS
from naas_abi.apps.nexus.apps.api.app.services.event_log.bridge import platform_catalogs
from naas_abi.apps.nexus.apps.api.app.services.iam.action_types import NEXUS_ACTION_TYPES_FILE
from naas_abi.apps.nexus.apps.api.app.services.iam.catalog import FEATURE_OF, NEXUS_CATALOG
from naas_abi.apps.nexus.apps.api.app.services.iam.iam_ontology import (
    COMMAND,
    IAM_ONTOLOGY_FILE,
    NEXUS,
    feature_iri,
    render,
    role_iri,
    service_iri,
)
from naas_abi_core.services.iam import roles
from naas_abi_core.services.iam.action_types import (
    ABI,
    ACTION_TYPE,
    ENGINE_ACTION_TYPES_FILE,
    action_iri,
)
from naas_abi_core.services.iam.catalog import LEVELS
from rdflib import RDF, RDFS, Graph, Literal, URIRef

HAS_ACTION = URIRef(f"{ABI}hasAction")
IS_ACTION_OF = URIRef(f"{ABI}isActionOf")
GATES_ACTION = URIRef(f"{NEXUS}gatesAction")
REQUIRES_FEATURE = URIRef(f"{NEXUS}requiresFeature")
ALLOWS_LEVEL = URIRef(f"{ABI}allowsActionLevel")


@pytest.fixture(scope="module")
def graph() -> Graph:
    """The IAM ontology and the action types it links, as the triple store holds them."""
    found = Graph()
    for path in (IAM_ONTOLOGY_FILE, ENGINE_ACTION_TYPES_FILE, NEXUS_ACTION_TYPES_FILE):
        found.parse(path, format="turtle")
    return found


def _action_types(graph: Graph) -> set[URIRef]:
    return {
        s for s in graph.subjects(RDFS.subClassOf, URIRef(ACTION_TYPE)) if isinstance(s, URIRef)
    }


def test_the_committed_iam_ontology_is_that_of_the_code():
    assert IAM_ONTOLOGY_FILE.read_text(encoding="utf-8") == render(), (
        f"IAMOntology.ttl is stale: regenerate it with `{COMMAND}`"
    )


def test_every_action_type_has_exactly_one_service_its_own(graph):
    actions = _action_types(graph)
    assert actions
    for action in actions:
        services = list(graph.objects(action, IS_ACTION_OF))
        service = str(action).removeprefix(f"{ABI}action/").split("/")[0]
        assert services == [URIRef(service_iri(service))], action


def test_a_service_has_the_actions_of_its_catalog_and_no_other(graph):
    catalogs = platform_catalogs()
    assert {c.service for c in catalogs} >= {"iam", "keyvalue", "triple_store", "nexus"}
    for catalog in catalogs:
        found = set(graph.objects(URIRef(service_iri(catalog.service)), HAS_ACTION))
        assert found == {URIRef(action_iri(catalog.service, a.name)) for a in catalog.actions}
    assert set(graph.subjects(RDF.type, URIRef(f"{ABI}Service"))) == {
        URIRef(service_iri(c.service)) for c in catalogs
    }


def test_every_known_feature_gates_the_actions_that_need_it(graph):
    expected: dict[str, set[URIRef]] = defaultdict(set)
    for action, feature in FEATURE_OF.items():
        expected[feature].add(URIRef(action_iri(NEXUS_CATALOG.service, action)))
    features = set(graph.subjects(RDF.type, URIRef(f"{NEXUS}Feature")))
    assert features == {URIRef(feature_iri(key)) for key in KNOWN_FEATURE_KEYS}
    for key in KNOWN_FEATURE_KEYS:
        assert set(graph.objects(URIRef(feature_iri(key)), GATES_ACTION)) == expected[key]
    for action, feature in FEATURE_OF.items():
        assert list(graph.objects(URIRef(action_iri("nexus", action)), REQUIRES_FEATURE)) == [
            URIRef(feature_iri(feature))
        ]


def test_every_built_in_role_allows_the_levels_of_roles_py(graph):
    # roles.py's levels, and every level of the catalogs for the platform admin.
    expected = {**roles.ROLE_LEVELS, roles.PLATFORM_ADMIN: set(LEVELS)}
    for policy, levels in expected.items():
        role = URIRef(role_iri(policy))
        assert {str(level) for level in graph.objects(role, ALLOWS_LEVEL)} == set(levels), policy
        assert graph.value(role, URIRef(f"{ABI}iamPolicy")) == Literal(policy)
    assert set(graph.subjects(RDFS.subClassOf, URIRef(f"{ABI}BuiltInRole"))) == {
        URIRef(role_iri(policy)) for policy in expected
    }


def test_the_nexus_access_roles_are_built_in_roles(graph):
    assert (
        URIRef(f"{NEXUS}WorkspaceViewerRole"),
        RDFS.subClassOf,
        URIRef(role_iri(roles.VIEWER)),
    ) in graph
    assert (
        URIRef(f"{NEXUS}PlatformSuperadminRole"),
        RDFS.subClassOf,
        URIRef(role_iri(roles.PLATFORM_ADMIN)),
    ) in graph


def test_an_organizations_member_is_no_built_in_member(graph):
    """ "<O> people" holds "Organization view" there, two actions, never builtin.member."""
    member = URIRef(f"{NEXUS}OrganizationMemberRole")
    assert set(graph.objects(member, RDFS.subClassOf)) == set()
    assert (
        URIRef(f"{NEXUS}OrganizationAdminRole"),
        RDFS.subClassOf,
        URIRef(role_iri(roles.ADMIN)),
    ) in graph
