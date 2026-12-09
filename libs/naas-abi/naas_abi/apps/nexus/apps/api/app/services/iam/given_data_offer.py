"""What each workspace used of the datasets and vector collections becomes given to it,
once (``given_data_v1``; #1935, ADR ``20261125_offer_gives_outside_resources``, "Datasets",
and ``20261202_vector_collections_in_workspaces``).

An earlier version opened every dataset namespace and every collection placed in no
workspace to every workspace at Nexus's level (a viewer grant on ``dataset/*`` and
``vector_collection/*``); a workspace's offer, or its organization's, could only close
some (``OfferDatasetsDeny``, ``OfferVectorsDeny``). The kernel (the dataset service, the
vector store) still decided every read as the user: what a workspace's people saw was what
both let them. A workspace now uses its own, the shared namespaces and what its offer
gives (``GivenDatasets``, ``GivenVectors``: Nexus's names and the kernel's). So that nothing
a workspace sees changes on the deploy, its offer gives what its people used then:

- **datasets**: every namespace of the catalog at that time that each member of the
  workspace reached at the kernel, less the namespaces the deployment shares (still
  shared), the workspace's own and another's (placed in a workspace, or declared by
  ``dataset_namespaces``), and those closed whole in the workspace or in its
  organization. Reached by every member, not by some: a namespace one person reached by a
  policy of their own is not given to the whole workspace (it is reported, ``partial``).
  Its closures of namespaces are dropped but for the shared ones (a namespace is closed by
  not giving it); its closures of single datasets are kept where the namespace is used;
- **vector collections**: the same, of the collections placed in no workspace. Its
  closures are dropped (not given).

An organization's closures stay: "<O> access" is the ceiling of its workspaces. Maps are
not moved: a workspace keeps every deployment item (``abi:nexus:<kind>/*``) until Settings
› Maps › Access names some. A workspace with no access policy yet waits for a start where
it has one. Recorded in ``iam_migrations`` once nothing failed or waits; nothing is written
while the catalog cannot be listed. As ``api`` (the catalog as ``engine``).
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.iam import given_datasets, offer_moves
from naas_abi.apps.nexus.apps.api.app.services.iam.names import (
    is_workspace_container,
    org_container,
    org_of,
    workspace_of,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import (
    Offer,
    offer_of,
    with_offer,
)
from naas_abi_core.engine.call_context import as_service_account
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

logger = logging.getLogger(__name__)

MIGRATION_NAME = "given_data_v1"
# Then the closures that say nothing go, once every workspace is given what it used.
TIDY_NAME = "given_data_v1_tidy"


@dataclass(frozen=True)
class Catalog:
    """The deployment's data at the move: dataset namespaces (as the kernel spells them),
    whose each one is (``{namespace: (kind, id)}``, owned ones only), the shared ones (in
    lower case), and the vector collections placed in no workspace."""

    namespaces: tuple[str, ...] = ()
    owned: Mapping[str, tuple[str, str]] = field(default_factory=dict)
    shared: frozenset[str] = frozenset()
    collections: tuple[str, ...] = ()


def _whole(entries: Iterable[str]) -> set[str]:
    return {e.lower() for e in entries if given_datasets.split_entry(e)[1] is None}


@dataclass(frozen=True)
class Reach:
    """What every member of a workspace reached at the kernel: dataset namespaces (as
    spelled) and collections; and what only some did (reported, not given)."""

    namespaces: frozenset[str] = frozenset()
    collections: frozenset[str] = frozenset()
    partial: frozenset[str] = frozenset()


def offer_after(
    held: Offer, above: Offer | None, catalog: Catalog, reach: Reach | None = None
) -> Offer:
    """``held`` (a workspace's offer) with what it used given; its closures kept (``tidied``
    drops those that then say nothing, once every workspace is given what it used: a pass
    retried after a failure must still see them). ``above``: its organization's offer
    (None: none). ``reach``: what its people reached at the kernel (None: everything)."""
    above = above or Offer()
    closed_whole = _whole(held.datasets_closed) | _whole(above.datasets_closed)
    given = set(held.datasets)
    given_keys = {given_datasets.split_entry(e)[0].lower() for e in given}
    for namespace in catalog.namespaces:
        key = namespace.lower()
        if reach is not None and namespace not in reach.namespaces:
            continue
        if (
            key in catalog.shared
            or namespace in catalog.owned
            or key in closed_whole
            or key in given_keys
        ):
            continue
        given.add(namespace)
        given_keys.add(key)
    vectors_closed = set(held.vectors_closed) | set(above.vectors_closed)
    vectors = set(held.vectors) | {
        c
        for c in catalog.collections
        if c not in vectors_closed and (reach is None or c in reach.collections)
    }
    return replace(held, datasets=frozenset(given), vectors=frozenset(vectors))


def tidied(held: Offer, shared: frozenset[str]) -> Offer:
    """``held`` without the closures that say nothing once it gives what it uses: a
    namespace's but a shared one's (one not given is not used), a dataset's whose
    namespace is neither given nor shared, a collection's not given. Never opens anything."""
    used = {given_datasets.split_entry(e)[0].lower() for e in held.datasets} | set(shared)
    closed: set[str] = set()
    for entry in held.datasets_closed:
        namespace, name = given_datasets.split_entry(entry)
        if name is None:
            if namespace.lower() in shared:
                closed.add(entry)
        elif namespace.lower() in used:
            closed.add(entry)
    return replace(
        held,
        datasets_closed=frozenset(closed),
        vectors_closed=frozenset(c for c in held.vectors_closed if c in held.vectors),
    )


