"""The vector collections a workspace is given, and what it closes of them: the Vectors
part of its offer (ADR ``20261202_vector_collections_in_workspaces``, amended by #1935).

A collection is a platform-wide resource of the kernel (``vector_store:collection/<name>``):
placed in a workspace when Nexus made it there, the platform's otherwise. A collection
placed in W is always W's own; one placed in another workspace is never shown in W. Of the
others (the platform's, an organization's) W uses those its offer "<W> access" **gives**,
less what it, or its organization's "<O> access", closes: a collection made after the
deploy is visible nowhere until it is given.

| Section | Effect | Actions | Resources |
|---|---|---|---|
| ``GivenVectors`` (parts ``GivenVectors2``...) | Allow | ``ListVectorCollections``, ``GetVectorCollection``, ``ListCollectionVectors``, ``SearchVectorCollection`` | ``abi:nexus:vector_collection/<name>``: a collection the workspace is given |
| ``GivenVectorData`` (parts) | Allow | the vector store's reads (``vector_store:ListCollections``, ``GetCollectionInfo``, ``ListVectors``, ``ListVectorsStream``, ``Search``, ``CountVectors``, ``GetVector``) | ``abi:vector_store:collection/<name>`` and ``abi:vector_store:vector/<name>/*`` |
| ``OfferVectorsDeny`` (parts ``OfferVectorsDeny2``...) | Deny | the same | ``${scope}/nexus:vector_collection/<name>``: a collection the workspace does not use |

The given section is an Allow on absolute names: IAM gives it to W's people while they
belong to W, within their level (core "Given statements"), and only whoever holds a
collection gives it (the platform admin); a workspace admin removes one. IAM decides a
collection on its platform name whatever the workspace a request names, so Nexus keeps
each workspace to its own part (``vectors/access.py`` reads the offer of the workspace and
of its organization). Pure: no IAM, no database.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any
from urllib.parse import unquote

from naas_abi.apps.nexus.apps.api.app.services.iam.names import (
    SERVICE,
    nexus_resource,
    scoped_resource,
)
from naas_abi_core.services.iam.names import resource_name
from naas_abi_core.services.iam.policy import MAX_PATTERNS
from naas_abi_core.services.vector_store.IVectorStorePort import COLLECTION_NAME

GIVEN_SID = "GivenVectors"
DENY_SID = "OfferVectorsDeny"
# The kernel half of what is given: the vector store decides every read as the caller.
DATA_SID = "GivenVectorData"
SIDS = (GIVEN_SID, DATA_SID, DENY_SID)
GIVEN_SIDS = frozenset({GIVEN_SID})
DENY_SIDS = frozenset({DENY_SID})
# What a closed collection takes away: everything Nexus reads of it.
ACTIONS = (
    f"{SERVICE}:ListVectorCollections",
    f"{SERVICE}:GetVectorCollection",
    f"{SERVICE}:ListCollectionVectors",
    f"{SERVICE}:SearchVectorCollection",
)
# The ``Offer`` fields: the collections given and those closed, by name.
FIELDS = ("vectors", "vectors_closed")

_PREFIX = "${scope}/" + f"{SERVICE}:vector_collection/"
_GIVEN_PREFIX = nexus_resource("vector_collection", id="-")[: -len("-")]


def valid_name(name: str) -> bool:
    """A collection a closure may name: the kernel's collection names (no path, no wildcard)."""
    return isinstance(name, str) and COLLECTION_NAME.fullmatch(name) is not None


def closed_name(name: str) -> str:
    """A collection the workspace closes, as its offer names it."""
    return scoped_resource("vector_collection", name)


def name_of(resource: str) -> str | None:
    """The collection a closed name stands for; None for any other name."""
    if not resource.startswith(_PREFIX):
        return None
    name = unquote(resource[len(_PREFIX) :])
    return name if valid_name(name) else None


def given_name(name: str) -> str:
    """A collection the workspace is given, by its platform name."""
    return nexus_resource("vector_collection", id=name)


def given_of(resources: Iterable[str]) -> set[str]:
    """The collections a given section names."""
    found: set[str] = set()
    for resource in resources:
        if resource.startswith(_GIVEN_PREFIX):
            name = unquote(resource[len(_GIVEN_PREFIX) :])
            if valid_name(name):
                found.add(name)
    return found


# What the kernel half gives: the vector store's reads of a given collection.
DATA_ACTIONS = (
    "vector_store:ListCollections",
    "vector_store:GetCollectionInfo",
    "vector_store:ListVectors",
    "vector_store:ListVectorsStream",
    "vector_store:Search",
    "vector_store:CountVectors",
    "vector_store:GetVector",
)


def data_names(name: str) -> list[str]:
    """The vector store's names of a given collection: it, and every vector in it."""
    return [
        resource_name("vector_store", "collection", [name], kind="path"),
        resource_name("vector_store", "vector", [name], kind="path") + "/*",
    ]


def _parts(
    sid: str, effect: str, resources: list[str], actions: Iterable[str] = ACTIONS
) -> list[dict[str, Any]]:
    return [
        {
            "sid": f"{sid}{start // MAX_PATTERNS + 1}" if start else sid,
            "effect": effect,
            "actions": list(actions),
            "resources": resources[start : start + MAX_PATTERNS],
        }
        for start in range(0, len(resources), MAX_PATTERNS)
    ]


def statements(given: Iterable[str] = (), closed: Iterable[str] = ()) -> list[dict[str, Any]]:
    """The Vectors sections of an offer: the given Allow (Nexus's names, then the vector
    store's), then the Deny naming each closed collection, each in parts past
    ``MAX_PATTERNS`` names."""
    names = sorted(set(given))
    return [
        *_parts(GIVEN_SID, "Allow", [given_name(n) for n in names]),
        *_parts(DATA_SID, "Allow", [r for n in names for r in data_names(n)], DATA_ACTIONS),
        *_parts(DENY_SID, "Deny", [closed_name(n) for n in sorted(set(closed))]),
    ]


def closed_of(resources: Iterable[str]) -> set[str]:
    """The collections a Deny of the section names."""
    return {name for r in resources if (name := name_of(r)) is not None}


__all__ = [
    "ACTIONS",
    "DATA_ACTIONS",
    "DATA_SID",
    "DENY_SID",
    "DENY_SIDS",
    "FIELDS",
    "GIVEN_SID",
    "GIVEN_SIDS",
    "SIDS",
    "closed_name",
    "closed_of",
    "given_name",
    "given_of",
    "name_of",
    "statements",
    "valid_name",
]
