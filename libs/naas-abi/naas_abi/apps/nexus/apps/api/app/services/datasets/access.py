"""Who may reach which dataset, decided as the routes decide it, for every caller of
the datasets (the routes and the agents' tools).

A dataset is ``dataset/<namespace>/<name>`` and its namespace ``dataset/<namespace>``
(platform-wide, ``iam/catalog/datasets.py``); the workspace a call names carries the
``datasets`` feature and the caller's membership. A Deny on either name hides the
dataset: a listing leaves it out, and a query refuses SQL that reads it through any
namespace, not only the one it is sent to. The kernel reads a name as spelled or in
lower case (``DatasetService``), so both spellings are checked.

A namespace the workspace does not use, or one dataset of it (closed in its offer "<W>
access", or in its organization's "<O> access": ``OfferDatasetsDeny``,
``iam/given_datasets.py``) is hidden there the same way. IAM decides datasets on their platform names, so Nexus applies the
closure here, before IAM is asked.

A change from a workspace (``require_write``) needs all that, then the workspace's
own ``*DatasetTable`` action: its owners and admins alone.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any, TypeVar

from naas_abi.apps.nexus.apps.api.app.services.datasets.datasets__schema import (
    DatasetQueryError,
)
from naas_abi.apps.nexus.apps.api.app.services.iam import given_datasets
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ, AuthzDenied
from naas_abi.apps.nexus.apps.api.app.services.iam.names import (
    nexus_resource,
    org_container,
    org_of,
)
from naas_abi_core.services.dataset.DatasetPort import DatasetRequestRefused
from naas_abi_core.services.dataset.sql_references import referenced_datasets

_T = TypeVar("_T")


def referenced(sql: str, namespace: str) -> list[tuple[str, str]]:
    """The ``(namespace, name)`` datasets ``sql`` reads, unqualified names in
    ``namespace``. SQL whose datasets cannot be named is refused."""
    try:
        return referenced_datasets(sql, namespace)
    except DatasetRequestRefused as exc:
        raise DatasetQueryError(str(exc)) from exc


NOT_OFFERED = "This dataset namespace is not offered in this workspace"


async def _offers_of(workspace_id: str) -> list[Any]:
    """The offers that bound the workspace: its own "<W> access", then its organization's
    "<O> access" (None where one is no allow-list yet)."""
    container = await AUTHZ.container_of(workspace_id)
    if container is None:
        return []
    org = org_of(container)
    wheres = [container, *([org_container(org)] if org else [])]
    return [await AUTHZ.offer_of(where) for where in wheres]


@dataclass(frozen=True)
class Closed:
    """What a workspace does not use, in lower case (as the kernel reads names too):
    whole namespaces, and single datasets ``(namespace, name)`` of the others."""

    namespaces: frozenset[str]
    datasets: frozenset[tuple[str, str]]

    def hides(self, namespace: str, name: str | None = None) -> bool:
        """Whether ``namespace`` (or its dataset ``name``) is closed."""
        if namespace.lower() in self.namespaces:
            return True
        return name is not None and (namespace.lower(), name.lower()) in self.datasets


async def closed_datasets(workspace_id: str) -> Closed:
    """What the workspace does not use: closed in its offer or in its organization's."""
    namespaces: set[str] = set()
    datasets: set[tuple[str, str]] = set()
    for offer in await _offers_of(workspace_id):
        if offer is None:
            continue
        for entry in offer.datasets_closed:
            namespace, name = given_datasets.split_entry(entry)
            if name is None:
                namespaces.add(namespace.lower())
            else:
                datasets.add((namespace.lower(), name.lower()))
    return Closed(frozenset(namespaces), frozenset(datasets))


async def closed_namespaces(workspace_id: str) -> frozenset[str]:
    """The namespaces the workspace does not use at all, in lower case."""
    return (await closed_datasets(workspace_id)).namespaces


