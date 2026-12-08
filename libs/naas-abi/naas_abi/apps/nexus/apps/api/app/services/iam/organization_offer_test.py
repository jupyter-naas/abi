"""An organization's own offer, under the platform's limit (ADR
``20261208_organization_offer_layer``): "<O> offer", made with every new organization and,
once, for those made before (``organization_offer_v1``), nobody gaining or losing access.

The real services and a SQLite Nexus database, with a real IAM: in memory, on SQLite, and on
PostgreSQL when ``IAM_TEST_POSTGRES_DSN`` names one."""

from __future__ import annotations

import os
from dataclasses import replace
from datetime import datetime
from uuid import uuid4

import pytest
from naas_abi.apps.nexus.apps.api.app.models import UserModel
from naas_abi.apps.nexus.apps.api.app.services.iam import default_org_offer, organization_offer
from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import (
    CONTAINER_DEFAULTS,
    SqlDefaultsStore,
    ensure_default_org_offer,
    ensure_platform_offer,
    plan_and_apply,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import MEMBERSHIPS
from naas_abi.apps.nexus.apps.api.app.services.iam.names import (
    nexus_resource,
    org_below,
    org_container,
    workspace_container,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import (
    Offer,
    offer_document,
    offer_of,
)
from naas_abi.apps.nexus.apps.api.app.services.organizations.adapters.secondary.postgres import (  # noqa: E501
    OrganizationSecondaryAdapterPostgres,
)
from naas_abi.apps.nexus.apps.api.app.services.organizations.service import OrganizationService
from naas_abi.apps.nexus.apps.api.app.services.workspaces.adapters.secondary.postgres import (  # noqa: E501
    WorkspaceSecondaryAdapterPostgres,
)
from naas_abi.apps.nexus.apps.api.app.services.workspaces.port import WorkspaceCreateInput
from naas_abi.apps.nexus.apps.api.app.services.workspaces.service import WorkspaceService
from naas_abi_core.engine.call_context import as_service_account, use_call_context
from sqlalchemy import text

NOW = datetime(2026, 1, 1)
ACME = org_container("acme")
ALPHA = workspace_container("acme", "alpha")
USE = "nexus:UseFeature"
FEATURES = ("chat", "files", "graph")


@pytest.fixture(autouse=True)
def _fresh_defaults():
    CONTAINER_DEFAULTS._known.clear()
    CONTAINER_DEFAULTS._missing.clear()
    yield
    CONTAINER_DEFAULTS._known.clear()
    CONTAINER_DEFAULTS._missing.clear()


def _world(store=None) -> NexusIam:
    return NexusIam(features_with_roles=False, store=store)


async def _acme(nexus: NexusIam, nexus_db):
    """Olivia makes Acme and Alpha in it, as the routes do; Acme may use chat and files, and
    Alpha offers chat; Bob is a member of Alpha. The records of Acme and Alpha."""
    async with nexus_db() as db:
        for user_id in ("olivia", "bob"):
            db.add(
                UserModel(
                    id=user_id,
                    email=f"{user_id}@example.com",
                    name=user_id.title(),
                    created_at=NOW,
                    updated_at=NOW,
                )
            )
        await db.flush()
        orgs = OrganizationService(adapter=OrganizationSecondaryAdapterPostgres(db=db))
        await orgs.create_organization(
            name="Acme", slug="acme", owner_id="olivia", now=NOW, org_id="acme"
        )
        workspaces = WorkspaceService(adapter=WorkspaceSecondaryAdapterPostgres(db=db))
        await workspaces.create_workspace(
            WorkspaceCreateInput(
                name="Alpha", slug="alpha", owner_id="olivia", organization_id="acme", id="alpha"
            )
        )
        await db.commit()
        store = SqlDefaultsStore(db)
        org, alpha = await store.get(ACME), await store.get(ALPHA)
    nexus.platform_admin("root")
    with as_service_account("api"):
        for policy_id in filter(None, (org.access_policy_id, org.offer_policy_id)):
            _write(nexus, policy_id, Offer.of(features=["chat", "files"]))
        _write(nexus, alpha.access_policy_id, Offer.of(features=["chat"]))
        nexus.iam.attach_policy(alpha.access_policy_id, alpha.members_group_id, ALPHA)
    await MEMBERSHIPS.grant("bob", "member", ALPHA)
    return org, alpha


def _write(nexus: NexusIam, policy_id: str, offer: Offer) -> None:
    policy = nexus.iam.get_policy(policy_id)
    nexus.iam.update_policy(
        policy_id, expected_revision=policy.revision, document=offer_document(offer)
    )


def _decisions(nexus: NexusIam) -> dict[tuple[str, str], bool]:
    found = {}
    for user in ("olivia", "bob"):
        for key in FEATURES:
            resource = nexus_resource("feature", container=ALPHA, id=key)
            with use_call_context(NexusIam.context(user)):
                found[(user, key)] = nexus.iam.authorize(USE, resource).allowed
    return found


def _held(nexus: NexusIam, group_id: str) -> set[tuple[str, str | None]]:
    with as_service_account("api"):
        return {(a.policy_id, a.scope) for a in nexus.iam.list_attachments(principal_id=group_id)}


def _policy(nexus: NexusIam, policy_id: str):
    with as_service_account("api"):
        return nexus.iam.get_policy(policy_id)


# -- the start-up pass ---------------------------------------------------------------


@pytest.mark.parametrize("ran", [False, True])
def test_the_start_up_pass_leaves_the_offer_to_its_move_until_it_ran(ran):
    """An organization found with no record at a start: before ``organization_offer_v1``
    ran, the moves before it still write "<O> access", so the pass makes no offer (the
    move makes it, from what they wrote) and "<O> admins" hold "<O> access" as before;
    once it ran, the organization gets both, as one made by the routes."""
    nexus = _world()
    nexus.workspace("acme", "alpha")  # Acme and Alpha, registered containers
    with nexus.installed(), as_service_account("api"):
        made, report = plan_and_apply(
            nexus.iam, {"acme": "Acme"}, {"alpha": ("acme", "Alpha")}, {}, org_offers=ran
        )
        assert not report.failed
        records = {record.container: record for record in made}
        org = records[org_container("acme")]
        alpha = records[workspace_container("acme", "alpha")]
        held = {
            (a.policy_id, a.scope)
            for a in nexus.iam.list_attachments(principal_id=org.admins_group_id)
        }
        bound = nexus.iam.get_policy(alpha.access_policy_id).parent_id
        if ran:
            assert org.offer_policy_id is not None
            assert nexus.iam.get_policy(org.offer_policy_id).parent_id == org.access_policy_id
            assert (org.offer_policy_id, org_below("acme")) in held
            assert bound == org.offer_policy_id
        else:
            assert org.offer_policy_id is None
            assert (org.access_policy_id, org_below("acme")) in held
            assert bound == org.access_policy_id


# -- a new organization -------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_new_organization_offers_its_workspaces_from_a_policy_of_its_own(nexus_db):
    nexus = _world()
    with nexus.installed():
        org, alpha = await _acme(nexus, nexus_db)
        assert org.offer_policy_id
        offer = _policy(nexus, org.offer_policy_id)
        assert (offer.name, offer.owner_scope, offer.parent_id) == (
            "Acme offer",
            ACME,
            org.access_policy_id,
        )
        assert _policy(nexus, org.access_policy_id).owner_scope == "abi:"
        # Its workspaces hang under it; its admins hold it, the platform's limit no more.
        assert _policy(nexus, alpha.access_policy_id).parent_id == org.offer_policy_id
        held = _held(nexus, org.admins_group_id)
        assert (org.offer_policy_id, org_below("acme")) in held
        assert (org.access_policy_id, org_below("acme")) not in held
        assert _decisions(nexus) == {
            ("olivia", "chat"): True,
            ("olivia", "files"): True,
            ("olivia", "graph"): False,
            ("bob", "chat"): True,
            ("bob", "files"): False,
            ("bob", "graph"): False,
        }


@pytest.mark.asyncio
async def test_what_the_organization_takes_back_its_workspaces_lose(nexus_db):
    nexus = _world()
    with nexus.installed():
        org, _alpha = await _acme(nexus, nexus_db)
        with as_service_account("api"):
            _write(nexus, org.offer_policy_id, Offer.of(features=["files"]))
        assert not _decisions(nexus)[("bob", "chat")]
        assert not _decisions(nexus)[("olivia", "chat")]


@pytest.mark.asyncio
async def test_its_offer_starts_with_what_the_limit_allows_not_what_it_closes(nexus_db):
    nexus = _world()
    with nexus.installed():
        with as_service_account("api"):
            ensure_platform_offer(nexus.iam)
            template = ensure_default_org_offer(nexus.iam)
            closed = replace(Offer.of(features=["chat"]), datasets_closed=frozenset({"hr"}))
            _write(nexus, template, closed)
        org, _alpha = await _acme(nexus, nexus_db)
        # (``_acme`` then rewrites both layers: read the template's copy before.)
        async with nexus_db() as db:
            orgs = OrganizationService(adapter=OrganizationSecondaryAdapterPostgres(db=db))
            await orgs.create_organization(
                name="Beta", slug="beta", owner_id="olivia", now=NOW, org_id="beta"
            )
            await db.commit()
            beta = await SqlDefaultsStore(db).get(org_container("beta"))
        limit = offer_of(_policy(nexus, beta.access_policy_id).document)
        own = offer_of(_policy(nexus, beta.offer_policy_id).document)
        assert (limit.features, limit.datasets_closed) == ({"chat"}, {"hr"})
        assert (own.features, own.datasets_closed) == ({"chat"}, frozenset())
        assert default_org_offer.policy_id(nexus.iam) == template


# -- the organizations made before ----------------------------------------------------


async def _as_before(nexus: NexusIam, nexus_db, org, alpha) -> str:
    """Acme as an organization made before "<O> offer": its admins hold "<O> access", Alpha
    and Acme's own policy are under it, nothing recorded. The id of Acme's own policy."""
    below = org_below("acme")
    with as_service_account("api"):
        nexus.iam.attach_policy(org.access_policy_id, org.admins_group_id, below)
        nexus.iam.detach_policy(org.offer_policy_id, org.admins_group_id, below)
        access = nexus.iam.get_policy(alpha.access_policy_id)
        nexus.iam.update_policy(
            access.id, expected_revision=access.revision, parent=org.access_policy_id
        )
        nexus.iam.delete_policy(org.offer_policy_id)
        own = nexus.iam.create_policy(
            "Acme sales",
            offer_document(Offer.of(features=["chat"])),
            scope=ACME,
            parent=org.access_policy_id,
        )
    async with nexus_db() as db:
        await SqlDefaultsStore(db).put(replace(org, offer_policy_id=None))
        await db.commit()
    CONTAINER_DEFAULTS._known.clear()
    return str(own.id)


async def _check_migration(nexus: NexusIam, nexus_db) -> None:
    org, alpha = await _acme(nexus, nexus_db)
    own = await _as_before(nexus, nexus_db, org, alpha)
    before = _decisions(nexus)

    async with nexus_db() as db:
        report = await organization_offer.migrate(db, nexus.iam)
    assert report is not None and not report.failed
    assert (report.attached, report.detached, report.reparented) == (1, 1, 2)
    offer_id = report.offers[ACME]

    async with nexus_db() as db:
        record = await SqlDefaultsStore(db).get(ACME)
        marked = (
            await db.execute(
                text("SELECT name FROM iam_migrations WHERE name = :n"),
                {"n": organization_offer.MIGRATION_NAME},
            )
        ).first()
    assert record.offer_policy_id == offer_id and marked is not None
    offer = _policy(nexus, offer_id)
    assert (offer.name, offer.owner_scope, offer.parent_id) == (
        "Acme offer",
        ACME,
        org.access_policy_id,
    )
    assert offer_of(offer.document).features == {"chat", "files"}
    assert _policy(nexus, alpha.access_policy_id).parent_id == offer_id
    assert _policy(nexus, own).parent_id == offer_id
    held = _held(nexus, org.admins_group_id)
    assert (offer_id, org_below("acme")) in held
    assert (org.access_policy_id, org_below("acme")) not in held
    # Nobody gains or loses access.
    assert _decisions(nexus) == before

    # Once: the next start changes nothing.
    with as_service_account("engine"):
        policies = {(p.id, p.revision) for p in nexus.iam._all_policies()}
    async with nexus_db() as db:
        assert await organization_offer.migrate(db, nexus.iam) is None
    with as_service_account("engine"):
        assert {(p.id, p.revision) for p in nexus.iam._all_policies()} == policies


@pytest.mark.asyncio
async def test_an_organization_made_before_gets_its_offer_once_in_memory(nexus_db):
    nexus = _world()
    with nexus.installed():
        await _check_migration(nexus, nexus_db)


@pytest.mark.asyncio
async def test_an_organization_made_before_gets_its_offer_once_on_sqlite(nexus_db, tmp_path):
    from naas_abi_core.services.iam.adapters.secondary.IAMStoreSQLite import IAMStoreSQLite

    nexus = _world(IAMStoreSQLite(str(tmp_path / "iam.sqlite")))
    with nexus.installed():
        await _check_migration(nexus, nexus_db)


@pytest.mark.integration
@pytest.mark.asyncio
async def test_an_organization_made_before_gets_its_offer_once_on_postgresql(nexus_db):
    dsn = os.environ.get("IAM_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Set IAM_TEST_POSTGRES_DSN to run on PostgreSQL")
    from naas_abi_core.services.iam.adapters.secondary.IAMStorePostgreSQL import (
        IAMStorePostgreSQL,
        sqlalchemy_url,
    )
    from sqlalchemy import create_engine

    schema = f"iam_test_{uuid4().hex[:12]}"
    store = IAMStorePostgreSQL(dsn, schema)
    try:
        nexus = _world(store)
        with nexus.installed():
            await _check_migration(nexus, nexus_db)
    finally:
        store.close()
        engine = create_engine(sqlalchemy_url(dsn))
        with engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        engine.dispose()


@pytest.mark.asyncio
async def test_a_failure_leaves_the_organization_as_it_was_and_records_nothing(
    nexus_db, monkeypatch
):
    nexus = _world()
    with nexus.installed():
        org, alpha = await _acme(nexus, nexus_db)
        await _as_before(nexus, nexus_db, org, alpha)
        before = _decisions(nexus)

        def refuse(*_args, **_kwargs):
            raise RuntimeError("IAM is away")

        monkeypatch.setattr(organization_offer, "make_org_offer", refuse)
        async with nexus_db() as db:
            report = await organization_offer.migrate(db, nexus.iam)
        assert report is not None and ACME in report.failed
        async with nexus_db() as db:
            assert (await SqlDefaultsStore(db).get(ACME)).offer_policy_id is None
            assert not await organization_offer.offer_moves.recorded(
                db, organization_offer.MIGRATION_NAME
            )
        assert _decisions(nexus) == before
