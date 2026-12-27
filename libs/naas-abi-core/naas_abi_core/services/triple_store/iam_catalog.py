"""triple_store's action catalog.

``graph/<iri>`` is a named graph, by IRI, opaque and placed; ``graph/default``
is the default graph (an encoded IRI always holds ``%3A``, so the two never
collide). ``view/<name>`` is a platform-level view. ``schema/<source>`` is a
schema the schema graph holds, by the source it is stored under (a module's
ontology: ``module/<module id>/<path>``), platform-level.
"""

from __future__ import annotations

from urllib.parse import quote

from naas_abi_core.services.iam.catalog import (
    ActionCatalog,
    ResourceType,
    event_types,
    service_action,
    stream_subjects,
)
from naas_abi_core.services.iam.IAMPorts import Seal
from naas_abi_core.services.iam.names import encode_id, resource_name

SERVICE = "triple_store"
SUBJECT_PREFIX = "abi.svc.triple_store.v1"
# The namespace of its event types (``ActionSpec.events``); each names the actions
# it realizes (``abi:realizesAction``) in ``ontologies/modules/*EventOntology.ttl``.
EVENTS = "http://ontology.naas.ai/abi/triple_store/"
STREAM = stream_subjects(f"{SUBJECT_PREFIX}.transfer")
GRAPH = "graph"
VIEW = "view"
SCHEMA = "schema"
DEFAULT_GRAPH = "default"


def _subject(name: str) -> str:
    return f"{SUBJECT_PREFIX}.{name}"


CATALOG = ActionCatalog(
    service=SERVICE,
    version=2,
    resource_types=(
        ResourceType(
            GRAPH,
            id="opaque",
            description="A named graph, by IRI. `default` is the default graph.",
        ),
        ResourceType(VIEW, id="opaque", placement="platform", description="A view."),
        ResourceType(
            SCHEMA,
            id="path",
            placement="platform",
            description=(
                "A schema of the schema graph, by its source: "
                "`module/<module id>/<path>` for a module's ontology."
            ),
        ),
    ),
    actions=(
        service_action("ListGraphs", "list", (GRAPH,), _subject("list_graphs")),
        service_action("Get", "read", (GRAPH,), _subject("get")),
        service_action(
            "GetSubjectGraph", "read", (GRAPH,), _subject("get_subject_graph")
        ),
        # A failed query is recorded (TripleStoreError), a successful one is not.
        service_action(
            "Query",
            "read",
            (GRAPH,),
            _subject("query"),
            events=event_types(EVENTS, "TripleStoreError"),
        ),
        service_action(
            "QueryStream",
            "read",
            (GRAPH,),
            *STREAM,
            events=event_types(EVENTS, "TripleStoreError"),
        ),
        service_action(
            "QueryView",
            "read",
            (VIEW,),
            _subject("query_view"),
            events=event_types(EVENTS, "TripleStoreError"),
        ),
        service_action(
            "Export",
            "read",
            (GRAPH,),
            *STREAM,
            events=event_types(EVENTS, "TripleStoreError"),
        ),
        # In process only: it wires a bus callback, there is no NATS subject.
        service_action(
            "Subscribe",
            "read",
            (GRAPH,),
            description="Receive the triples inserted into or removed from a graph.",
        ),
        service_action(
            "Insert",
            "write",
            (GRAPH,),
            _subject("insert"),
            events=event_types(EVENTS, "TriplesInserted", "TripleStoreError"),
        ),
        service_action(
            "Remove",
            "write",
            (GRAPH,),
            _subject("remove"),
            events=event_types(EVENTS, "TriplesRemoved", "TripleStoreError"),
        ),
        service_action(
            "CreateGraph",
            "write",
            (GRAPH,),
            _subject("create_graph"),
            creates=True,
            events=event_types(EVENTS, "GraphCreated", "TripleStoreError"),
        ),
        service_action(
            "ClearGraph",
            "admin",
            (GRAPH,),
            _subject("clear_graph"),
            events=event_types(EVENTS, "GraphCleared", "TripleStoreError"),
        ),
        service_action(
            "DropGraph",
            "admin",
            (GRAPH,),
            _subject("drop_graph"),
            events=event_types(EVENTS, "GraphDropped", "TripleStoreError"),
        ),
        service_action(
            "HandleViewEvent", "admin", (VIEW,), _subject("handle_view_event")
        ),
        # Writes the shared schema graph, but only what this source asserts.
        service_action(
            "LoadSchema",
            "write",
            (SCHEMA,),
            _subject("load_schema"),
            description="Load an ontology into the schema graph under its source.",
            events=event_types(EVENTS, "SchemaLoaded", "TripleStoreError"),
        ),
        # In process only: no NATS subject. The bookkeeping runs as the engine.
        service_action(
            "RemoveSchema",
            "admin",
            (SCHEMA,),
            description="Remove a schema of the schema graph, by its source.",
            events=event_types(EVENTS, "SchemaRemoved", "TripleStoreError"),
        ),
    ),
)

# The graph of the platform itself (its organizations, workspaces, people, roles and
# offers) and those below it, one per organization (#2235). Nexus derives them.
PLATFORM_GRAPH = "http://ontology.naas.ai/graph/platform"
# Below it too, the graph of one person, ``<prefix><their IAM id>`` (#2236): theirs alone.
USER_GRAPHS = f"{PLATFORM_GRAPH}/user/"
GRAPH_WRITES = ("Insert", "Remove", "CreateGraph", "ClearGraph", "DropGraph")
# Everything that says a graph is there, or what it holds.
GRAPH_READS = tuple(
    action.name
    for action in CATALOG.actions
    if GRAPH in action.resource_types and action.name not in GRAPH_WRITES
)


def is_user_graph(iri: str) -> bool:
    """Whether ``iri`` is one person's graph, which no one else reads."""
    return iri.startswith(USER_GRAPHS)


def user_graph(user_id: str) -> str:
    """The graph about one person, by the id their calls name them by."""
    return f"{USER_GRAPHS}{quote(user_id, safe='')}"


_USER_GRAPHS_NAME = resource_name(SERVICE, GRAPH, USER_GRAPHS, kind="opaque")
# The graph of the user of the call, as a policy or a seal names it.
OWN_USER_GRAPH = _USER_GRAPHS_NAME + "${principal.id}"

# Written by Nexus (``api``) alone, and by the engine, which restores snapshots: no
# policy, the platform admin's included, writes, clears or drops one. Reading them
# stays IAM's to give. At the platform only: a graph of the same IRI that a workspace
# made before is that workspace's, and stays writable there.
#
# A person's graph is sealed for its reads as well, but to that person: "every graph",
# the platform admin's right, is not theirs.
SEALS: tuple[Seal, ...] = (
    *(
        Seal(
            resource_name(SERVICE, GRAPH, PLATFORM_GRAPH, kind="opaque") + rest,
            "api",
            co_owners=("engine",),
            actions=tuple(CATALOG.qualified(action) for action in GRAPH_WRITES),
        )
        for rest in ("", encode_id("/", "opaque") + "*")
    ),
    Seal(
        _USER_GRAPHS_NAME + "*",
        "api",
        co_owners=("engine",),
        actions=tuple(CATALOG.qualified(action) for action in GRAPH_READS),
        person=OWN_USER_GRAPH,
    ),
)
