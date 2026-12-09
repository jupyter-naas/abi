"""Which vector collections a workspace shows, decided as the routes decide it.

A collection is ``vector_collection/<name>`` (platform-wide, ``iam/catalog/vectors.py``);
the workspace a call names carries the ``vectors`` feature and the caller's membership.
In workspace W (ADR ``20261202_vector_collections_in_workspaces``):

* a collection placed in W (a conversation's file index, one created from W) is W's:
  always shown, whatever W's offer says, and decided in W on ``vector_collection/-`` (the
  workspace's own: its feature, the caller's membership and level);
* a collection placed in another workspace is that workspace's: never shown in W, even
  to whom is a member of both;
* any other (the platform's, an organization's) is shown when W's offer "<W> access"
  gives it (``GivenVectors``, #1935) and neither W's offer nor its organization's "<O>
  access" closes it (``OfferVectorsDeny``, ``iam/given_vectors.py``); IAM then decides it
  on its platform name (the given statement, held by W's people while they belong to W).

IAM decides collections on their platform names whatever the workspace a request names, so
Nexus keeps W to its own part here, before IAM is asked; the kernel then decides every
call as the caller.

A change from a workspace (``CreateVectorCollection``, ``DeleteCollectionVectors``) is
the workspace's owners' and admins' (``vector_collection_write``, admin); deleting a collection
is the platform admin's (``DeleteVectorCollection``).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.iam import given_vectors, runtime
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ, AuthzDenied
from naas_abi.apps.nexus.apps.api.app.services.iam.catalog.vectors import OWN
from naas_abi.apps.nexus.apps.api.app.services.iam.names import (
    nexus_resource,
    org_container,
    org_of,
    workspace_of,
)
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam.names import encode_id
from naas_abi_core.services.vector_store.iam_catalog import SERVICE as VECTOR_STORE
from starlette.concurrency import run_in_threadpool

NOT_OFFERED = "This collection is not offered in this workspace"
WRITE_REFUSED = "Only workspace owners and admins can change collections"
DELETE_REFUSED = "Only a platform admin can delete a collection"
READ_ONLY = "This collection is read-only in this workspace"


async def _offers_of(workspace_id: str) -> list[Any]:
    """The offers that bound the workspace: its own "<W> access", then its organization's
    "<O> access" (None where one is no allow-list yet)."""
    container = await AUTHZ.container_of(workspace_id)
    if container is None:
        return []
    org = org_of(container)
    wheres = [container, *([org_container(org)] if org else [])]
    return [await AUTHZ.offer_of(where) for where in wheres]


async def closed_collections(workspace_id: str) -> frozenset[str]:
    """The collections the workspace does not use: closed in its offer or its organization's."""
    closed: set[str] = set()
    for offer in await _offers_of(workspace_id):
        if offer is not None:
            closed.update(offer.vectors_closed)
    return frozenset(closed)


async def given_collections(workspace_id: str) -> frozenset[str]:
    """The collections the workspace's own offer gives (``GivenVectors``). An
    organization's offer gives nothing to a workspace: its given statements are its own
    people's."""
    offers = await _offers_of(workspace_id)
    own = offers[0] if offers else None
    return frozenset(own.vectors) if own is not None else frozenset()


def _placements(names: Iterable[str]) -> dict[str, str | None]:
    """The workspace each collection is placed in; None for the platform or an organization.

    One read of the vector store's placements, as ``api`` (``placements.py`` does the
    same): a collection's own key is exact (``<name>``), whoever placed it (the kernel's
    create, or Nexus for a conversation's index)."""
    with as_service_account("api"):
        held = {p.id_key: p.container for p in runtime.iam().list_placements(VECTOR_STORE)}
    found: dict[str, str | None] = {}
    for name in names:
        container = held.get(encode_id([name], "path"))
        found[name] = workspace_of(container) if container is not None else None
    return found


async def placements_of(names: Iterable[str]) -> dict[str, str | None]:
    return await run_in_threadpool(_placements, list(names))


@dataclass(frozen=True)
class Scope:
    """What workspace ``workspace_id`` shows: its own collections, and those placed in no
    workspace that its offer gives and does not close."""

    workspace_id: str
    closed: frozenset[str]
    placements: dict[str, str | None]
    given: frozenset[str] = frozenset()

    def placed_in(self, name: str) -> str | None:
        return self.placements.get(name)

    def own(self, name: str) -> bool:
        return self.placements.get(name) == self.workspace_id

    def hides(self, name: str) -> bool:
        placed = self.placements.get(name)
        if placed == self.workspace_id:
            return False
        if placed is not None:
            return True
        return name not in self.given or name in self.closed


async def scope_of(workspace_id: str, names: Iterable[str]) -> Scope:
    wanted = list(dict.fromkeys(names))
    return Scope(
        workspace_id=workspace_id,
        closed=await closed_collections(workspace_id),
        placements=await placements_of(wanted),
        given=await given_collections(workspace_id),
    )


async def visible(
    names: Iterable[str], *, user: Any, workspace_id: str
) -> list[tuple[str, str | None]]:
    """The collections (and the workspace each is placed in) the user may list in the
    workspace: shown there (``Scope.hides``) and allowed ``ListVectorCollections``, on the
    workspace's own (``vector_collection/-``) for its own, on its name for a given one."""
    scope = await scope_of(workspace_id, names)
    shown = [name for name in scope.placements if not scope.hides(name)]
    own = [name for name in shown if scope.own(name)]
    if own and not await AUTHZ.allowed(
        "ListVectorCollections", user=user, workspace=workspace_id, id=OWN
    ):
        own = []
    kept = set(own) | set(
        await AUTHZ.filter(
            "ListVectorCollections",
            [name for name in shown if not scope.own(name)],
            user=user,
            resource_of=lambda name: nexus_resource("vector_collection", id=name),
        )
    )
    return [(name, scope.placed_in(name)) for name in shown if name in kept]


async def require_shown(
    name: str, *, workspace_id: str, action: str | None = None, user: Any = None
) -> str | None:
    """``AuthzDenied`` (403) unless the workspace shows the collection, and, with
    ``action``, unless the user may do it there (on ``vector_collection/-`` for the
    workspace's own, on its name for a given one); the workspace it is placed in
    otherwise."""
    if not given_vectors.valid_name(name):
        # What the kernel says of it, before any decision on it.
        raise AuthzDenied(400, detail=f"{name!r} is not a collection name")
    scope = await scope_of(workspace_id, [name])
    if scope.hides(name):
        raise AuthzDenied(403, detail=NOT_OFFERED)
    if action is not None:
        await AUTHZ.require(
            action, user=user, workspace=workspace_id, id=OWN if scope.own(name) else name
        )
    return scope.placed_in(name)


__all__ = [
    "DELETE_REFUSED",
    "NOT_OFFERED",
    "READ_ONLY",
    "WRITE_REFUSED",
    "Scope",
    "closed_collections",
    "given_collections",
    "placements_of",
    "require_shown",
    "scope_of",
    "visible",
]
