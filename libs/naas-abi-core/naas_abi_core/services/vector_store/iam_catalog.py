"""vector_store's action catalog.

``collection/<name>`` is a placed container; its vectors are
``vector/<collection>/<id>``. ``service/-`` is the service itself.
"""

from __future__ import annotations

from naas_abi_core.services.iam.catalog import (
    ActionCatalog,
    ResourceType,
    event_types,
    service_action,
    stream_subjects,
)

SERVICE = "vector_store"
SUBJECT_PREFIX = "abi.svc.vector_store.v1"
# The namespace of its event types (``ActionSpec.events``); each names the actions
# it realizes (``abi:realizesAction``) in ``ontologies/modules/*EventOntology.ttl``.
EVENTS = "http://ontology.naas.ai/abi/vector_store/"
STREAM = stream_subjects(f"{SUBJECT_PREFIX}.transfer")
COLLECTION = "collection"
VECTOR = "vector"
SERVICE_TYPE = "service"


def _subject(name: str) -> str:
    return f"{SUBJECT_PREFIX}.{name}"


CATALOG = ActionCatalog(
    service=SERVICE,
    # 2: Search travels on search_text and supports_text_search too; an older
    # engine's v1 does not replace it. 3: CreateCollection travels on
    # set_collection_embedding_model too.
    version=3,
    resource_types=(
        ResourceType(
            COLLECTION, id="path", id_prefix=True, description="A collection."
        ),
        ResourceType(VECTOR, id="path", description="A vector, in its collection."),
        ResourceType(
            SERVICE_TYPE,
            id="singleton",
            placement="platform",
            description="The vector store service itself.",
        ),
    ),
    actions=(
        service_action(
            "ListCollections", "list", (COLLECTION,), _subject("list_collections")
        ),
        service_action(
            "GetCollectionInfo", "read", (COLLECTION,), _subject("get_collection_info")
        ),
        # Setting a collection's embedding model is a collection update: the same
        # rights as creating it. Reading it is part of GetCollectionInfo.
        service_action(
            "CreateCollection",
            "write",
            (COLLECTION,),
            _subject("create_collection"),
            _subject("set_collection_embedding_model"),
            creates=True,
            events=event_types(EVENTS, "CollectionEnsured", "VectorStoreError"),
        ),
        service_action(
            "DeleteCollection",
            "admin",
            (COLLECTION,),
            _subject("delete_collection"),
            events=event_types(EVENTS, "CollectionDeleted", "VectorStoreError"),
        ),
        service_action("ListVectors", "list", (VECTOR,), _subject("list_vectors")),
        service_action("ListVectorsStream", "list", (VECTOR,), *STREAM),
        # Keyword search is checked as Search; asking whether the store has it
        # travels with it.
        service_action(
            "Search",
            "read",
            (COLLECTION,),
            _subject("search"),
            _subject("search_text"),
            _subject("supports_text_search"),
        ),
        service_action(
            "CountVectors", "read", (COLLECTION,), _subject("count_vectors")
        ),
        service_action("GetVector", "read", (VECTOR,), _subject("get_vector")),
        service_action(
            "StoreVectors",
            "write",
            (VECTOR,),
            _subject("store_vectors"),
            events=event_types(EVENTS, "DocumentsAdded", "VectorStoreError"),
        ),
        service_action(
            "UpdateVector",
            "write",
            (VECTOR,),
            _subject("update_vector"),
            events=event_types(EVENTS, "DocumentUpdated", "VectorStoreError"),
        ),
        service_action(
            "DeleteVectors",
            "write",
            (VECTOR,),
            _subject("delete_vectors"),
            events=event_types(EVENTS, "DocumentsDeleted", "VectorStoreError"),
        ),
        service_action("Initialize", "admin", (SERVICE_TYPE,), _subject("initialize")),
        service_action("Close", "admin", (SERVICE_TYPE,), _subject("close")),
    ),
)
