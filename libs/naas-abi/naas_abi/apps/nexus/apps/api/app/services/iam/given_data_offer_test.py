"""What each workspace's people used of the datasets and collections becomes given to it
(``given_data_v1``, #1935), so that nothing they see changes on the deploy: what every
member reached at the kernel, less what is shared, owned or closed; the closures that then
say nothing dropped.

A real IAM (``NexusIam``) with workspaces made as Nexus makes them, memberships through
``MEMBERSHIPS``, a kernel ``DatasetService`` over DuckLake wired to it, the real
``datasets/access`` checks, and a SQLite database for the rows and the recorded move."""

from __future__ import annotations

import json
from dataclasses import replace
from types import SimpleNamespace

import pytest
import pytest_asyncio
from naas_abi.apps.nexus.apps.api.app import models  # noqa: F401 - its tables in nexus_db
from naas_abi.apps.nexus.apps.api.app.models import (
    OrganizationModel,
    UserModel,
    WorkspaceMemberModel,
    WorkspaceModel,
)
from naas_abi.apps.nexus.apps.api.app.services.datasets import access
from naas_abi.apps.nexus.apps.api.app.services.iam import given_data_offer
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ
from naas_abi.apps.nexus.apps.api.app.services.iam.bootstrap import shared_repo_grants
from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import (
    CONTAINER_DEFAULTS,
    SqlDefaultsStore,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.given_data_offer import (
    Catalog,
    Move,
    Reach,
    kernel_reach,
    offer_after,
    tidied,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import MEMBERSHIPS
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import (
    Offer,
    offer_of,
    with_offer,
)
from naas_abi_core.engine.call_context import as_service_account, use_call_context
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.services.dataset.adapters.secondary.DatasetSecondaryAdapterDuckLake import (
    DatasetSecondaryAdapterDuckLake,
)
from naas_abi_core.services.dataset.DatasetPort import ColumnSpec, DatasetSpec
from naas_abi_core.services.dataset.DatasetService import DatasetService
from naas_abi_core.services.iam import roles
from naas_abi_core.services.iam.names import resource_name
from sqlalchemy import text

OFFER = Offer.of(features=["datasets", "vectors"])

# -- what each workspace's offer becomes ------------------------------------------------

CATALOG = Catalog(
    namespaces=("sales", "hr", "ops", "ref", "lab", "theirs"),
    owned={"lab": ("workspace", "ws-1"), "theirs": ("workspace", "ws-2")},
    shared=frozenset({"ref"}),
    collections=("docs", "old"),
)


def test_what_was_used_is_given_and_the_closures_that_say_nothing_go():
    held = Offer.of(
        features=["datasets"],
        datasets_closed=["hr", "ref/codes", "sales/secret", "gone", "hr/pay"],
        vectors_closed=["old"],
    )
    above = Offer.of(datasets_closed=["ops"])

    after = offer_after(held, above, CATALOG)

    # Not the shared one (still shared), nor an owned one, nor one closed here or above.
    assert after.datasets == {"sales"}
    assert (after.vectors, after.vectors_closed) == ({"docs"}, {"old"})
    assert after.features == {"datasets"}  # the rest is kept
    # Its closures stay until every workspace is done: a retried pass gives no more.
    assert after.datasets_closed == held.datasets_closed
    assert offer_after(after, above, CATALOG) == after

    # Then a closed namespace is one not given; a dataset's closure stays where its
    # namespace is used (given or shared).
    tidy = tidied(after, CATALOG.shared)
    assert tidy.datasets_closed == {"sales/secret", "ref/codes"}
    assert (tidy.datasets, tidy.vectors, tidy.vectors_closed) == ({"sales"}, {"docs"}, frozenset())
    assert tidied(tidy, CATALOG.shared) == tidy


def test_only_what_every_member_reached_is_given():
    reach = Reach(frozenset({"sales"}), frozenset(), partial=frozenset({"hr"}))
    after = offer_after(Offer.of(features=["datasets"]), None, CATALOG, reach)
    assert (after.datasets, after.vectors) == ({"sales"}, frozenset())


def test_the_kernel_reach_is_what_each_member_lists_and_what_only_some_do():
    listed = {
        "ann": (["sales", "hr", "ref"], ["docs"]),
        "bob": (["sales", "ref"], ["docs", "old"]),
    }

    def datasets():
        from naas_abi_core.engine.call_context import current_call_context

        user = current_call_context().on_behalf_of.id
        return [SimpleNamespace(namespace=ns) for ns in listed[user][0]]

    def collections():
        from naas_abi_core.engine.call_context import current_call_context

        return listed[current_call_context().on_behalf_of.id][1]

    reach = kernel_reach(datasets, collections)
    assert reach(["ann", "bob"]) == Reach(
        frozenset({"sales", "ref"}), frozenset({"docs"}), frozenset({"hr", "old"})
    )
    assert reach([]) == Reach()


# -- over the real IAM, the kernel and the access checks ----------------------------------


@pytest.fixture
def team(tmp_path, monkeypatch):
    from naas_abi.apps.nexus.apps.api.app.core.config import settings

    monkeypatch.setattr(settings, "shared_dataset_namespaces", ["ref"])
    nexus = NexusIam(features_with_roles=False)
    with nexus.installed():
        nexus.grouped_org("org-1", "Acme")
        nexus.containers = {  # type: ignore[attr-defined]
            ws: nexus.grouped_workspace("org-1", ws, ws.title(), offer=OFFER).container
            for ws in ("ws-1", "ws-2")
        }
        for person in ("ann", "bob", "stranger"):
            nexus.user(person)
        datasets = DatasetService(
            DatasetSecondaryAdapterDuckLake(
                catalog=f"sqlite:{tmp_path / 'datasets.sqlite'}",
                data_path=str(tmp_path / "warehouse"),
                max_retries=10,
                retry_base_delay_seconds=0.01,
            )
        )
        datasets.set_services(IEngine.Services(iam=nexus.iam))
        spec = (ColumnSpec(name="v", type="string"),)
        with as_service_account("engine"):
            for namespace, name in (("sales", "orders"), ("hr", "pay"), ("ref", "codes")):
                datasets.create(DatasetSpec(name=name, namespace=namespace, columns=spec))
        nexus.datasets = datasets  # type: ignore[attr-defined]
        yield nexus
    CONTAINER_DEFAULTS.forget_grouped()


def _before(nexus) -> None:
    """The world before #1935 at the kernel: ``ref`` shared by the deployment, ``sales``
    read by every workspace's people by a grant the operator wrote; ``hr`` by no one."""
    sales = roles.PlatformGrant(
        "dataset",
        (
            resource_name("dataset", "namespace", ["sales"], kind="path"),
            resource_name("dataset", "dataset", ["sales"], kind="path") + "/*",
        ),
        member_writes=False,
    )
    with as_service_account("engine"):
        nexus.iam.set_platform_grants([*shared_repo_grants("abi/monorepo", ["ref"]), sales])


@pytest_asyncio.fixture
async def world(team):
    await MEMBERSHIPS.grant("ann", "member", team.containers["ws-1"])
    await MEMBERSHIPS.grant("bob", "viewer", team.containers["ws-1"])
    _before(team)
    return team


def _kernel_lists(nexus, user: str) -> set[str]:
    with use_call_context(NexusIam.context(user)):
        return {d.namespace for d in nexus.datasets.list()}


async def _shown(nexus, user: str, workspace: str = "ws-1") -> set[str]:
    """What the Datasets page shows: the kernel's list as the user, then Nexus's checks."""
    with use_call_context(NexusIam.context(user)):
        found = nexus.datasets.list()
        return {d.namespace for d in await access.visible(found, user=user, workspace_id=workspace)}


def _record(nexus, workspace: str):
    return CONTAINER_DEFAULTS._known[nexus.containers[workspace]]


def _offer(nexus, workspace: str) -> Offer:
    with as_service_account("api"):
        return offer_of(nexus.iam.get_policy(_record(nexus, workspace).access_policy_id).document)


@pytest.mark.asyncio
async def test_the_move_keeps_what_each_member_saw(world):
    # Before: what the kernel let each member list, Nexus's old grant opening every name.
    assert _kernel_lists(world, "ann") == _kernel_lists(world, "bob") == {"sales", "ref"}
    # Once the catalog no longer opens every name, and before the move: only the shared one.
    assert await _shown(world, "ann") == {"ref"}

    record = _record(world, "ws-1")
    moves = [Move("ws-1", record.container, record.access_policy_id, None, ("ann", "bob"))]
    catalog = Catalog(namespaces=("hr", "ref", "sales"), shared=frozenset({"ref"}))
    reach = kernel_reach(world.datasets.list, None)
    report = given_data_offer.apply(world.iam, moves, catalog, reach)
    assert report.written == ["ws-1"] and not report.failed
    AUTHZ.forget_offers()

    assert _offer(world, "ws-1").datasets == {"sales"}
    for user in ("ann", "bob"):
        assert await _shown(world, user) == {"sales", "ref"}, user
    # The given statement is the kernel's too: the operator's grant can go.
    with as_service_account("engine"):
        world.iam.set_platform_grants(shared_repo_grants("abi/monorepo", ["ref"]))
    assert await _shown(world, "ann") == {"sales", "ref"}
    # A stranger to ws-1 reaches none of it at the kernel.
    assert "sales" not in _kernel_lists(world, "stranger")
    # A second pass writes nothing.
    again = given_data_offer.apply(world.iam, moves, catalog, reach)
    assert again.written == [] and again.kept == ["ws-1"]


@pytest.mark.asyncio
async def test_a_namespace_closed_before_stays_unused(world):
    record = _record(world, "ws-1")
    with as_service_account("api"):
        policy = world.iam.get_policy(record.access_policy_id)
        world.iam.update_policy(
            policy.id,
            expected_revision=policy.revision,
            document=with_offer(
                policy.document, replace(OFFER, datasets_closed=frozenset({"sales"}))
            ),
        )
    moves = [Move("ws-1", record.container, record.access_policy_id, None, ("ann",))]
    catalog = Catalog(namespaces=("hr", "ref", "sales"), shared=frozenset({"ref"}))
    given_data_offer.apply(world.iam, moves, catalog, kernel_reach(world.datasets.list, None))
    given_data_offer.tidy(world.iam, moves, frozenset({"ref"}))
    AUTHZ.forget_offers()
    offer = _offer(world, "ws-1")
    assert (offer.datasets, offer.datasets_closed) == (frozenset(), frozenset())
    assert await _shown(world, "ann") == {"ref"}


async def _rows(db) -> None:
    db.add(UserModel(id="admin", name="Admin", email="a@example.org"))
    for user in ("ann", "bob"):
        db.add(UserModel(id=user, name=user.title(), email=f"{user}@example.org"))
    db.add(OrganizationModel(id="org-1", name="Acme", slug="acme", owner_id="admin"))
    for workspace in ("ws-1", "ws-2", "ws-new"):
        db.add(
            WorkspaceModel(
                id=workspace,
                name=workspace,
                slug=workspace,
                owner_id="admin",
                organization_id="org-1",
            )
        )
    for user, role in (("ann", "member"), ("bob", "viewer")):
        db.add(WorkspaceMemberModel(id=f"m-{user}", workspace_id="ws-1", user_id=user, role=role))
    await db.commit()


@pytest.mark.asyncio
async def test_the_move_reads_the_rows_runs_once_and_is_recorded(world, nexus_db):
    async def catalog_of() -> Catalog:
        return Catalog(namespaces=("hr", "ref", "sales"), shared=frozenset({"ref"}))

    def reach_of():
        return kernel_reach(world.datasets.list, None)

    async with nexus_db() as db:
        await _rows(db)
        store = SqlDefaultsStore(db)
        for workspace in ("ws-1", "ws-2"):
            await store.put(_record(world, workspace))
        await db.commit()

        waiting = await given_data_offer.migrate(
            db, world.iam, catalog_of=catalog_of, reach_of=reach_of
        )
        assert waiting is not None and waiting.waiting == ["ws-new"]
        # ws-2 has no member: nothing reached, nothing given.
        assert waiting.written == ["ws-1"] and waiting.kept == ["ws-2"]
        await db.execute(text("DELETE FROM workspaces WHERE id = 'ws-new'"))
        await db.commit()

        report = await given_data_offer.migrate(
            db, world.iam, catalog_of=catalog_of, reach_of=reach_of
        )
        assert report is not None and not report.failed and not report.waiting
        found = await db.execute(
            text("SELECT report FROM iam_migrations WHERE name = :n"),
            {"n": given_data_offer.MIGRATION_NAME},
        )
        assert json.loads(found.scalar_one())["kept"] == 2
        tidy = await db.execute(
            text("SELECT COUNT(*) FROM iam_migrations WHERE name = :n"),
            {"n": given_data_offer.TIDY_NAME},
        )
        assert tidy.scalar_one() == 1
        assert await given_data_offer.migrate(db, world.iam, catalog_of=catalog_of) is None
    assert _offer(world, "ws-1").datasets == {"sales"}
    assert _offer(world, "ws-2").datasets == frozenset()


@pytest.mark.asyncio
async def test_nothing_is_written_while_the_catalog_cannot_be_listed(world, nexus_db):
    async def broken() -> Catalog:
        raise RuntimeError("no dataset service")

    async with nexus_db() as db:
        report = await given_data_offer.migrate(db, world.iam, catalog_of=broken)
        assert report is not None and report.failed == {"catalog": "no dataset service"}
        found = await db.execute(text("SELECT COUNT(*) FROM iam_migrations"))
        assert found.scalar_one() == 0
    assert _offer(world, "ws-1").datasets == frozenset()
