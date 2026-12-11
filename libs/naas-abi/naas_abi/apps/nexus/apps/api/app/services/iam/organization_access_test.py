"""One access policy per organization, its own (ADR ``20261211_single_organization_access``):
"<O> access", owned by O with no parent, made with every new organization and, once, for
those recorded before (``organization_access_v2``): the platform's "<O> access" alone, or
with the "<O> offer" ``organization_offer_v1`` put under it. Nobody gains or loses access.

The real services and a SQLite Nexus database, with a real IAM: in memory, on SQLite, and on
PostgreSQL when ``IAM_TEST_POSTGRES_DSN`` names one."""

from __future__ import annotations

import os
from dataclasses import replace
from datetime import datetime
from uuid import uuid4

import pytest
from naas_abi.apps.nexus.apps.api.app.models import UserModel
from naas_abi.apps.nexus.apps.api.app.services.iam import (
    access_levels,
    default_org_offer,
    organization_access,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import (
    CONTAINER_DEFAULTS,
    SqlDefaultsStore,
    access_description,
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
from naas_abi.apps.nexus.apps.api.app.services.iam.ontologies_offer import (
    EVERY_FILE,
    has_every_file,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import (
    EVERY_MODEL,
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
OFFER_DESCRIPTION = (
    "What organization Acme (acme) offers its workspaces, within what the platform lets it "
    'use ("Acme access"). Its owners and admins change it; its workspaces\' access policies '
    "are sub-policies of it."
)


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
        _write(nexus, org.access_policy_id, Offer.of(features=["chat", "files"]))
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


def _gone(nexus: NexusIam, policy_id: str) -> bool:
    with as_service_account("engine"):
        return policy_id not in {p.id for p in nexus.iam._all_policies()}


async def _record(nexus_db):
    async with nexus_db() as db:
        return await SqlDefaultsStore(db).get(ACME)


async def _offers(nexus_db) -> dict[str, str]:
    async with nexus_db() as db:
        return await organization_access.recorded_offers(db)


async def _marked(nexus_db) -> bool:
    async with nexus_db() as db:
        return await organization_access.offer_moves.recorded(
            db, organization_access.MIGRATION_NAME
        )


# -- the start-up pass and a new organization -----------------------------------------


def test_the_start_up_pass_gives_an_organization_one_access_policy_of_its_own():
    nexus = _world()
    nexus.workspace("acme", "alpha")  # Acme and Alpha, registered containers
    with nexus.installed(), as_service_account("api"):
        made, report = plan_and_apply(nexus.iam, {"acme": "Acme"}, {"alpha": ("acme", "Alpha")}, {})
        assert not report.failed
        records = {record.container: record for record in made}
        org, alpha = records[ACME], records[ALPHA]
        access = nexus.iam.get_policy(org.access_policy_id)
        assert (access.name, access.owner_scope, access.parent_id) == ("Acme access", ACME, None)
        held = {
            (a.policy_id, a.scope)
            for a in nexus.iam.list_attachments(principal_id=org.admins_group_id)
        }
        assert (org.access_policy_id, org_below("acme")) in held
        assert nexus.iam.get_policy(alpha.access_policy_id).parent_id == org.access_policy_id


@pytest.mark.asyncio
async def test_a_new_organization_has_one_access_policy_its_workspaces_hang_under(nexus_db):
    nexus = _world()
    with nexus.installed():
        org, alpha = await _acme(nexus, nexus_db)
        access = _policy(nexus, org.access_policy_id)
        assert (access.name, access.owner_scope, access.parent_id) == ("Acme access", ACME, None)
        assert access.description == access_description(ACME, "Acme")
        assert _policy(nexus, alpha.access_policy_id).parent_id == org.access_policy_id
        assert (org.access_policy_id, org_below("acme")) in _held(nexus, org.admins_group_id)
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
            _write(nexus, org.access_policy_id, Offer.of(features=["files"]))
        assert not _decisions(nexus)[("bob", "chat")]
        assert not _decisions(nexus)[("olivia", "chat")]


@pytest.mark.asyncio
async def test_a_new_organizations_access_is_a_whole_copy_of_the_default(nexus_db):
    nexus = _world()
    with nexus.installed():
        with as_service_account("api"):
            ensure_platform_offer(nexus.iam)
            template = ensure_default_org_offer(nexus.iam)
            closed = replace(Offer.of(features=["chat"]), datasets_closed=frozenset({"hr"}))
            _write(nexus, template, closed)
        await _acme(nexus, nexus_db)
        async with nexus_db() as db:
            orgs = OrganizationService(adapter=OrganizationSecondaryAdapterPostgres(db=db))
            await orgs.create_organization(
                name="Beta", slug="beta", owner_id="olivia", now=NOW, org_id="beta"
            )
            await db.commit()
            beta = await SqlDefaultsStore(db).get(org_container("beta"))
        access = _policy(nexus, beta.access_policy_id)
        copied = offer_of(access.document)
        assert (copied.features, copied.datasets_closed) == ({"chat"}, {"hr"})
        assert (access.owner_scope, access.parent_id) == (org_container("beta"), None)
        assert default_org_offer.policy_id(nexus.iam) == template


# -- the organizations whose access the platform owned ---------------------------------


async def _as_platforms(nexus: NexusIam, nexus_db, org, alpha) -> tuple[str, str]:
    """Acme as before: its "Acme access" the platform's (the same document), held by "Acme
    admins" below Acme, the parent of Alpha's access and of Acme's own policy, and recorded.
    The ids of the platform's policy and of Acme's own policy."""
    below = org_below("acme")
    with as_service_account("api"):
        own_access = nexus.iam.get_policy(org.access_policy_id)
        platform = nexus.iam.create_policy(
            own_access.name, own_access.document.to_dict(), description=own_access.description
        )
        nexus.iam.attach_policy(platform.id, org.admins_group_id, below)
        nexus.iam.detach_policy(own_access.id, org.admins_group_id, below)
        access = nexus.iam.get_policy(alpha.access_policy_id)
        nexus.iam.update_policy(access.id, expected_revision=access.revision, parent=platform.id)
        own = nexus.iam.create_policy(
            "Acme sales",
            offer_document(Offer.of(features=["chat"])),
            scope=ACME,
            parent=platform.id,
        )
        nexus.iam.delete_policy(own_access.id)
    async with nexus_db() as db:
        await SqlDefaultsStore(db).put(replace(org, access_policy_id=str(platform.id)))
        await db.commit()
    CONTAINER_DEFAULTS._known.clear()
    return str(platform.id), str(own.id)


async def _check_given(nexus: NexusIam, nexus_db) -> None:
    org, alpha = await _acme(nexus, nexus_db)
    platform, own = await _as_platforms(nexus, nexus_db, org, alpha)
    before = _decisions(nexus)

    async with nexus_db() as db:
        report = await organization_access.migrate(db, nexus.iam)
    assert report is not None and not report.failed
    assert report.given == [ACME] and not report.records and not report.retire

    # In place: the same policy, now Acme's, its holders and sub-policies kept.
    access = _policy(nexus, platform)
    assert (access.name, access.owner_scope, access.parent_id) == ("Acme access", ACME, None)
    assert offer_of(access.document).features == {"chat", "files"}
    assert (await _record(nexus_db)).access_policy_id == platform
    assert _policy(nexus, alpha.access_policy_id).parent_id == platform
    assert _policy(nexus, own).parent_id == platform
    assert (platform, org_below("acme")) in _held(nexus, org.admins_group_id)
    assert await _marked(nexus_db)
    assert _decisions(nexus) == before

    # Once: the next start changes nothing.
    with as_service_account("engine"):
        policies = {(p.id, p.revision, p.owner_scope) for p in nexus.iam._all_policies()}
    async with nexus_db() as db:
        assert await organization_access.migrate(db, nexus.iam) is None
    with as_service_account("engine"):
        assert {(p.id, p.revision, p.owner_scope) for p in nexus.iam._all_policies()} == policies


@pytest.mark.asyncio
async def test_the_platforms_access_is_given_to_its_organization_once_in_memory(nexus_db):
    nexus = _world()
    with nexus.installed():
        await _check_given(nexus, nexus_db)


@pytest.mark.asyncio
async def test_the_platforms_access_is_given_to_its_organization_once_on_sqlite(nexus_db, tmp_path):
    from naas_abi_core.services.iam.adapters.secondary.IAMStoreSQLite import IAMStoreSQLite

    nexus = _world(IAMStoreSQLite(str(tmp_path / "iam.sqlite")))
    with nexus.installed():
        await _check_given(nexus, nexus_db)


@pytest.mark.integration
@pytest.mark.asyncio
async def test_the_platforms_access_is_given_to_its_organization_once_on_postgresql(nexus_db):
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
            await _check_given(nexus, nexus_db)
    finally:
        store.close()
        engine = create_engine(sqlalchemy_url(dsn))
        with engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        engine.dispose()


@pytest.mark.asyncio
async def test_where_iam_will_not_give_it_the_organization_gets_a_whole_copy(nexus_db, monkeypatch):
    """IAM refuses the move (a document not written for Acme's scope, say): Acme gets its own
    copy, Allows and Denies, its admins hold it, what was below the platform's is below it,
    the organization records it, and the platform's is deleted."""
    nexus = _world()
    with nexus.installed():
        org, alpha = await _acme(nexus, nexus_db)
        with as_service_account("api"):
            closing = replace(
                Offer.of(features=["chat", "files"]), datasets_closed=frozenset({"hr"})
            )
            _write(nexus, org.access_policy_id, closing)
        platform, own = await _as_platforms(nexus, nexus_db, org, alpha)
        before = _decisions(nexus)
        monkeypatch.setattr(organization_access, "give_to_org", lambda *_a: "not for its scope")

        async with nexus_db() as db:
            report = await organization_access.migrate(db, nexus.iam)
        assert report is not None and not report.failed
        assert (report.attached, report.detached, report.reparented) == (1, 1, 2)
        made = report.records[ACME]
        assert made != platform and report.retired == [ACME]

        access = _policy(nexus, made)
        assert (access.name, access.owner_scope, access.parent_id) == ("Acme access", ACME, None)
        copied = offer_of(access.document)
        assert (copied.features, copied.datasets_closed) == ({"chat", "files"}, {"hr"})
        assert (await _record(nexus_db)).access_policy_id == made
        assert _policy(nexus, alpha.access_policy_id).parent_id == made
        assert _policy(nexus, own).parent_id == made
        held = _held(nexus, org.admins_group_id)
        assert (made, org_below("acme")) in held and (platform, org_below("acme")) not in held
        assert _gone(nexus, platform)
        assert _decisions(nexus) == before


@pytest.mark.asyncio
async def test_a_failure_leaves_the_organization_as_it_was_and_records_nothing(
    nexus_db, monkeypatch
):
    nexus = _world()
    with nexus.installed():
        org, alpha = await _acme(nexus, nexus_db)
        platform, own = await _as_platforms(nexus, nexus_db, org, alpha)
        before = _decisions(nexus)
        with as_service_account("engine"):
            policies = {p.id for p in nexus.iam._all_policies()}

        def refuse(*_args, **_kwargs):
            raise RuntimeError("IAM is away")

        # Copied rather than given, then the policies below cannot move.
        monkeypatch.setattr(organization_access, "give_to_org", lambda *_a: "not for its scope")
        monkeypatch.setattr(organization_access, "_move_below", refuse)
        async with nexus_db() as db:
            report = await organization_access.migrate(db, nexus.iam)
        assert report is not None and ACME in report.failed
        assert (await _record(nexus_db)).access_policy_id == platform
        assert not await _marked(nexus_db)
        # What the attempt made is taken back: no copy, the platform's still held.
        with as_service_account("engine"):
            assert {p.id for p in nexus.iam._all_policies()} == policies
        assert (platform, org_below("acme")) in _held(nexus, org.admins_group_id)
        assert _policy(nexus, platform).owner_scope == "abi:"
        assert _policy(nexus, own).parent_id == platform
        assert _decisions(nexus) == before


# -- the organizations ``organization_offer_v1`` gave an offer --------------------------


async def _as_offered(nexus: NexusIam, nexus_db, org, alpha, limit: Offer) -> tuple[str, str]:
    """Acme as ``organization_offer_v1`` left it: the platform's "Acme access" (``limit``)
    above Acme's own "Acme offer" (its access as made, renamed), which its admins hold and
    Alpha's access and Acme's own policy hang under; both recorded (``offer_policy_id``, the
    column of ``0082``). The ids of the platform's policy and of Acme's own policy."""
    with as_service_account("api"):
        offer = nexus.iam.get_policy(org.access_policy_id)
        platform = nexus.iam.create_policy(
            "Acme access", offer_document(limit), description=offer.description
        )
        nexus.iam.update_policy(
            offer.id,
            expected_revision=offer.revision,
            name="Acme offer",
            description=OFFER_DESCRIPTION,
            parent=platform.id,
        )
        own = nexus.iam.create_policy(
            "Acme sales",
            offer_document(Offer.of(features=["chat"])),
            scope=ACME,
            parent=offer.id,
        )
    async with nexus_db() as db:
        await db.execute(
            text("ALTER TABLE container_defaults ADD COLUMN offer_policy_id VARCHAR(64)")
        )
        await SqlDefaultsStore(db).put(replace(org, access_policy_id=str(platform.id)))
        await db.execute(
            text("UPDATE container_defaults SET offer_policy_id = :o WHERE container = :c"),
            {"o": org.access_policy_id, "c": ACME},
        )
        await db.commit()
    CONTAINER_DEFAULTS._known.clear()
    return str(platform.id), str(own.id)


@pytest.mark.asyncio
async def test_an_organizations_offer_becomes_its_access_with_what_both_allowed(nexus_db):
    """The platform stopped letting Acme use files after its offer was made, and closes the
    hr datasets: "Acme offer" becomes "Acme access" allowing chat alone and closing hr, with
    no parent; the platform's policy is gone; nobody gains or loses access."""
    nexus = _world()
    with nexus.installed():
        org, alpha = await _acme(nexus, nexus_db)
        offer = org.access_policy_id
        limit = replace(Offer.of(features=["chat", "graph"]), datasets_closed=frozenset({"hr"}))
        platform, own = await _as_offered(nexus, nexus_db, org, alpha, limit)
        assert (await _offers(nexus_db)) == {ACME: offer}
        before = _decisions(nexus)

        async with nexus_db() as db:
            report = await organization_access.migrate(db, nexus.iam)
        assert report is not None and not report.failed
        assert report.records == {ACME: offer} and report.retired == [ACME]

        access = _policy(nexus, offer)
        assert (access.name, access.owner_scope, access.parent_id) == ("Acme access", ACME, None)
        assert access.description == access_description(ACME, "Acme")
        folded = offer_of(access.document)
        assert (folded.features, folded.datasets_closed) == ({"chat"}, {"hr"})
        assert (await _record(nexus_db)).access_policy_id == offer
        assert await _offers(nexus_db) == {}
        assert _policy(nexus, alpha.access_policy_id).parent_id == offer
        assert _policy(nexus, own).parent_id == offer
        assert (offer, org_below("acme")) in _held(nexus, org.admins_group_id)
        assert _gone(nexus, platform)
        assert await _marked(nexus_db)
        assert _decisions(nexus) == before

        async with nexus_db() as db:
            assert await organization_access.migrate(db, nexus.iam) is None


# -- one document from the two -----------------------------------------------------------


def test_folding_keeps_what_both_allow_and_what_either_closes():
    own = offer_document(
        Offer.of(
            features=["chat", "files"],
            modules=["acme"],
            models=[EVERY_MODEL],
            vectors_closed=["notes"],
        )
    )
    limit = offer_document(
        Offer.of(
            features=["chat", "graph"],
            agents=[("acme", "Sales")],
            models=["gpt-x"],
            datasets_closed=["hr"],
        )
    )
    folded = offer_of(organization_access.folded(own, limit))
    assert folded.features == {"chat"}
    assert folded.agents == {("acme", "Sales")} and not folded.apps
    assert folded.models == {"gpt-x"}
    assert (folded.datasets_closed, folded.vectors_closed) == ({"hr"}, {"notes"})


def test_folding_keeps_the_lowest_cap_and_the_limits_other_denies():
    key = next(g.key for g in access_levels.groups("service"))
    own = access_levels.with_levels(
        offer_document(Offer.of(features=["chat"])), "cap", {key: "write"}
    )
    raw = {"sid": "Hand", "effect": "Deny", "actions": [USE], "resources": ["${scope}/x"]}
    limit = access_levels.with_levels(
        offer_document(Offer.of(features=["chat"])), "cap", {key: "read"}
    )
    limit["statements"].append(raw)
    document = organization_access.folded(own, limit)
    assert access_levels.levels_of(document, "cap")[key] == "read"
    assert raw in document["statements"]


def test_folding_every_ontology_file_below_a_limit_naming_some_names_those():
    own = offer_document(Offer.of(features=["chat"]))
    own["statements"].append(dict(EVERY_FILE))
    limit = offer_document(Offer.of(features=["chat"], ontologies=["core:bfo.ttl"]))
    document = organization_access.folded(own, limit)
    assert not has_every_file(document)
    assert offer_of(document).ontologies == {"core:bfo.ttl"}
    # Below a limit allowing every file, every file stays.
    limit["statements"].append(dict(EVERY_FILE))
    assert has_every_file(organization_access.folded(own, limit))


def test_a_limit_of_an_older_version_bounds_no_section():
    own = offer_document(Offer.of(features=["chat", "files"]))
    limit = {
        "version": own["version"],
        "statements": [
            {"effect": "Allow", "actions": ["nexus:*"], "resources": ["${scope}/*"]},
            {"effect": "Deny", "actions": [USE], "resources": ["${scope}/nexus:feature/files"]},
        ],
    }
    document = organization_access.folded(own, limit)
    assert offer_of(document).features == {"chat", "files"}
    assert limit["statements"][1] in document["statements"]
