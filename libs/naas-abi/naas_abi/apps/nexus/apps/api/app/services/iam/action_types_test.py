"""The nexus catalog's actions as ontology process types (#1863): the committed
file is the catalog's, and every action is an ``abi:ActionType`` subclass. The
event types Nexus defines and the catalog's ``events`` agree, both ways (#1866)."""

from __future__ import annotations

from typing import cast

import pytest
from naas_abi.apps.nexus.apps.api.app.services.iam.action_types import (
    NEXUS_ACTION_TYPES_FILE,
    nexus_event_ontology_files,
    render_nexus_action_types,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.catalog import NEXUS_CATALOG
from naas_abi.apps.nexus.apps.api.app.services.identity_events.events import EVENT_CLASSES
from naas_abi_core.services.iam.action_types import (
    ACTION_ONTOLOGY_FILE,
    ACTION_TYPE,
    IAM_ACTION,
    action_iri,
    event_ontology_files,
)
from rdflib import RDFS, Graph, Literal, URIRef
from rdflib.query import ResultRow

ABI = "http://ontology.naas.ai/abi/"
REALIZES = f"{ABI}realizesAction"
PREFIXES = f"PREFIX abi: <{ABI}>\nPREFIX rdfs: <{RDFS}>\n"


@pytest.fixture(scope="module")
def graph() -> Graph:
    """The action types and every event ontology, the engine's (abi:AdminChange) and
    Nexus's, as the triple store holds them."""
    found = Graph()
    for path in (
        ACTION_ONTOLOGY_FILE,
        NEXUS_ACTION_TYPES_FILE,
        *event_ontology_files(),
        *nexus_event_ontology_files(),
    ):
        found.parse(path, format="turtle")
    return found


def _select(graph: Graph, query: str) -> set[str]:
    return {str(cast(ResultRow, row)[0]) for row in graph.query(PREFIXES + query)}


def test_the_committed_action_types_are_those_of_the_catalog():
    committed = NEXUS_ACTION_TYPES_FILE.read_text(encoding="utf-8")
    assert committed == render_nexus_action_types(), (
        "NexusActionTypes.ttl is stale: regenerate it with "
        "`python -m naas_abi.apps.nexus.apps.api.app.services.iam.action_types`"
    )


def test_every_nexus_action_is_an_action_type():
    graph = Graph().parse(NEXUS_ACTION_TYPES_FILE, format="turtle")
    classes = set(graph.subjects(RDFS.subClassOf, URIRef(ACTION_TYPE)))
    assert classes == {URIRef(action_iri("nexus", a.name)) for a in NEXUS_CATALOG.actions}
    assert (
        URIRef(action_iri("nexus", "CreateWorkspace")),
        URIRef(IAM_ACTION),
        Literal("nexus:CreateWorkspace"),
    ) in graph


def test_nexus_defines_the_account_and_system_administration_records():
    names = {path.name for path in nexus_event_ontology_files()}
    assert {
        "AccountEventOntology.ttl",
        "AppProjectEventOntology.ttl",
        "IdentityEventOntology.ttl",
        "NexusActionEventOntology.ttl",
        "OrganizationEventOntology.ttl",
        "SettingsEventOntology.ttl",
        "SysadminEventOntology.ttl",
    } <= names


def test_every_nexus_action_answers_its_spec_events_and_nothing_else(graph: Graph):
    for spec in NEXUS_CATALOG.actions:
        found = _select(
            graph,
            "SELECT ?event WHERE { ?event abi:realizesAction "
            f"<{action_iri('nexus', spec.name)}> }}",
        )
        assert found == set(spec.events), f"nexus:{spec.name}"


def _defined_in(paths) -> set[str]:
    found: set[str] = set()
    for path in paths:
        found |= {
            str(s) for s in Graph().parse(path, format="turtle").subjects(RDFS.subClassOf, None)
        }
    return found


def test_every_nexus_event_type_answers_the_nexus_actions_that_name_it(graph: Graph):
    """From the event's side: Nexus's own event types, and the engine's that a nexus
    action names (#1868: S4's rule relaxed, the links in NexusActionEventOntology)."""
    naming: dict[str, set[str]] = {}
    for spec in NEXUS_CATALOG.actions:
        for event in spec.events:
            naming.setdefault(event, set()).add(f"nexus:{spec.name}")
    nexus_events = _defined_in(nexus_event_ontology_files())
    engine_events = _defined_in(event_ontology_files())
    # Every event a nexus action names is defined: by Nexus, or by the engine.
    assert set(naming) <= nexus_events | engine_events
    for event in nexus_events | set(naming):
        found = _select(
            graph,
            "SELECT ?name WHERE { "
            f"<{event}> abi:realizesAction ?action . "
            '?action abi:iamAction ?name . FILTER(STRSTARTS(?name, "nexus:")) }',
        )
        assert found == naming.get(event, set()), event


def test_a_nexus_action_names_the_engine_event_its_call_records(graph: Graph):
    """S6 (#1868): the files, vector collections, access edits and memberships a
    nexus action changes through a kernel service or IAM's audited changes are
    recorded by the engine's own event type, which names the action back."""

    def realized_by(event: str) -> set[str]:
        return _select(
            graph,
            f"SELECT ?name WHERE {{ <{ABI}{event}> abi:realizesAction ?action . "
            '?action abi:iamAction ?name . FILTER(STRSTARTS(?name, "nexus:")) }',
        )

    assert realized_by("object_storage/ObjectPut") == {
        "nexus:PutFile",
        "nexus:PutMyFile",
        "nexus:PutObjectStoreFile",
        "nexus:PutOrgFile",
        "nexus:PutPlatformFile",
        "nexus:PutUserStorage",
        "nexus:WriteRootStorage",
    }
    assert realized_by("object_storage/ObjectDeleted") == {
        "nexus:DeleteFile",
        "nexus:DeleteMyFile",
        "nexus:DeleteObjectStoreFile",
        "nexus:DeleteOrgFile",
        "nexus:DeletePlatformFile",
    }
    assert realized_by("vector_store/CollectionEnsured") == {"nexus:CreateVectorCollection"}
    assert realized_by("vector_store/CollectionDeleted") == {"nexus:DeleteVectorCollection"}
    assert realized_by("vector_store/DocumentsDeleted") == {"nexus:DeleteCollectionVectors"}
    assert realized_by("iam/PolicyChange") == {
        "nexus:AssignOntology",
        "nexus:UpdateMapsAccess",
        "nexus:UpdateResourceAccess",
    }
    assert realized_by("iam/GroupMembershipChange") == {
        f"nexus:{verb}{scope}Member"
        for verb in ("Invite", "Update", "Remove")
        for scope in ("Organization", "Workspace")
    }
    # The engine's own links stay (its test proves them over its files).
    assert {
        URIRef(action_iri("object_storage", "PutObject")),
        URIRef(action_iri("object_storage", "PutObjectStream")),
    } <= set(graph.objects(URIRef(f"{ABI}object_storage/ObjectPut"), URIRef(REALIZES)))


def test_the_identity_events_realize_their_actions(graph: Graph):
    """#1868: Nexus's identity and access events are event types (abi:LogProcess),
    each naming the nexus actions whose runs publish it, in SPARQL both ways."""
    nexus = "http://ontology.naas.ai/nexus/"

    def actions_of(event: str) -> set[str]:
        return _select(
            graph,
            f"SELECT ?name WHERE {{ <{nexus}{event}> abi:realizesAction ?a . "
            "?a abi:iamAction ?name }",
        )

    def events_of(action: str) -> set[str]:
        return _select(
            graph,
            f'SELECT ?event WHERE {{ ?a abi:iamAction "nexus:{action}" . '
            "?event abi:realizesAction ?a }",
        )

    assert actions_of("CreateOrganization") == {"nexus:CreateOrganization"}
    assert actions_of("DeleteOrganization") == {"nexus:DeletePlatformOrganization"}
    # An organization's admins set the group of several of its workspaces (#1956).
    assert actions_of("UpdateWorkspace") == {
        "nexus:UpdateOrganization",
        "nexus:UpdateWorkspace",
        "nexus:UpdateWorkspaceTheme",
    }
    assert actions_of("DeleteWorkspace") == {
        "nexus:DeleteWorkspace",
        "nexus:DeleteOrganizationWorkspace",
    }
    assert actions_of("ConfigureWorkspaceAgent") == {
        "nexus:CreateAgent",
        "nexus:UpdateAgent",
        "nexus:DeleteAgent",
        "nexus:CreateWorkspace",
        "nexus:DeleteWorkspace",
        "nexus:DeleteOrganizationWorkspace",
    }
    # A workspace's agents and apps are deleted with it, each logged (#1956).
    for action in ("DeleteWorkspace", "DeleteOrganizationWorkspace"):
        assert events_of(action) == {
            f"{nexus}DeleteWorkspace",
            f"{nexus}RemoveUserFromWorkspace",
            f"{nexus}ConfigureWorkspaceAgent",
            f"{nexus}ConfigureWorkspaceApp",
        }
    assert events_of("CreateWorkspace") == {
        f"{nexus}CreateWorkspace",
        f"{nexus}ConfigureWorkspaceAgent",
    }
    assert events_of("InviteOrganizationMember") == {
        f"{ABI}iam/GroupMembershipChange",
        f"{nexus}CreateUser",
        f"{nexus}AddUserToOrganization",
    }
    # Each is an abi:LogProcess, and stays NexusPlatformOntology's process; beside
    # them, the session Nexus opens after a sign-in (#2136), linked to no action.
    from naas_abi.apps.nexus.apps.api.app.services.identity_events.session import OpenSession

    assert _select(
        graph,
        f"SELECT ?e WHERE {{ ?e rdfs:subClassOf abi:LogProcess . "
        f'FILTER(STRSTARTS(STR(?e), "{nexus}")) }}',
    ) == {str(kind._class_uri) for kind in EVENT_CLASSES.values()} | {OpenSession._class_uri}


def test_the_system_and_account_records_are_admin_changes(graph: Graph):
    assert _select(graph, "SELECT ?event WHERE { ?event rdfs:subClassOf abi:AdminChange }") >= {
        f"{ABI}iam/AccountChange",
        f"{ABI}sysadmin/ResourceChange",
        f"{ABI}sysadmin/ResourceReveal",
        f"{ABI}sysadmin/JobChange",
        f"{ABI}sysadmin/AgentRunChange",
        f"{ABI}settings/ConfigurationChange",
        f"{ABI}organization/DomainChange",
    }
    assert _select(
        graph,
        'SELECT ?event WHERE { ?action abi:iamAction "nexus:ManageSystem" . '
        "?event abi:realizesAction ?action }",
    ) == {
        f"{ABI}sysadmin/ResourceChange",
        f"{ABI}sysadmin/ResourceReveal",
        f"{ABI}sysadmin/JobChange",
        f"{ABI}sysadmin/AgentRunChange",
    }


def test_the_module_loads_every_nexus_event_ontology_into_the_schema():
    from naas_abi import NEXUS_EVENT_ONTOLOGY_FILES

    assert set(NEXUS_EVENT_ONTOLOGY_FILES) == set(nexus_event_ontology_files())


def test_the_settings_domain_and_submission_records_realize_their_actions(graph: Graph):
    """#1868: a workspace's configuration changes, an organization's domains and an
    app project submitted for review have their event types."""

    def actions_of(event: str) -> set[str]:
        return _select(
            graph,
            f"SELECT ?name WHERE {{ <{ABI}{event}> abi:realizesAction ?a . ?a abi:iamAction ?name }}",
        )

    assert actions_of("settings/ConfigurationChange") == {
        f"nexus:{name}"
        for name in (
            "CreateSecret",
            "UpdateSecret",
            "DeleteSecret",
            "ImportSecrets",
            "CreateServer",
            "UpdateServer",
            "DeleteServer",
            "CreateAbiServer",
            "UpdateAbiServer",
            "DeleteAbiServer",
            "UpdateProviderModel",
            "SetDefaultRepo",
            "UpdatePlatformColors",
            "UpdatePlatformLanguages",
            "ManagePlatformAnnouncements",
            "ManageOrganizationAnnouncements",
            "ManageWorkspaceAnnouncements",
        )
    }
    assert actions_of("organization/DomainChange") == {
        "nexus:AddOrganizationDomain",
        "nexus:VerifyOrganizationDomain",
        "nexus:UpdateOrganizationDomain",
        "nexus:RemoveOrganizationDomain",
    }
    assert actions_of("apps/AppProjectSubmitted") == {"nexus:SubmitAppProject"}
    assert _select(
        graph, f"SELECT ?p WHERE {{ <{ABI}apps/AppProjectSubmitted> rdfs:subClassOf ?p }}"
    ) == {f"{ABI}LogProcess"}
