"""Who a new resource (a graph; an ontology next) is given to when it is made: the
"Access" section of a create form (ADR ``20261202_graph_shared_with_organization``).

- **The creating workspace** always holds it: the resource is placed there, so it is
  never a target to choose, and naming it is a no-op.
- **Another workspace**, to read or to write, where the caller administers what it is
  given of that kind (``UpdateResourceAccess`` on ``<W>/nexus:resource_access/<kind>``,
  the right Settings › Graphs and Settings › Ontologies ask).
- **The organization** of the creating workspace, to read: every workspace of it, the
  ones made later too. Its admins' (``UpdateOrganization``).

The client's list is never trusted: each target is decided here, on the server, before
anything is made (``authorize_targets``). What the form offers (``offered_targets``) is
the same decision, asked ahead. Writing the grants is the resource's own (for a graph,
``services/graph/sharing.py``), as the caller, so IAM's "grant only what you hold" applies
on top.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ
from naas_abi.apps.nexus.apps.api.app.services.iam.names import org_of

TargetKind = Literal["workspace", "organization"]
Level = Literal["read", "write"]
# What a resource kind is given as (``nexus:resource_access/<kind>``).
ResourceKind = Literal["graphs", "ontologies"]

_RANK = {"read": 0, "write": 1}


@dataclass(frozen=True)
class AccessTarget:
    """One workspace or the organization a new resource is given to, and how."""

    kind: TargetKind
    id: str
    access: Level = "read"


@dataclass(frozen=True)
class Candidate:
    """A workspace the caller may see, as the form names it."""

    id: str
    name: str
    organization_id: str | None = None
    organization_name: str | None = None


class AccessTargetError(Exception):
    """A target the new resource cannot be given to."""


class AccessTargetInvalidError(AccessTargetError, ValueError):
    """A target that is not one: an organization other than the creating workspace's,
    an organization given to write, a workspace in no organization naming one (422)."""


class AccessTargetRefusedError(AccessTargetError):
    """A target the caller may not give to: a workspace they do not administer, an
    organization they are not an admin of (403)."""


async def organization_of(workspace_id: str) -> str | None:
    """The organization of the workspace, as IAM registered it (None: in none)."""
    container = await AUTHZ.container_of(workspace_id)
    return org_of(container) if container else None


async def may_give_to_workspace(user: Any, workspace_id: str, kind: ResourceKind) -> bool:
    """Whether ``user`` administers what ``workspace_id`` is given of ``kind``."""
    return await AUTHZ.allowed("UpdateResourceAccess", user=user, workspace=workspace_id, id=kind)


async def may_give_to_organization(user: Any, org_id: str) -> bool:
    """Whether ``user`` is an admin of the organization ``org_id``."""
    return await AUTHZ.allowed("UpdateOrganization", user=user, org=org_id)


def merged(targets: Iterable[AccessTarget]) -> list[AccessTarget]:
    """``targets`` once each (by kind and id), the wider access kept, in their order."""
    found: dict[tuple[str, str], AccessTarget] = {}
    for target in targets:
        key = (target.kind, target.id)
        held = found.get(key)
        if held is None or _RANK[target.access] > _RANK[held.access]:
            found[key] = target
    return list(found.values())


async def authorize_targets(
    user: Any,
    workspace_id: str,
    kind: ResourceKind,
    targets: Sequence[AccessTarget],
) -> list[AccessTarget]:
    """The targets a resource made in ``workspace_id`` is given to, each decided for
    ``user``: the creating workspace left out (it holds the resource), duplicates merged.

    Raises ``AccessTargetInvalidError`` for a target that is not one and
    ``AccessTargetRefusedError`` for one the caller may not give to; nothing is made
    then."""
    wanted = [t for t in merged(targets) if not (t.kind == "workspace" and t.id == workspace_id)]
    if not wanted:
        return []
    organization = await organization_of(workspace_id)
    refused: list[str] = []
    for target in wanted:
        if target.kind == "organization":
            if organization is None or target.id != organization:
                raise AccessTargetInvalidError(
                    "A new resource is given to its own workspace's organization only."
                )
            if target.access != "read":
                raise AccessTargetInvalidError(
                    "The organization is given read access: its workspaces read it."
                )
            if not await may_give_to_organization(user, target.id):
                refused.append("the organization (its admins share with it)")
        elif not await may_give_to_workspace(user, target.id, kind):
            refused.append(f"workspace {target.id} (its admins give it access)")
    if refused:
        raise AccessTargetRefusedError(f"You may not give access to {', '.join(refused)}.")
    return wanted


async def offered_targets(
    user: Any,
    workspace_id: str,
    kind: ResourceKind,
    candidates: Sequence[Candidate],
) -> dict[str, Any]:
    """What a create form's Access section offers ``user`` in ``workspace_id``: the
    creating workspace (always, locked), the other ``candidates`` they administer for
    ``kind``, and the organization when they are one of its admins. The same decisions
    ``authorize_targets`` makes."""
    organization = await organization_of(workspace_id)
    own = next((c for c in candidates if c.id == workspace_id), None)
    others = [c for c in candidates if c.id != workspace_id]
    allowed = await asyncio.gather(*(may_give_to_workspace(user, c.id, kind) for c in others))
    org_admin = organization is not None and await may_give_to_organization(user, organization)
    org_name = next(
        (c.organization_name for c in candidates if c.organization_id == organization), None
    )
    return {
        "workspace": {"id": workspace_id, "name": own.name if own else workspace_id},
        "workspaces": [
            {
                "id": c.id,
                "name": c.name,
                "organization_id": c.organization_id,
                "organization_name": c.organization_name,
            }
            for c, ok in zip(others, allowed, strict=True)
            if ok
        ],
        "organization": (
            {"id": organization, "name": org_name or organization} if org_admin else None
        ),
    }


__all__ = [
    "AccessTarget",
    "AccessTargetError",
    "AccessTargetInvalidError",
    "AccessTargetRefusedError",
    "Candidate",
    "authorize_targets",
    "merged",
    "offered_targets",
    "organization_of",
]
