"""Vectors: ``vector_collection/<name>`` (the engine's vector store holds them).

A collection is a platform-wide resource of the kernel (``vector_store:collection/<name>``),
placed in a workspace when Nexus made it there (a conversation's file index, a
collection created from the workspace). So the Nexus type is platform-level
(``abi:nexus:vector_collection/<name>``), as datasets are: the workspace a request
names carries the ``vectors`` feature and the caller's membership. No role reaches a
collection by itself (#1935): a workspace's people read the collections its offer gives
(``GivenVectors``, ``iam/given_vectors.py``), and Nexus decides the workspace's own
(placed in it) on ``vector_collection/-``, "the workspace's own", which every role's
platform companions reach (``PLATFORM_ACCESS``). The kernel then decides each call as the
caller (``VectorStoreService``).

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

# What a workspace's viewers and members do with its own collections (``vector_collection/-``,
# "the workspace's own", decided in the workspace a request names) and with those its offer
# gives; the kernel then answers as the caller.
OWN = "-"
VIEWER_ACTIONS = (
    "ListVectorCollections",
    "GetVectorCollection",
    "ListCollectionVectors",
    "SearchVectorCollection",
)

PLATFORM_ACCESS = (PlatformAccess((f"vector_collection/{OWN}",), viewer=VIEWER_ACTIONS),)
