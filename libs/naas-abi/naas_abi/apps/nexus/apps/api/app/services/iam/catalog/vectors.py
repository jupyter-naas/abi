"""Vectors: ``vector_collection/<name>`` (the engine's vector store holds them).

A collection is a platform-wide resource of the kernel (``vector_store:collection/<name>``),
placed in a workspace when Nexus made it there (a conversation's file index, a
collection created from the workspace). So the Nexus type is platform-level
(``abi:nexus:vector_collection/<name>``), as datasets are: the workspace a request
names carries the ``vectors`` feature and the caller's membership; the roles'
platform companions reach the collections (``PLATFORM_ACCESS``), and the kernel then
decides each call as the caller (``VectorStoreService``).

Changing collections from a workspace (create one, delete its vectors, set the
embedding model of one placed in it) is
``vector_collection_write/<name>``, placed in the workspace: ``admin``, so its owners and
admins alone. Deleting a collection is ``DeleteVectorCollection`` on the platform
type: no role holds it, the platform admin does (the engine's ``DeleteCollection``
is ``admin`` too).
"""

from naas_abi.apps.nexus.apps.api.app.services.iam.catalog.dsl import action, rtype
from naas_abi.apps.nexus.apps.api.app.services.iam.catalog.events import (
    COLLECTION_DELETED,
    COLLECTION_ENSURED,
    DOCUMENTS_DELETED,
)
from naas_abi_core.services.iam.catalog import PlatformAccess

TYPES = (
    rtype(
        "vector_collection",
        id="path",
        platform=True,
        description="A vector collection of the engine's vector store.",
    ),
    rtype(
        "vector_collection_write",
        id="path",
        description=(
            "A vector collection as a workspace changes it: create, delete vectors, set "
            "its embedding model."
        ),
    ),
)

ACTIONS = (
    action("ListVectorCollections", "list", "vector_collection", feature="vectors"),
    action("GetVectorCollection", "read", "vector_collection", feature="vectors"),
    # The documents of a collection, page by page, with their metadata.
    action("ListCollectionVectors", "read", "vector_collection", feature="vectors"),
    # Nearest neighbours by vector, by a stored vector's id, or by text.
    action("SearchVectorCollection", "read", "vector_collection", feature="vectors"),
    # Writes from a workspace: its owners and admins.
    action(
        "CreateVectorCollection",
        "admin",
        "vector_collection_write",
        feature="vectors",
        events=COLLECTION_ENSURED,
    ),
    action(
        "DeleteCollectionVectors",
        "admin",
        "vector_collection_write",
        feature="vectors",
        events=DOCUMENTS_DELETED,
    ),
    # The embedding model a collection placed in the workspace records (#1748).
    action("SetVectorCollectionModel", "admin", "vector_collection_write", feature="vectors"),
    # Dropping a collection with every vector in it: the platform admin's.
    action(
        "DeleteVectorCollection",
        "admin",
        "vector_collection",
        feature="vectors",
        events=COLLECTION_DELETED,
    ),
)

# What every workspace viewer and member may ask of the platform's collections; the
# kernel answers with those placed in their workspaces and those the deployment
# shares, no other.
VIEWER_ACTIONS = (
    "ListVectorCollections",
    "GetVectorCollection",
    "ListCollectionVectors",
    "SearchVectorCollection",
)

PLATFORM_ACCESS = (PlatformAccess(("vector_collection/*",), viewer=VIEWER_ACTIONS),)