async def require_datasets(
    action: str,
    datasets: Sequence[tuple[str, str]],
    *,
    user: Any,
    workspace_id: str,
    namespaces: Iterable[str] = (),
) -> None:
    """``action`` on each dataset and on each one's namespace (and on ``namespaces``),
    in ``workspace_id``, under every spelling the kernel may read them by:
    ``AuthzDenied`` for the first refused."""
    spelled = list(dict.fromkeys(_spellings(datasets)))
    names = list(
        dict.fromkeys(
            [*(s for ns in namespaces for s in (ns, ns.lower())), *(ns for ns, _ in spelled)]
        )
    )
    closed = await closed_datasets(workspace_id)
    if any(closed.hides(ns) for ns in names) or any(closed.hides(ns, n) for ns, n in spelled):
        raise AuthzDenied(403, detail=NOT_OFFERED)
    for namespace in names:
        await AUTHZ.require(action, user=user, workspace=workspace_id, id=namespace)
    for namespace, name in spelled:
        await AUTHZ.require(action, user=user, workspace=workspace_id, id=[namespace, name])


def _spellings(datasets: Sequence[tuple[str, str]]) -> list[tuple[str, str]]:
    """Each ``(namespace, name)`` as the kernel may read it: as spelled and in lower
    case, each part."""
    return [
        (ns, n)
        for namespace, name in datasets
        for ns in (namespace, namespace.lower())
        for n in (name, name.lower())
    ]


async def require_query(user: Any, workspace_id: str, sql: str, namespace: str) -> None:
    """``QueryDataset`` on the namespace a query is sent to and on every dataset, and
    its namespace, that its SQL reads."""
    await require_datasets(
        "QueryDataset",
        referenced(sql, namespace),
        user=user,
        workspace_id=workspace_id,
        namespaces=(namespace,),
    )


WRITE_REFUSED = "Only workspace owners and admins can change tables"


async def require_write(
    action: str, namespace: str, name: str, *, user: Any, workspace_id: str
) -> None:
    """``action`` (``CreateDatasetTable``, ``WriteDatasetTable``,
    ``DropDatasetTable``) on ``namespace.name`` from ``workspace_id``: a table
    the workspace reads (``GetDataset``: not closed in its offer, no Deny on it or
    its namespace), and the caller one of the workspace's owners or admins. The
    kernel then decides the write itself: a namespace the deployment shares stays
    read-only (``PermissionDeniedError``)."""
    await require_datasets("GetDataset", [(namespace, name)], user=user, workspace_id=workspace_id)
    for ns, n in dict.fromkeys(_spellings([(namespace, name)])):
        await AUTHZ.require(
            action, user=user, workspace=workspace_id, id=[ns, n], denied=WRITE_REFUSED
        )


async def visible(items: Iterable[_T], *, user: Any, workspace_id: str | None = None) -> list[_T]:
    """The datasets (``.namespace``, ``.name``) the user may list, and whose
    namespace they may list; in ``workspace_id``, none of a namespace it does not use."""
    if workspace_id is not None:
        closed = await closed_datasets(workspace_id)
        items = [item for item in items if not closed.hides(item.namespace, item.name)]
    kept = await AUTHZ.filter(
        "ListDatasets",
        items,
        user=user,
        resource_of=lambda item: nexus_resource("dataset", id=[item.namespace, item.name]),
    )
    namespaces = sorted({item.namespace for item in kept})
    allowed = set(
        await AUTHZ.filter(
            "ListDatasets",
            namespaces,
            user=user,
            resource_of=lambda one: nexus_resource("dataset", id=one),
        )
    )
    return [item for item in kept if item.namespace in allowed]


__all__ = [
    "NOT_OFFERED",
    "WRITE_REFUSED",
    "Closed",
    "closed_datasets",
    "closed_namespaces",
    "referenced",
    "require_datasets",
    "require_query",
    "require_write",
    "visible",
]