@dataclass(frozen=True)
class Move:
    """One workspace: its container, its "<W> access", its organization's "<O> access"."""

    workspace: str
    container: str | None
    policy_id: str | None
    org_policy_id: str | None = None
    # Its members' Nexus ids: whose reach is read.
    members: tuple[str, ...] = ()


@dataclass
class Report:
    # Workspaces whose "<W> access" now gives what they used.
    written: list[str] = field(default_factory=list)
    # Workspaces whose offer gave it already.
    kept: list[str] = field(default_factory=list)
    # Workspaces with no access policy yet (the next start).
    waiting: list[str] = field(default_factory=list)
    # What each workspace written is given: namespaces and collections, counted.
    given: dict[str, dict[str, int]] = field(default_factory=dict)
    # Namespaces and collections some members reached and others not: not given.
    partial: dict[str, list[str]] = field(default_factory=dict)
    failed: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "written": sorted(self.written),
            "kept": len(self.kept),
            "waiting": sorted(self.waiting),
            "given": dict(sorted(self.given.items())),
            "partial": dict(sorted(self.partial.items())),
            "failed": dict(sorted(self.failed.items())),
        }


ReachOf = Callable[[Sequence[str]], Reach]


def apply(
    iam: Any, moves: Sequence[Move], catalog: Catalog, reach_of: ReachOf | None = None
) -> Report:
    """Write each workspace's given datasets and collections into its "<W> access", its
    other sections and statements kept. ``reach_of``: what members reached at the kernel
    (None: everything). As ``api``. Idempotent: a second pass writes nothing (its closures
    are kept: ``tidy`` drops them once every workspace is done)."""
    report = Report()
    with as_service_account("api"):
        above_of: dict[str, Offer | None] = {}
        for move in moves:
            try:
                if move.policy_id is None or move.container is None:
                    report.waiting.append(move.workspace)
                    continue
                above = None
                if move.org_policy_id is not None:
                    if move.org_policy_id not in above_of:
                        above_of[move.org_policy_id] = offer_of(
                            iam.get_policy(move.org_policy_id).document
                        )
                    above = above_of[move.org_policy_id]
                reach = reach_of(move.members) if reach_of is not None else None
                if reach is not None and reach.partial:
                    report.partial[move.workspace] = sorted(reach.partial)
                policy = iam.get_policy(move.policy_id)
                held = offer_of(policy.document)
                wanted = offer_after(held, above, catalog, reach)
                if wanted == held:
                    report.kept.append(move.workspace)
                    continue
                iam.update_policy(
                    policy.id,
                    expected_revision=policy.revision,
                    document=with_offer(policy.document, wanted),
                )
                report.written.append(move.workspace)
                report.given[move.workspace] = {
                    "datasets": len(wanted.datasets),
                    "vectors": len(wanted.vectors),
                }
            except Exception as exc:  # noqa: BLE001 - reported, retried at the next start
                report.failed[move.workspace] = str(exc)
    return report


