"""document's action catalog.

``namespace/<ns>`` and ``collection/<ns>/<c>`` are placed containers holding
``document/<ns>/<c>/<id>``. Namespace administration is ``Namespaces``,
``EnsureCollection`` and ``DropCollection``, granted by policy like any other
action: no identity holds it implicitly. The built-in IdP's namespace is
sealed to it (``SEALS``): not even ``api`` or ``engine`` reach it. The core's
own namespaces (``naas_abi_core.*``: the engine's agent memory, the activity
log) are sealed to the engine.
"""

from __future__ import annotations

from naas_abi_core.services.iam.catalog import (
    ActionCatalog,
    ResourceType,
    event_types,
    service_action,
)
from naas_abi_core.services.iam.IAMPorts import Seal
from naas_abi_core.services.iam.names import anywhere

SERVICE = "document"
SUBJECT_PREFIX = "abi.svc.document.v1"
# The namespace of its event types (``ActionSpec.events``); each names the actions
# it realizes (``abi:realizesAction``) in ``ontologies/modules/DocumentEventOntology.ttl``.
# The core's own namespaces (``CORE_NAMESPACES``) record none.
EVENTS = "http://ontology.naas.ai/abi/document/"
NAMESPACE = "namespace"
COLLECTION = "collection"
DOCUMENT = "document"


def _subject(name: str) -> str:
    return f"{SUBJECT_PREFIX}.{name}"


CATALOG = ActionCatalog(
    service=SERVICE,
    version=1,
    resource_types=(
        ResourceType(NAMESPACE, id="path", id_prefix=True, description="A namespace."),
        ResourceType(
            COLLECTION,
            id="path",
            id_prefix=True,
            description="A collection, in its namespace.",
        ),
        ResourceType(DOCUMENT, id="path", description="A document, in its collection."),
    ),
    actions=(
        service_action("Namespaces", "list", (NAMESPACE,), _subject("namespaces")),
        service_action("Collections", "list", (COLLECTION,), _subject("collections")),
        service_action(
            "CollectionSpec", "read", (COLLECTION,), _subject("collection_spec")
        ),
        service_action(
            "EnsureCollection",
            "admin",
            (COLLECTION,),
            _subject("ensure_collection"),
            creates=True,
            events=event_types(EVENTS, "CollectionEnsured", "DocumentStoreError"),
        ),
        service_action(
            "DropCollection",
            "admin",
            (COLLECTION,),
            _subject("drop_collection"),
            events=event_types(EVENTS, "CollectionDropped", "DocumentStoreError"),
        ),
        service_action("Get", "read", (DOCUMENT,), _subject("get")),
        service_action(
            "Find", "read", (COLLECTION,), _subject("find"), _subject("aggregate")
        ),
        service_action("Count", "read", (COLLECTION,), _subject("count")),
        # A batch is its puts and deletes: each operation is checked as its
        # own Put or Delete, so either action reaches the batch subject.
        # ``put_batch`` holds only puts.
        service_action(
            "Put",
            "write",
            (DOCUMENT,),
            _subject("put"),
            _subject("batch"),
            _subject("put_batch"),
            events=event_types(EVENTS, "DocumentsPut", "DocumentStoreError"),
        ),
        service_action(
            "Delete",
            "write",
            (DOCUMENT,),
            _subject("delete"),
            _subject("batch"),
            events=event_types(EVENTS, "DocumentsDeleted", "DocumentStoreError"),
        ),
    ),
)

# Sealed to the built-in IdP, wherever a placement puts it.
IDP_NAMESPACE = "idp"
# The core's own namespaces, sealed to the engine: ``naas_abi_core.services.agent``
# (the engine's agent memory), ``naas_abi_core.services.activity_log``.
CORE_NAMESPACES = "naas_abi_core.*"
SEALS: tuple[Seal, ...] = (
    # Sealed at any placement: the platform's and every container's.
    *(
        Seal(pattern, "idp", module_id="idp")
        for rest in (
            f"document:namespace/{IDP_NAMESPACE}",
            f"document:collection/{IDP_NAMESPACE}/*",
            f"document:document/{IDP_NAMESPACE}/*",
        )
        for pattern in anywhere(rest)
    ),
    *(
        Seal(pattern, "engine")
        for rest in (
            f"document:namespace/{CORE_NAMESPACES}",
            f"document:collection/{CORE_NAMESPACES}",
            f"document:document/{CORE_NAMESPACES}",
        )
        for pattern in anywhere(rest)
    ),
)
