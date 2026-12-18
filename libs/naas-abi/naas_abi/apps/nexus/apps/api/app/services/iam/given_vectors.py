"""The vector collections a workspace does not use: the Vectors part of its offer (ADR
``20261202_vector_collections_in_workspaces``).

A collection is a platform-wide resource of the kernel (``vector_store:collection/<name>``):
placed in a workspace when Nexus made it there, the platform's otherwise. Which of the
collections it does not own a workspace uses is its offer "<W> access" (or, for every
workspace of an organization, "<O> access"): every one the caller may see unless it
closes it. A collection placed in the workspace is always its own: no closure hides it.

| Section | Effect | Actions | Resources |
|---|---|---|---|
| ``OfferVectorsDeny`` (parts ``OfferVectorsDeny2``...) | Deny | ``ListVectorCollections``, ``GetVectorCollection``, ``ListCollectionVectors``, ``SearchVectorCollection`` | ``${scope}/nexus:vector_collection/<name>``: a collection the workspace does not use |

A policy a container owns names only ``${scope}`` (``policy.check_owned_document``), and
IAM decides a collection on its platform name (``abi:nexus:vector_collection/<name>``):
the Deny records the choice, and Nexus applies it (``vectors/access.py`` reads the offer
of the workspace and of its organization, and leaves a closed collection out of every
listing, description, page and search). Pure: no IAM, no database.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any
from urllib.parse import unquote

from naas_abi.apps.nexus.apps.api.app.services.iam.names import SERVICE, scoped_resource
from naas_abi_core.services.iam.policy import MAX_PATTERNS
from naas_abi_core.services.vector_store.IVectorStorePort import COLLECTION_NAME

DENY_SID = "OfferVectorsDeny"
SIDS = (DENY_SID,)
DENY_SIDS = frozenset(SIDS)
# What a closed collection takes away: everything Nexus reads of it.
ACTIONS = (
    f"{SERVICE}:ListVectorCollections",
    f"{SERVICE}:GetVectorCollection",
    f"{SERVICE}:ListCollectionVectors",
    f"{SERVICE}:SearchVectorCollection",
)
# The ``Offer`` field: the collections closed, by name.
FIELDS = ("vectors_closed",)

_PREFIX = "${scope}/" + f"{SERVICE}:vector_collection/"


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


def statements(closed: Iterable[str]) -> list[dict[str, Any]]:
    """The Deny naming each closed collection, in parts past ``MAX_PATTERNS``."""
    resources = [closed_name(name) for name in sorted(set(closed))]
    return [
        {
            "sid": f"{DENY_SID}{start // MAX_PATTERNS + 1}" if start else DENY_SID,
            "effect": "Deny",
            "actions": list(ACTIONS),
            "resources": resources[start : start + MAX_PATTERNS],
        }
        for start in range(0, len(resources), MAX_PATTERNS)
    ]


def closed_of(resources: Iterable[str]) -> set[str]:
    """The collections a Deny of the section names."""
    return {name for r in resources if (name := name_of(r)) is not None}


__all__ = [
    "ACTIONS",
    "DENY_SID",
    "DENY_SIDS",
    "FIELDS",
    "SIDS",
    "closed_name",
    "closed_of",
    "name_of",
    "statements",
    "valid_name",
]