def tidy(iam: Any, moves: Sequence[Move], shared: frozenset[str]) -> Report:
    """Drop the closures that say nothing from each workspace's "<W> access" (``tidied``).
    As ``api``. Idempotent."""
    report = Report()
    with as_service_account("api"):
        for move in moves:
            try:
                if move.policy_id is None:
                    continue
                policy = iam.get_policy(move.policy_id)
                held = offer_of(policy.document)
                wanted = tidied(held, shared)
                if wanted == held:
                    report.kept.append(move.workspace)
                    continue
                iam.update_policy(
                    policy.id,
                    expected_revision=policy.revision,
                    document=with_offer(policy.document, wanted),
                )
                report.written.append(move.workspace)
            except Exception as exc:  # noqa: BLE001 - reported, retried at the next start
                report.failed[move.workspace] = str(exc)
    return report


# -- what Nexus records, what the engine holds -------------------------------------------


async def moves_of(db: AsyncSession) -> list[Move]:
    """Each workspace Nexus records, with its access policy (None: none yet) and its
    organization's."""
    policies = await offer_moves.access_policies(db)
    recorded = {
        workspace: (container, policy_id)
        for container, policy_id in policies.items()
        if is_workspace_container(container) and (workspace := workspace_of(container))
    }
    rows = (await db.execute(text("SELECT id FROM workspaces ORDER BY id"))).all()
    members: dict[str, list[str]] = {}
    for workspace, user in (
        await db.execute(
            text("SELECT workspace_id, user_id FROM workspace_members ORDER BY user_id")
        )
    ).all():
        members.setdefault(str(workspace), []).append(str(user))
    moves: list[Move] = []
    for (row,) in rows:
        container, policy_id = recorded.get(str(row), (None, None))
        org = org_of(container) if container else None
        moves.append(
            Move(
                str(row),
                container,
                policy_id,
                policies.get(org_container(org)) if org else None,
                tuple(members.get(str(row), ())),
            )
        )
    return moves


def kernel_reach(
    list_datasets: Callable[[], Iterable[Any]] | None,
    list_collections: Callable[[], Iterable[str]] | None,
) -> ReachOf:
    """What members reach at the kernel, each listing as themselves (Nexus's ``api`` on
    their behalf, as the routes call): the dataset namespaces and collections every one
    of them lists, and what only some list. A member whose listing fails is left out; no
    member reaches nothing."""
    from naas_abi_core.engine.call_context import CallContext, Principal, service_account
    from naas_abi_core.engine.call_context import use_call_context as within

    seen: dict[str, tuple[frozenset[str], frozenset[str]] | None] = {}

    def of(user: str) -> tuple[frozenset[str], frozenset[str]] | None:
        if user not in seen:
            context = CallContext(
                principal=service_account("api"),
                on_behalf_of=Principal(id=user, kind="user"),
            )
            try:
                with within(context):
                    namespaces = frozenset(
                        item.namespace for item in (list_datasets() if list_datasets else ())
                    )
                    collections = frozenset(list_collections() if list_collections else ())
                seen[user] = (namespaces, collections)
            except Exception:  # noqa: BLE001 - this member left out, the others decide
                logger.warning("Given data: %s could not be listed as", user, exc_info=True)
                seen[user] = None
        return seen[user]

    def reach(members: Sequence[str]) -> Reach:
        found = [r for user in members if (r := of(user)) is not None]
        if not found:
            return Reach()
        every_ns = frozenset.intersection(*(ns for ns, _c in found))
        every_c = frozenset.intersection(*(c for _ns, c in found))
        some = frozenset.union(*(ns for ns, _c in found)) | frozenset.union(
            *(c for _ns, c in found)
        )
        return Reach(every_ns, every_c, some - every_ns - every_c)

    return reach


