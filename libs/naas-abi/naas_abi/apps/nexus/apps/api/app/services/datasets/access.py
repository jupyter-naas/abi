"""Who may reach which dataset, decided as the routes decide it, for every caller of
the datasets (the routes and the agents' tools).

A dataset is ``dataset/<namespace>/<name>`` and its namespace ``dataset/<namespace>``
(platform-wide, ``iam/catalog/datasets.py``); the workspace a call names carries the
``datasets`` feature and the caller's membership. What workspace W uses (#1935, ADR
``20261125_offer_gives_outside_resources``, "Datasets"):

* its **own** namespaces (``datasets/owners.py``): placed in W, or declared W's; and a
  person's own namespaces, for that person. Always used, whatever W's offer closes, and
  decided in W on ``dataset/-`` (the workspace's own: its feature, the caller's
  membership and level);
* the namespaces the deployment **shares** (``shared_dataset_namespaces``);
* the namespaces, or single datasets, W's offer **gives** (``GivenDatasets``,
  ``iam/given_datasets.py``);

less what W's offer, or its organization's "<O> access", **closes** (``OfferDatasetsDeny``).
Nothing else: a namespace no one placed, declared, shared or gave is used nowhere.

A shared or given dataset is then decided by IAM on its platform names, the dataset's and
its namespace's: the platform grant of the shared ones, the given statements of W's offer
(held by W's people while they belong to W, within their level). IAM decides on platform
names whatever the workspace a request names, so this module keeps W to its own part
before IAM is asked. A Deny on either name hides the dataset: a listing leaves it out,
and a query refuses SQL that reads it through any namespace, not only the one it is sent
to. The kernel reads a name as spelled or in lower case (``DatasetService``), so every
spelling is checked.

A change from a workspace (``require_write``) needs all that (a new namespace aside: the
table creates it in W), then the workspace's own ``*DatasetTable`` action: its owners and
admins alone.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any, TypeVar

from naas_abi.apps.nexus.apps.api.app.services.datasets.datasets__schema import (
    DatasetQueryError,
)
from naas_abi.apps.nexus.apps.api.app.services.datasets.owners import (
    IamNamespaceOwners,
    NamespaceOwnersPort,
    Owner,
)
from naas_abi.apps.nexus.apps.api.app.services.iam import given_datasets
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ, AuthzDenied
from naas_abi.apps.nexus.apps.api.app.services.iam.catalog.datasets import OWN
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

# -- the deployment ----------------------------------------------------------------------

_owners: NamespaceOwnersPort | None = None


def owners() -> NamespaceOwnersPort:
    """Where each namespace lives and whose it is: IAM's placements and the deployment's
    templates."""
    global _owners
    if _owners is None:
        _owners = IamNamespaceOwners()
    return _owners


def shared_namespaces() -> frozenset[str]:
    """The namespaces the deployment shares with every workspace, in lower case."""
    from naas_abi.apps.nexus.apps.api.app.core.config import settings

    return frozenset(ns.lower() for ns in settings.shared_dataset_namespaces)


# -- the workspace's part ----------------------------------------------------------------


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


def _split(entries: Iterable[str]) -> Closed:
    return Closed(*given_datasets.split_entries(entries))


def _closed_in(offers: Sequence[Any]) -> Closed:
    return _split(e for offer in offers if offer is not None for e in offer.datasets_closed)


def _given_in(offers: Sequence[Any]) -> Closed:
    """What the workspace's own offer (the first) gives (``GivenDatasets``). An
    organization's offer gives nothing to a workspace: what "<O> access" gives is its own
    people's."""
    own = offers[0] if offers else None
    return _split(own.datasets if own is not None else ())


async def closed_datasets(workspace_id: str) -> Closed:
    """What the workspace does not use: closed in its offer or in its organization's."""
    return _closed_in(await _offers_of(workspace_id))


