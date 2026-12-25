"""``WorkspaceMoveService`` on a real IAM (``NexusIam``) and Nexus's database, SQLite
and PostgreSQL (``NEXUS_TEST_POSTGRES_DSN``): the plan, the move, its refusals, and a
failure at each step leaving IAM and the database as they were."""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any

import pytest
import pytest_asyncio
from naas_abi.apps.nexus.apps.api.app.core.database import Base
from naas_abi.apps.nexus.apps.api.app.models import (
    AnalyticsHourlyModel,
    ContainerDefaultModel,
    InvitationModel,
    OrganizationModel,
    SkillModel,
    UserModel,
    WorkspaceModel,
)
from naas_abi.apps.nexus.apps.api.app.services.coordination.adapters.secondary.local_broadcast import (  # noqa: E501
    LocalBroadcast,
)
from naas_abi.apps.nexus.apps.api.app.services.coordination.invalidation import (
    CacheInvalidation,
)
from naas_abi.apps.nexus.apps.api.app.services.coordination.runtime import use_coordination
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import CHANNEL_OFFERS, CHANNEL_WORKSPACES
from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import (
    CHANNEL as DEFAULTS_CHANNEL,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import (
    CONTAINER_DEFAULTS,
    ContainerDefaults,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import MEMBERSHIPS
from naas_abi.apps.nexus.apps.api.app.services.iam.names import (
    ORGANIZATION,
    SERVICE,
    WORKSPACE,
    org_container,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam, widen_org
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import (
    Offer,
    OrgFiles,
    offer_of,
    with_offer,
)
from naas_abi.apps.nexus.apps.api.app.services.view_as.adapters.secondary.sql import VIEWS
from naas_abi.apps.nexus.apps.api.app.services.workspace_move.adapters.secondary.iam import (
    WorkspaceMoveAccessIam,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_move.adapters.secondary.local import (
    MOVED_EVENT,
    ActivityLogMoveActivity,
    LocalMoveCaches,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_move.adapters.secondary.sql import (
    WorkspaceMoveRowsSql,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_move.port import (
    FORBIDDEN,
    ORGANIZATION_NOT_READY,
    SAME_ORGANIZATION,
    UNKNOWN_ORGANIZATION,
    UNKNOWN_WORKSPACE,
    CancelledInvitation,
    KeptSkill,
    LosingPerson,
    OfferItem,
    WorkspaceMoveRefused,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_move.service import (
    WorkspaceMoveService,
)
from naas_abi_core.engine.call_context import as_service_account
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

POSTGRES_DSN = os.environ.get("NEXUS_TEST_POSTGRES_DSN")
NOW = datetime(2026, 12, 7, 9, 0, 0)
WS = "ws-1"
O1, O2, O3 = "org-1", "org-2", "org-3"


# -- the database ----------------------------------------------------------------


async def _create(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(VIEWS.metadata.create_all)


@asynccontextmanager
async def _database(dialect: str, tmp_path) -> AsyncIterator[AsyncEngine]:
    if dialect == "sqlite":
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'nexus.sqlite'}")
        await _create(engine)
        try:
            yield engine
        finally:
            await engine.dispose()
        return
    if not POSTGRES_DSN:
        pytest.skip("NEXUS_TEST_POSTGRES_DSN is not set")
    schema = f"nexus_move_{uuid.uuid4().hex[:8]}"
    admin = create_async_engine(POSTGRES_DSN)
    async with admin.begin() as conn:
        await conn.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_async_engine(
        POSTGRES_DSN, connect_args={"server_settings": {"search_path": schema}}
    )
    try:
        await _create(engine)
        yield engine
    finally:
        await engine.dispose()
        async with admin.begin() as conn:
            await conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        await admin.dispose()


@pytest_asyncio.fixture(params=["sqlite", "postgresql"])
async def sessions(request, tmp_path) -> AsyncIterator[async_sessionmaker]:
    async with _database(request.param, tmp_path) as engine:
        yield async_sessionmaker(engine, expire_on_commit=False)


# -- the world ---------------------------------------------------------------------


class World:
    """``ws-1`` of ``org-1``, which is moved to ``org-2``. People: ``boss`` (owner of
    both organizations), ``half`` (admin of org-1 only), ``root`` (platform admin),
    ``member`` (of ws-1), ``stranger``. "<W> access" offers what org-2 offers in part,
    and gives org-1's files; an org-1 policy is attached at ws-1; two invitations wait,
    one to ws-1 alone, one to org-1 and ws-1."""

    def __init__(self, nexus: NexusIam) -> None:
        self.nexus = nexus
        iam = nexus.iam
        self.iam = iam
        o1, o2 = nexus.grouped_org(O1), nexus.grouped_org(O2)
        with as_service_account("api"):
            widen_org(iam, o1, Offer.of(modules=["acme", "shared"], features=["chat", "files"]))
            widen_org(iam, o2, Offer.of(modules=["acme"], features=["chat"]))
        # "<O2> access": a moved workspace goes under it.
        self.o2 = o2
        self.o2_access = o2.access_policy_id
        self.record = nexus.grouped_workspace(
            O1,
            WS,
            offer=Offer.of(
                agents=[("acme", "Pricer")],
                modules=["shared"],
                features=["chat", "files"],
                org_files=OrgFiles(O1, "read"),
            ),
        )
        self.before = self.record.container
        self.after = f"{org_container(O2)}/{self.before.rsplit('/', 2)[1]}/{WS}"
        nexus.org(O3)  # registered with IAM, without its defaults: not ready
        for user, role in (("boss", "owner"), ("half", "admin")):
            nexus.grant(user, role, org_container(O1))
        nexus.grant("boss", "owner", org_container(O2))
        nexus.grant("member", "member", self.before)
        nexus.platform_admin("root")
        nexus.user("stranger")
        self.member = nexus.principal("member")
        with as_service_account("api"):
            self.org_policy = iam.create_policy(
                "org-1 readers",
                {
                    "version": "2026-10-13",
                    "statements": [
                        {
                            "effect": "Allow",
                            "actions": ["nexus:GetWorkspace"],
                            "resources": ["${scope}"],
                        }
                    ],
                },
                scope=org_container(O1),
            )
            iam.attach_policy(self.org_policy.id, self.member, self.before)
            self.grant_ws = iam.create_pending_grant(
                "nexus", "new@example.org", "builtin.member", self.before
            )
            self.grant_ws2 = iam.create_pending_grant(
                "nexus", "both@example.org", "builtin.member", self.before
            )
            self.grant_org = iam.create_pending_grant(
                "nexus", "both@example.org", "builtin.member", org_container(O1)
            )

    async def rows(self, sessions: async_sessionmaker) -> None:
        async with sessions() as db:
            db.add(UserModel(id="boss", email="boss@example.org", name="Boss"))
            db.add(UserModel(id="half", email="half@example.org", name="Half"))
            await db.flush()
            for org in (O1, O2, O3):
                db.add(OrganizationModel(id=org, name=org, slug=org, owner_id="boss"))
            await db.flush()
            db.add(
                WorkspaceModel(id=WS, name="Pricing", slug=WS, owner_id="boss", organization_id=O1)
            )
            await db.flush()
            db.add(
                ContainerDefaultModel(
                    container=self.before,
                    access_policy_id=self.record.access_policy_id,
                    members_group_id=self.record.members_group_id,
                    admins_group_id=self.record.admins_group_id,
                )
            )
            db.add(
                InvitationModel(
                    id="inv-ws",
                    email="new@example.org",
                    provider="nexus",
                    workspace_id=WS,
                    workspace_role="member",
                    grant_ids=json.dumps([self.grant_ws.id]),
                    status="pending",
                    created_at=NOW,
                )
            )
            db.add(
                InvitationModel(
                    id="inv-both",
                    email="both@example.org",
                    provider="nexus",
                    organization_id=O1,
                    org_role="member",
                    workspace_id=WS,
                    workspace_role="member",
                    grant_ids=json.dumps([self.grant_org.id, self.grant_ws2.id]),
                    policy_ids=json.dumps(["p-1"]),
                    status="pending",
                    created_at=NOW + timedelta(seconds=1),
                )
            )
            db.add(
                SkillModel(
                    id="sk-1",
                    workspace_id=WS,
                    organization_id=O1,
                    user_id="boss",
                    name="Quote",
                    slug="quote",
                    prompt="Quote.",
                    scope="organization",
                )
            )
            db.add(
                AnalyticsHourlyModel(
                    bucket_hour=NOW,
                    organization_id=O1,
                    workspace_id=WS,
                    event_name="page_view",
                    count=3,
                )
            )
            await db.execute(
                VIEWS.insert().values(
                    session_id="view-1",
                    viewer_id="root",
                    person_id="member",
                    person_principal_id=self.member,
                    person_name="Member",
                    workspace_id=WS,
                    workspace_name="Pricing",
                    container=self.before,
                    group_ids="[]",
                    started_at=NOW,
                    ends_at=NOW + timedelta(hours=1),
                )
            )
            await db.commit()


@pytest.fixture
def world(nexus_iam: NexusIam) -> World:
    return World(nexus_iam)


class FakeActivityLog:
    def __init__(self) -> None:
        self.events: list[Any] = []

    def record(self, event: Any) -> None:
        self.events.append(event)


@asynccontextmanager
async def _service(sessions, *, access=None, rows=None, activity=None):
    async with sessions() as db:
        yield (
            WorkspaceMoveService(
                rows or WorkspaceMoveRowsSql(db),
                access or WorkspaceMoveAccessIam(),
                LocalMoveCaches(),
                activity or ActivityLogMoveActivity(FakeActivityLog()),
                clock=lambda: NOW,
            ),
            db,
        )


# -- what a test compares ------------------------------------------------------------


def _iam_state(iam: Any) -> tuple:
    store = iam.store
    return (
        sorted((c.service, c.type, c.id, c.parent) for c in store.list_containers()),
        sorted(
            (p.id, p.name, p.owner_scope, p.parent_id or "", json.dumps(_doc(p), sort_keys=True))
            for p in _policies(store)
        ),
        sorted((a.policy_id, a.principal_id, a.scope or "") for a in store.list_attachments()),
        sorted((g.id, g.email, g.policy_id, g.scope or "") for g in store.list_pending_grants()),
        sorted(
            (group.id, member)
            for group in _groups(store)
            for member in store.list_group_members(group.id)
        ),
    )


def _groups(store: Any) -> list[Any]:
    found: list[Any] = []
    after = None
    while True:
        page = store.list_principals("group", limit=1000, after=after)
        found += page.items
        if not page.next_after:
            return found
        after = page.next_after


def _policies(store: Any) -> list[Any]:
    found: list[Any] = []
    after = None
    while True:
        page = store.list_policies(limit=1000, after=after)
        found += page.items
        if not page.next_after:
            return found
        after = page.next_after


def _doc(policy: Any) -> Any:
    document = policy.document
    return document.to_dict() if hasattr(document, "to_dict") else document


async def _db_state(sessions) -> tuple:
    async with sessions() as db:
        workspaces = (
            await db.execute(select(WorkspaceModel.id, WorkspaceModel.organization_id))
        ).all()
        defaults = (await db.execute(select(ContainerDefaultModel.container))).all()
        invitations = (
            await db.execute(
                select(
                    InvitationModel.id,
                    InvitationModel.status,
                    InvitationModel.workspace_id,
                    InvitationModel.workspace_role,
                    InvitationModel.grant_ids,
                    InvitationModel.policy_ids,
                ).order_by(InvitationModel.id)
            )
        ).all()
        views = (await db.execute(select(VIEWS.c.session_id, VIEWS.c.ended_at))).all()
    return (
        [tuple(r) for r in workspaces],
        [tuple(r) for r in defaults],
        [tuple(r) for r in invitations],
        [tuple(r) for r in views],
    )


async def _state(world: World, sessions) -> tuple:
    return _iam_state(world.iam), await _db_state(sessions)


# -- the plan ------------------------------------------------------------------------


async def test_the_plan_names_what_the_move_changes_and_changes_nothing(world, sessions):
    await world.rows(sessions)
    before = await _state(world, sessions)
    async with _service(sessions) as (service, _db):
        plan = await service.plan(WS, O2, "boss")

    assert plan.allowed and plan.blockers == ()
    assert plan.from_organization == O1 and plan.workspace_name == "Pricing"
    assert plan.dropped == (OfferItem("org_files", "read"),)
    assert OfferItem("features", "files") in plan.trimmed
    assert OfferItem("agents", "shared/*") in plan.trimmed
    assert all(item.item != "acme/Pricer" for item in plan.trimmed)
    assert [(d.policy_id, d.principal_id, d.scope) for d in plan.detached] == [
        (world.org_policy.id, world.member, world.before)
    ]
    assert plan.invitations == (
        CancelledInvitation("inv-ws", "new@example.org", True),
        CancelledInvitation("inv-both", "both@example.org", False),
    )
    assert plan.skills_kept == (KeptSkill("sk-1", "Quote"),)
    assert plan.analytics_history is True and plan.active_views == 1
    # An admin of org-1 alone reaches ws-1 through that role: the move takes it away.
    # Not the owner of both, not the platform admin, not the workspace's own member.
    assert plan.losing == (LosingPerson("half", "Half", "half@example.org", "admin"),)
    assert plan.to_dict()["allowed"] is True
    assert await _state(world, sessions) == before


@pytest.mark.parametrize(
    "workspace, to, caller, blocker",
    [
        ("ws-none", O2, "boss", UNKNOWN_WORKSPACE),
        (WS, O2, "half", FORBIDDEN),
        (WS, O2, "stranger", FORBIDDEN),
        (WS, O1, "boss", SAME_ORGANIZATION),
        (WS, "org-gone", "root", UNKNOWN_ORGANIZATION),
        (WS, O3, "root", ORGANIZATION_NOT_READY),
    ],
)
async def test_a_blocked_plan_names_its_blocker(world, sessions, workspace, to, caller, blocker):
    await world.rows(sessions)
    async with _service(sessions) as (service, _db):
        plan = await service.plan(workspace, to, caller)
        assert plan.blockers == (blocker,) and not plan.allowed
        with pytest.raises(WorkspaceMoveRefused) as refused:
            await service.move(workspace, to, caller)
    assert refused.value.reason == blocker


async def test_a_caller_who_may_not_move_it_learns_nothing_of_it(world, sessions):
    await world.rows(sessions)
    async with _service(sessions) as (service, _db):
        plan = await service.plan(WS, O2, "half")
    assert plan.from_organization is None and plan.workspace_name is None
    assert plan.dropped == plan.trimmed == plan.detached == plan.invitations == ()
    assert plan.losing == ()


# -- the move ------------------------------------------------------------------------


async def test_the_move_changes_iam_the_rows_and_the_caches(world, sessions):
    await world.rows(sessions)
    log = FakeActivityLog()
    async with _service(sessions, activity=ActivityLogMoveActivity(log)) as (service, _db):
        moved = await service.move(WS, O2, "boss")

    assert (moved.before, moved.after) == (world.before, world.after)
    iam = world.iam
    with as_service_account("api"):
        assert iam.container(SERVICE, WORKSPACE, WS) == world.after
        access = iam.get_policy(world.record.access_policy_id)
        # The member keeps the workspace: its role was rebased with it.
        roles = {(a.policy_id, a.scope) for a in iam.list_attachments(principal_id=world.member)}
    assert ("builtin.member", world.after) in roles
    assert (world.org_policy.id, world.after) not in roles
    assert access.parent_id == world.o2_access and access.owner_scope == world.after
    offer = offer_of(access.document)
    assert offer.org_files is None and offer.features == {"chat"}
    assert offer.agents == {("acme", "Pricer")}
    assert iam.store.get_pending_grant(world.grant_ws.id) is None
    assert iam.store.get_pending_grant(world.grant_ws2.id) is None
    assert iam.store.get_pending_grant(world.grant_org.id) is not None

    workspaces, defaults, invitations, views = await _db_state(sessions)
    assert workspaces == [(WS, O2)]
    assert defaults == [(world.after,)]
    assert invitations == [
        ("inv-both", "pending", None, None, json.dumps([world.grant_org.id]), None),
        ("inv-ws", "revoked", WS, "member", "[]", None),
    ]
    assert views == [("view-1", NOW)]

    record = await CONTAINER_DEFAULTS.record_of(world.after)
    assert record is not None and record.container == world.after
    assert await CONTAINER_DEFAULTS.record_of(world.before) is None
    assert [e.event_type for e in log.events] == [MOVED_EVENT]
    assert log.events[0].attributes["to_organization"] == O2
    # The person the move took out is kept, a member of the workspace in org-2.
    assert moved.kept == ("half",)
    assert log.events[0].attributes["kept"] == ["half"]
    assert await MEMBERSHIPS.role_at("half", world.after) == "member"
    assert await MEMBERSHIPS.role_at("half", org_container(O2)) is None


async def test_the_people_a_move_takes_out_are_kept_as_asked(world, sessions):
    await world.rows(sessions)
    async with _service(sessions) as (service, _db):
        moved = await service.move(WS, O2, "boss", keep=[])
    assert moved.kept == ()
    assert await MEMBERSHIPS.role_at("half", world.after) is None
    # Someone not listed is never kept: the move adds no one else.
    async with _service(sessions) as (service, _db):
        back = await service.move(WS, O1, "root", keep=["stranger"])
    assert back.kept == ()
    assert await MEMBERSHIPS.role_at("stranger", world.before) is None


async def test_another_api_process_forgets_the_workspace_it_remembered(world, sessions):
    """Two API processes on one broadcast: the move is made in this one. The other
    remembered the defaults record under the old name and a miss under the new one;
    it reads the record under the new name at once, not after ``MISS_SECONDS``, and
    drops the workspace's container and every offer it had read."""
    await world.rows(sessions)
    bus = LocalBroadcast()
    other = CacheInvalidation(bus)
    other_defaults = ContainerDefaults(session_factory=sessions)
    other.on(DEFAULTS_CHANNEL, other_defaults._drop)
    told: dict[str, list[str | None]] = {CHANNEL_WORKSPACES: [], CHANNEL_OFFERS: []}
    for channel, keys in told.items():
        other.on(channel, keys.append)
    assert (await other_defaults.record_of(world.before)) is not None
    assert await other_defaults.record_of(world.after) is None  # a miss, kept 60 s

    with use_coordination(broadcast=bus):
        async with _service(sessions) as (service, _db):
            await service.move(WS, O2, "boss")

    assert await other_defaults.record_of(world.before) is None
    record = await other_defaults.record_of(world.after)
    assert record is not None and record.container == world.after
    assert told == {CHANNEL_WORKSPACES: [WS], CHANNEL_OFFERS: [None]}


async def test_the_platform_admin_moves_it_and_it_moves_back(world, sessions):
    await world.rows(sessions)
    async with _service(sessions) as (service, _db):
        await service.move(WS, O2, "root")
    async with _service(sessions) as (service, _db):
        back = await service.move(WS, O1, "root")
    assert back.after == world.before
    assert (await _db_state(sessions))[0] == [(WS, O1)]


async def test_a_lost_activity_record_leaves_the_move_made(world, sessions):
    await world.rows(sessions)

    class Broken:
        def record(self, event):
            raise RuntimeError("the log is down")

    async with _service(sessions, activity=ActivityLogMoveActivity(Broken())) as (service, _):
        await service.move(WS, O2, "boss")
    assert (await _db_state(sessions))[0] == [(WS, O2)]


# -- a failure at each step ----------------------------------------------------------

ACCESS_STEPS = ("move_container", "apply", "keep", "drop_grants")
ROW_STEPS = ("set_organization", "move_defaults", "end_views", "cancel_invitation", "commit")


def _failing(target: Any, step: str, *, before: bool) -> None:
    """Make ``target.step`` fail: after doing its work (``before`` False), so the undo
    has something to undo, or before it (the commit)."""
    real = getattr(target, step)

    async def failing(*args, **kwargs):
        if not before:
            await real(*args, **kwargs)
        raise RuntimeError(f"{step} failed")

    setattr(target, step, failing)


@pytest.mark.parametrize("step", ACCESS_STEPS + ROW_STEPS)
async def test_a_failure_at_any_step_leaves_everything_as_it_was(world, sessions, step):
    await world.rows(sessions)
    before = await _state(world, sessions)
    access = WorkspaceMoveAccessIam()
    async with sessions() as db:
        rows = WorkspaceMoveRowsSql(db)
        target = access if step in ACCESS_STEPS else rows
        _failing(target, step, before=step == "commit")
        log = FakeActivityLog()
        service = WorkspaceMoveService(
            rows, access, LocalMoveCaches(), ActivityLogMoveActivity(log), clock=lambda: NOW
        )
        with pytest.raises(WorkspaceMoveRefused) as refused:
            await service.move(WS, O2, "boss")

    assert refused.value.reason.startswith("move_failed")
    assert await _state(world, sessions) == before
    with as_service_account("api"):
        assert world.iam.container(SERVICE, WORKSPACE, WS) == world.before
        assert world.iam.container(SERVICE, ORGANIZATION, O2) is not None
    record = await CONTAINER_DEFAULTS.record_of(world.before)
    assert record is not None and record.container == world.before
    assert log.events == []


CREATED = "http://ontology.naas.ai/Pricing"


def _reads_ontologies(world: World, refs: set[str]) -> None:
    """org-2 names one module file; ws-1 reads ``refs``. As ``api``, as Nexus gives."""
    iam = world.iam
    with as_service_account("api"):
        widen_org(iam, world.o2, Offer(ontologies=frozenset({"core:bfo.ttl"})))
        policy = iam.get_policy(world.record.access_policy_id)
        offer = replace(offer_of(policy.document), ontologies=frozenset(refs))
        iam.update_policy(
            policy.id,
            expected_revision=policy.revision,
            document=with_offer(policy.document, offer),
        )


def _ontologies(world: World, policy_id: str) -> frozenset[str]:
    with as_service_account("api"):
        return offer_of(world.iam.get_policy(policy_id).document).ontologies


async def test_the_created_ontologies_it_reads_follow_it_into_the_new_organization(world, sessions):
    """A created ontology (an IRI) is opened in org-2's access, as giving one does
    (#2295); a module file org-2 does not name is trimmed."""
    await world.rows(sessions)
    _reads_ontologies(world, {CREATED, "core:iao.ttl"})
    async with _service(sessions) as (service, _db):
        plan = await service.plan(WS, O2, "boss")
    assert OfferItem("ontologies", "core:iao.ttl") in plan.trimmed
    assert all(item.item != CREATED for item in plan.trimmed)
    async with _service(sessions) as (service, _db):
        await service.move(WS, O2, "boss")
    assert _ontologies(world, world.record.access_policy_id) == {CREATED}
    assert _ontologies(world, world.o2_access) == {"core:bfo.ttl", CREATED}


async def test_a_failed_move_closes_again_what_it_opened_in_the_new_organization(world, sessions):
    await world.rows(sessions)
    _reads_ontologies(world, {CREATED})
    access = WorkspaceMoveAccessIam()
    _failing(access, "drop_grants", before=False)
    async with _service(sessions, access=access) as (service, _db):
        with pytest.raises(WorkspaceMoveRefused):
            await service.move(WS, O2, "boss")
    assert _ontologies(world, world.o2_access) == {"core:bfo.ttl"}
    assert _ontologies(world, world.record.access_policy_id) == {CREATED}


async def test_a_workspace_in_no_organization_is_moved_by_the_platform_admin_only(world, sessions):
    record = world.nexus.grouped_workspace(None, "ws-p", offer=Offer.of(features=["chat"]))
    await world.rows(sessions)
    async with sessions() as db:
        db.add(WorkspaceModel(id="ws-p", name="Lone", slug="ws-p", owner_id="boss"))
        db.add(
            ContainerDefaultModel(
                container=record.container,
                access_policy_id=record.access_policy_id,
                members_group_id=record.members_group_id,
                admins_group_id=record.admins_group_id,
            )
        )
        await db.commit()
    async with _service(sessions) as (service, _db):
        assert (await service.plan("ws-p", O2, "boss")).blockers == (FORBIDDEN,)
        plan = await service.plan("ws-p", O2, "root")
        assert plan.allowed and plan.from_organization is None and plan.dropped == ()
        moved = await service.move("ws-p", O2, "root")
    assert moved.before == record.container
    assert moved.after == f"{org_container(O2)}/{record.container.removeprefix('abi:')}"
    with as_service_account("api"):
        access = world.iam.get_policy(record.access_policy_id)
    assert access.parent_id == world.o2_access
    assert offer_of(access.document).features == {"chat"}