async def engine_catalog() -> Catalog:
    """The engine's datasets and vector collections, as ``engine`` (every one), with
    whose each namespace is and where each collection is placed."""
    from naas_abi import ABIModule
    from naas_abi.apps.nexus.apps.api.app.services.datasets import access as datasets_access
    from naas_abi.apps.nexus.apps.api.app.services.datasets.service import DatasetsService
    from naas_abi.apps.nexus.apps.api.app.services.vectors import access as vectors_access
    from naas_abi.apps.nexus.apps.api.app.services.vectors.service import VectorsService

    services = ABIModule.get_instance().engine.services

    def listed() -> tuple[list[str], list[str]]:
        with as_service_account("engine"):
            namespaces: list[str] = []
            if services.dataset_available():
                items = DatasetsService(services.dataset).list()
                namespaces = sorted({item.namespace for item in items})
            names: list[str] = []
            if services.vector_store_available():
                names = list(VectorsService(services.vector_store).names())
            return namespaces, names

    namespaces, names = await run_in_threadpool(listed)
    owners = await datasets_access.owners_of(namespaces)
    placed = await vectors_access.placements_of(names) if names else {}
    return Catalog(
        namespaces=tuple(namespaces),
        owned={ns: (o.kind, o.id) for ns, o in owners.items() if o is not None},
        shared=datasets_access.shared_namespaces(),
        collections=tuple(n for n in names if placed.get(n) is None),
    )


def engine_reach() -> ReachOf:
    """``kernel_reach`` over the engine's dataset service and vector store."""
    from naas_abi import ABIModule
    from naas_abi.apps.nexus.apps.api.app.services.vectors.service import VectorsService

    services = ABIModule.get_instance().engine.services
    datasets = services.dataset if services.dataset_available() else None
    vectors = services.vector_store if services.vector_store_available() else None
    return kernel_reach(
        (lambda: datasets.list()) if datasets is not None else None,
        (lambda: VectorsService(vectors).names()) if vectors is not None else None,
    )


CatalogOf = Callable[[], Awaitable[Catalog]]


async def migrate(
    db: AsyncSession,
    iam: Any,
    *,
    catalog_of: CatalogOf | None = None,
    reach_of: Callable[[], ReachOf] | None = None,
) -> Report | None:
    """Once: what each workspace's people used of the datasets and collections, given;
    then, once that is recorded, the closures that say nothing dropped (``TIDY_NAME``).
    None when both are recorded. ``catalog_of`` and ``reach_of``: the engine's by
    default."""
    if await offer_moves.recorded(db, MIGRATION_NAME):
        return await _tidy(db, iam)
    try:
        catalog = await (catalog_of or engine_catalog)()
        reach = (reach_of or engine_reach)()
    except Exception as exc:  # noqa: BLE001 - nothing written, retried at the next start
        logger.warning("Given data: the catalog could not be listed (next start): %s", exc)
        return Report(failed={"catalog": str(exc)})
    moves = await moves_of(db)
    report = await run_in_threadpool(lambda: apply(iam, moves, catalog, reach))
    if report.written:
        from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ

        AUTHZ.forget_offers()
    if report.failed or report.waiting:
        logger.warning(
            "Given data: not recorded yet (next start): failed %s, waiting %s",
            report.failed,
            report.waiting,
        )
        return report
    await offer_moves.record(db, MIGRATION_NAME, report.to_dict())
    logger.info("Given data in the offer: %s", report.to_dict())
    await _tidy(db, iam)
    return report


async def _tidy(db: AsyncSession, iam: Any) -> Report | None:
    from naas_abi.apps.nexus.apps.api.app.services.datasets import access as datasets_access

    if await offer_moves.recorded(db, TIDY_NAME):
        return None
    moves = await moves_of(db)
    shared = datasets_access.shared_namespaces()
    report = await run_in_threadpool(lambda: tidy(iam, moves, shared))
    if report.written:
        from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ

        AUTHZ.forget_offers()
    if report.failed:
        logger.warning("Given data: closures not tidied yet (next start): %s", report.failed)
        return report
    await offer_moves.record(db, TIDY_NAME, report.to_dict())
    return report


__all__ = [
    "MIGRATION_NAME",
    "TIDY_NAME",
    "Catalog",
    "Move",
    "Reach",
    "Report",
    "apply",
    "engine_catalog",
    "engine_reach",
    "kernel_reach",
    "migrate",
    "moves_of",
    "offer_after",
    "tidied",
    "tidy",
]