async def closed_namespaces(workspace_id: str) -> frozenset[str]:
    """The namespaces the workspace does not use at all, in lower case."""
    return (await closed_datasets(workspace_id)).namespaces


@dataclass(frozen=True)
class Scope:
    """What workspace ``workspace_id`` uses, for the user ``user_id``."""

    workspace_id: str
    user_id: str | None
    given: Closed
    closed: Closed
    shared: frozenset[str]
    owners: dict[str, Owner | None] = field(default_factory=dict)

    def own(self, namespace: str) -> bool:
        """Whether ``namespace`` (as spelled) is the workspace's own, or the user's."""
        owner = self.owners.get(namespace)
        return owner is not None and owner.is_of(self.workspace_id, self.user_id)

    def anothers(self, namespace: str) -> bool:
        """Whether ``namespace`` (as spelled) is another workspace's own, or another
        person's: never used here, whatever is shared or given."""
        owner = self.owners.get(namespace)
        return owner is not None and not owner.is_of(self.workspace_id, self.user_id)

    def uses(self, namespace: str, name: str | None = None) -> bool:
        """Whether the workspace uses ``namespace`` (some dataset of it, when ``name`` is
        None) or its dataset ``name``."""
        if self.own(namespace):
            return True
        if self.anothers(namespace) or self.closed.hides(namespace, name):
            return False
        key = namespace.lower()
        if key in self.shared or key in self.given.namespaces:
            return True
        if name is None:
            return any(ns == key for ns, _n in self.given.datasets)
        return (key, name.lower()) in self.given.datasets


async def scope_of(workspace_id: str, user: Any, namespaces: Iterable[str]) -> Scope:
    """The workspace's part for ``namespaces`` (each as spelled)."""
    offers = await _offers_of(workspace_id)
    return Scope(
        workspace_id=workspace_id,
        user_id=AUTHZ.user_id(user),
        given=_given_in(offers),
        closed=_closed_in(offers),
        shared=shared_namespaces(),
        owners=await owners_of(namespaces),
    )


# -- the checks --------------------------------------------------------------------------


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
    scope = await scope_of(workspace_id, user, names)
    # The kernel reads a namespace as spelled when it exists: the lower-case spelling of
    # one the workspace owns (placed in it, or declared its) is not read, so not checked.
    asked = {*namespaces, *(ns for ns, _ in datasets)}
    owned = {ns.lower() for ns in asked if scope.own(ns)}
    unread = {ns for ns in names if ns not in asked and ns.lower() in owned and not scope.own(ns)}
    names = [ns for ns in names if ns not in unread]
    spelled = [(ns, n) for ns, n in spelled if ns not in unread]
    if not all(scope.uses(ns) for ns in names) or not all(scope.uses(ns, n) for ns, n in spelled):
        raise AuthzDenied(403, detail=NOT_OFFERED)
    if any(scope.own(ns) for ns in names):
        await AUTHZ.require(action, user=user, workspace=workspace_id, id=OWN)
    for namespace in names:
        if not scope.own(namespace):
            await AUTHZ.require(action, user=user, workspace=workspace_id, id=namespace)
    for namespace, name in spelled:
        if not scope.own(namespace):
            await AUTHZ.require(action, user=user, workspace=workspace_id, id=[namespace, name])


def read_scope(workspace_container: str, namespace: str, name: str) -> tuple[dict[str, Any], ...]:
    """A key's limit to reading one dataset, for Nexus (what ``require_datasets`` asks for
    ``QueryDataset``) and for the kernel. Nexus asks about its workspace's own namespaces as
    one (``OWN``): what separates two datasets of one is the kernel's side here."""
    spelled = list(dict.fromkeys(_spellings([(namespace, name)])))
    asked = [OWN, *dict.fromkeys(ns for ns, _ in spelled), *(list(pair) for pair in spelled)]
    return (
        _allow(
            ["nexus:UseFeature"],
            [nexus_resource("feature", container=workspace_container, id="datasets")],
        ),
        _allow(["nexus:QueryDataset"], [nexus_resource("dataset", id=id) for id in asked]),
        _allow(
            ["dataset:Describe", "dataset:Query", "dataset:QueryStream"],
            # Wherever its namespace is placed: a workspace's container or the platform.
            [f"abi:*dataset:dataset/{namespace}/{name}"],
        ),
    )


def _allow(actions: list[str], resources: list[str]) -> dict[str, Any]:
    return {"effect": "Allow", "actions": actions, "resources": resources}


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
) -> str | None:
    """``action`` (``CreateDatasetTable``, ``WriteDatasetTable``,
    ``DropDatasetTable``) on ``namespace.name`` from ``workspace_id``: a table
    the workspace uses (``GetDataset``: its own, shared or given, not closed, no Deny on it
    or its namespace) or, for a create, a namespace that does not exist yet; and the
    caller one of the workspace's owners or admins. The kernel then decides the write
    itself: a namespace the deployment shares stays read-only (``PermissionDeniedError``).

    Returns the workspace's container when the call must run in it (a create in a new
    namespace, which the kernel then places in the workspace, or in one placed there
    already); None otherwise (the namespace lives elsewhere: the kernel refuses a create
    made in another container than its own)."""
    placed = (await owners().placements([namespace])).get(namespace)
    if action == "CreateDatasetTable" and placed is None:
        # A new namespace: the workspace's own once created, unless its offer (or its
        # organization's) closes the name, or the deployment keeps it for another (a
        # template naming another workspace or a person) or shares it: a placement wins
        # over a template, so creating it here would take it from its owner.
        declared = (await owners_of([namespace])).get(namespace)
        if (
            (declared is not None and not declared.is_of(workspace_id))
            or namespace.lower() in shared_namespaces()
            or (await closed_datasets(workspace_id)).hides(namespace)
        ):
            raise AuthzDenied(403, detail=NOT_OFFERED)
    else:
        await require_datasets(
            "GetDataset", [(namespace, name)], user=user, workspace_id=workspace_id
        )
    for ns, n in dict.fromkeys(_spellings([(namespace, name)])):
        await AUTHZ.require(
            action, user=user, workspace=workspace_id, id=[ns, n], denied=WRITE_REFUSED
        )
    container = await AUTHZ.container_of(workspace_id)
    if placed is None or (container is not None and placed == container):
        return container
    return None


async def visible(items: Iterable[_T], *, user: Any, workspace_id: str) -> list[_T]:
    """The datasets (``.namespace``, ``.name``) the workspace uses that the user may list,
    and whose namespace they may list; in the order given."""
    found: list[Any] = list(items)
    scope = await scope_of(workspace_id, user, (item.namespace for item in found))
    used = [item for item in found if scope.uses(item.namespace, item.name)]
    own = [item for item in used if scope.own(item.namespace)]
    others = [item for item in used if not scope.own(item.namespace)]
    if own and not await AUTHZ.allowed("ListDatasets", user=user, workspace=workspace_id, id=OWN):
        own = []
    kept = await AUTHZ.filter(
        "ListDatasets",
        others,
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
    keep = {id(item) for item in own} | {id(item) for item in kept if item.namespace in allowed}
    return [item for item in found if id(item) in keep]


async def owners_of(namespaces: Iterable[str]) -> dict[str, Owner | None]:
    """Each namespace's owner, as the checks read it."""
    wanted = list(dict.fromkeys(namespaces))
    return await owners().owners(wanted) if wanted else {}


__all__ = [
    "NOT_OFFERED",
    "WRITE_REFUSED",
    "Closed",
    "Scope",
    "closed_datasets",
    "closed_namespaces",
    "owners",
    "owners_of",
    "referenced",
    "require_datasets",
    "require_query",
    "require_write",
    "scope_of",
    "shared_namespaces",
    "visible",
]
