"""The move of the levels into each organization (#905, ``org_levels``).

An install from before #905: the platform's "Members" and "Viewers" are the level
groups of every organization at once (marked, holding the level at
``${my workspaces}`` and the model sets). Bob is a Member who works in a workspace of
org-a and in one of org-b; Vera is a Viewer in a workspace of org-b and in a
workspace in no organization; Omar is a Member who works nowhere. After the move each
person is in the level groups of their organizations, the platform's two hold the
models only, and every decision is what it was. A second run changes nothing."""

from __future__ import annotations

import contextlib
import io

import pytest
import pytest_asyncio
from naas_abi.apps.nexus.apps.api.app.core import database
from naas_abi.apps.nexus.apps.api.app.services.iam import org_levels
from naas_abi.apps.nexus.apps.api.app.services.iam.levels import (
    LEVELS,
    MEMBER,
    MEMBER_MODELS,
    MEMBERS,
    VIEWER,
    VIEWER_MODELS,
    VIEWERS,
    convert_platform_groups,
    models_moved,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import MEMBERSHIPS
from naas_abi.apps.nexus.apps.api.app.services.iam.names import nexus_resource, org_container
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi_core.engine.call_context import as_service_account, use_call_context
from naas_abi_core.services.iam import roles
from naas_abi_core.services.iam.names import MY_CONTAINERS_SCOPE
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

PEOPLE = ("bob", "vera", "omar", "stranger")
MODEL = "abi:model_registry:model/acme-large"


def _before_905(world) -> None:
    """The platform's groups as #1585 made them: level groups of every organization,
    their level held at ``${my workspaces}``, named "Members" and "Viewers". Bob is a
    Member who works in ws-a and ws-b, Vera a Viewer in ws-b and ws-c, Omar a Member
    who works nowhere."""
    levels = LEVELS.get(world.iam)
    with as_service_account("api"):
        for group_id, name, role, policy in (
            (levels.members, MEMBERS, roles.MEMBER, levels.member_access),
            (levels.viewers, VIEWERS, roles.VIEWER, levels.viewer_access),
        ):
            world.iam.mark_group(group_id, level=True)
            world.iam.update_group(group_id, name=name)
            world.iam.attach_policy(role, group_id, MY_CONTAINERS_SCOPE)
            world.iam.attach_policy(policy, group_id, MY_CONTAINERS_SCOPE)
        for person, level, where in (
            ("bob", levels.members, (world.wa, world.wb)),
            ("vera", levels.viewers, (world.wb, world.wc)),
            ("omar", levels.members, ()),
        ):
            principal = world.principal(person)
            for record in where:
                world.iam.add_group_member(str(record.members_group_id), principal)
            world.iam.add_group_member(level, principal)
    LEVELS.forget()


@pytest.fixture
def world():
    nexus = NexusIam(features_with_roles=False)
    with nexus.installed():
        nexus.grouped_org("org-a", "Org A")
        nexus.grouped_org("org-b", "Org B")
        nexus.wa = nexus.grouped_workspace("org-a", "ws-a", "Alpha")  # type: ignore[attr-defined]
        nexus.wb = nexus.grouped_workspace("org-b", "ws-b", "Beta")  # type: ignore[attr-defined]
        nexus.wc = nexus.grouped_workspace(None, "ws-c", "Solo")  # type: ignore[attr-defined]
        for person in PEOPLE:
            nexus.user(person)
        _before_905(nexus)
        assert not models_moved(nexus.iam, LEVELS.get(nexus.iam))
        yield nexus


def _decisions(world) -> dict[tuple[str, str, str], bool]:
    """Each person's decisions on what a level gives, in each workspace, the
    organizations, and the models."""
    asked: list[tuple[str, str]] = [
        ("model_registry:Chat", MODEL),
        ("model_registry:Embed", MODEL),
    ]
    for record in (world.wa, world.wb, world.wc):
        container = record.container
        file = nexus_resource("file", container=container, id=["notes.md"])
        asked += [
            ("nexus:GetFile", file),
            ("nexus:PutFile", file),
            ("nexus:GetWorkspace", container),
            ("nexus:UpdateWorkspace", container),
            ("nexus:UseFeature", f"{container}/nexus:feature/chat"),
            ("nexus:UseFeature", f"{container}/nexus:feature/apps"),
        ]
    for org in ("org-a", "org-b"):
        asked.append(("nexus:GetOrganization", org_container(org)))
    found = {}
    for person in PEOPLE:
        with use_call_context(NexusIam.context(person)):
            for action, resource in asked:
                found[(person, action, resource)] = world.iam.authorize(action, resource).allowed
    return found


def _group_names(world, levels) -> tuple[str, str]:
    with as_service_account("api"):
        return world.iam.get_group(levels.members).name, world.iam.get_group(levels.viewers).name


def test_the_move_keeps_every_decision_and_makes_the_levels_each_organizations(world):
    before = _decisions(world)
    file_b = nexus_resource("file", container=world.wb.container, id=["notes.md"])
    assert before[("bob", "nexus:PutFile", file_b)]
    assert not before[("vera", "nexus:PutFile", file_b)]
    levels = LEVELS.get(world.iam)

    done = convert_platform_groups(world.iam, levels)

    world.iam.invalidate()
    assert _decisions(world) == before
    org_a, org_b = org_container("org-a"), org_container("org-b")
    bob, vera, omar = (world.principal(p) for p in ("bob", "vera", "omar"))
    assert sorted(done.joined) == sorted(
        [
            (bob, org_a, MEMBER),
            (bob, org_b, MEMBER),
            (vera, org_b, VIEWER),
            (vera, world.wc.container, VIEWER),
        ]
    )
    assert done.nowhere == [omar]
    assert models_moved(world.iam, levels)
    assert _group_names(world, levels) == (MEMBER_MODELS, VIEWER_MODELS)
    with as_service_account("api"):
        held = {
            (a.policy_id, a.scope)
            for g in (levels.members, levels.viewers)
            for a in world.iam.list_attachments(principal_id=g)
        }
    assert not any(scope == MY_CONTAINERS_SCOPE for _policy, scope in held)


@pytest.mark.asyncio
async def test_each_level_is_then_changed_in_its_organization_alone(world):
    convert_platform_groups(world.iam, LEVELS.get(world.iam))
    await MEMBERSHIPS.set_level("bob", VIEWER, top=org_container("org-a"), by=None)
    assert await MEMBERSHIPS.level_of("bob", world.wa.container) == VIEWER
    assert await MEMBERSHIPS.level_of("bob", world.wb.container) == MEMBER
    # Still a Member somewhere: the member models stay his.
    levels = LEVELS.get(world.iam)
    with as_service_account("api"):
        assert world.principal("bob") in world.iam.list_group_members(levels.members)
    await MEMBERSHIPS.set_level("bob", VIEWER, top=org_container("org-b"), by=None)
    with as_service_account("api"):
        assert world.principal("bob") not in world.iam.list_group_members(levels.members)
        assert world.principal("bob") in world.iam.list_group_members(levels.viewers)


@pytest_asyncio.fixture
async def started_db(tmp_path, monkeypatch):
    """nexus.db built from every migration, as a start builds it."""
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'nexus.db'}")
    monkeypatch.setattr(database, "async_engine", engine)
    monkeypatch.setattr(database, "_is_sqlite", True)
    with contextlib.redirect_stdout(io.StringIO()):
        await database.init_db()
    async with AsyncSession(engine) as session:
        yield session
    await engine.dispose()


async def _record(db, name: str) -> None:
    await db.execute(text("INSERT INTO iam_migrations (name) VALUES (:n)"), {"n": name})
    await db.commit()


async def _report(db, name: str) -> str | None:
    return (
        await db.execute(text("SELECT report FROM iam_migrations WHERE name = :n"), {"n": name})
    ).scalar_one_or_none()


@pytest.mark.asyncio
async def test_the_start_waits_for_the_access_move_then_moves_once(world, started_db):
    before = _decisions(world)
    db = started_db
    assert await org_levels.migrate(db, iam=world.iam) is None
    assert await _report(db, org_levels.MIGRATION_NAME) is None
    assert not models_moved(world.iam, LEVELS.get(world.iam))

    await _record(db, org_levels.AFTER)
    done = await org_levels.migrate(db, iam=world.iam)
    assert done is not None and len(done.joined) == 4
    assert await _report(db, org_levels.MIGRATION_NAME) is not None

    groups_after = {p: {str(g.id) for g in _groups(world, p)} for p in PEOPLE}
    assert await org_levels.migrate(db, iam=world.iam) is None
    assert {p: {str(g.id) for g in _groups(world, p)} for p in PEOPLE} == groups_after
    world.iam.invalidate()
    assert _decisions(world) == before


def _groups(world, person: str):
    with as_service_account("api"):
        return world.iam.list_principal_groups(world.principal(person))


def test_a_new_install_has_the_models_groups_at_once():
    """Nobody relies on the platform's groups as levels: made the models' at once."""
    nexus = NexusIam(features_with_roles=False)
    with nexus.installed():
        levels = LEVELS.get(nexus.iam)
        assert models_moved(nexus.iam, levels)
        assert _group_names(nexus, levels) == (MEMBER_MODELS, VIEWER_MODELS)


def _level_groups_of(world, top: str) -> list:
    with as_service_account("api"):
        return [
            g
            for g in world.iam.list_groups(scope=top, limit=500).items
            if g.owner_scope == top and g.level_group and g.status != "deleted"
        ]


def test_two_workers_making_an_organizations_levels_agree_on_one_group_each():
    """Worker A made "Members" a moment ago and has not attached its role yet: worker B
    adopts it (by owner, marker and name), never a second one. Both then hold the same
    groups, and the role and level policy are attached once (#905, review)."""
    from naas_abi.apps.nexus.apps.api.app.services.iam.levels import ensure_top_levels

    nexus = NexusIam(features_with_roles=False)
    with nexus.installed():
        nexus.grouped_org("org-a", "Org A")
        top = org_container("org-a")
        levels = LEVELS.get(nexus.iam)
        with as_service_account("api"):
            half_made = nexus.iam.create_group(MEMBERS, scope=top, level=True)
        found = ensure_top_levels(nexus.iam, top, levels)
        again = ensure_top_levels(nexus.iam, top, levels)
        assert found == again and found.members == str(half_made.id)
        assert sorted(g.name for g in _level_groups_of(nexus, top)) == [MEMBERS, VIEWERS]
        with as_service_account("api"):
            held = [
                (a.policy_id, a.scope)
                for a in nexus.iam.list_attachments(principal_id=found.members)
            ]
        assert sorted(held) == sorted(
            [(roles.MEMBER, MY_CONTAINERS_SCOPE), (levels.member_access, MY_CONTAINERS_SCOPE)]
        )


@pytest.mark.asyncio
async def test_a_duplicate_level_group_is_merged_into_the_oldest():
    """Two "Members" of one organization (a race of before): the newer one's people join
    the oldest, which is the one read and changed, and the newer one goes."""
    from naas_abi.apps.nexus.apps.api.app.services.iam.levels import ensure_top_levels

    nexus = NexusIam(features_with_roles=False)
    with nexus.installed():
        nexus.grouped_org("org-a", "Org A")
        record = nexus.grouped_workspace("org-a", "ws-a", "Alpha")
        nexus.user("bob")
        top = org_container("org-a")
        levels = LEVELS.get(nexus.iam)
        canonical = ensure_top_levels(nexus.iam, top, levels)
        principal = nexus.principal("bob")
        with as_service_account("api"):
            nexus.iam.add_group_member(str(record.members_group_id), principal)
            duplicate = nexus.iam.create_group(MEMBERS, scope=top, level=True)
            nexus.iam.attach_policy(roles.MEMBER, duplicate.id, MY_CONTAINERS_SCOPE)
            nexus.iam.add_group_member(duplicate.id, principal)
        LEVELS.forget_top(top)
        merged = ensure_top_levels(nexus.iam, top, levels)
        assert merged == canonical
        with as_service_account("api"):
            assert principal in nexus.iam.list_group_members(canonical.members)
        assert [g.id for g in _level_groups_of(nexus, top) if g.name == MEMBERS] == [
            canonical.members
        ]
        assert await MEMBERSHIPS.level_of("bob", top) == MEMBER
        await MEMBERSHIPS.set_level("bob", VIEWER, top=top, by=None)
        file = nexus_resource("file", container=record.container, id=["notes.md"])
        with use_call_context(NexusIam.context("bob")):
            assert not nexus.iam.authorize("nexus:PutFile", file).allowed


def test_a_service_account_of_a_platform_level_group_keeps_its_level(world):
    """A service account in the platform's "Members" (a platform group made it a member
    of ws-a): it cannot join an organization's group, so its level is attached to it
    where it applied, ``${my workspaces}``; its decisions stay, and the move lists it
    (#905, review)."""
    from naas_abi_core.engine.call_context import CallContext, Principal

    levels = LEVELS.get(world.iam)
    with as_service_account("engine"):
        bot = world.iam.create_service_account("ci/levels-bot")
    with as_service_account("api"):
        place = world.iam.create_group("bot place", membership_of=world.wa.container)
        world.iam.add_group_member(place.id, bot.id)
        world.iam.add_group_member(levels.members, bot.id)
    file = nexus_resource("file", container=world.wa.container, id=["notes.md"])

    def writes() -> bool:
        with use_call_context(CallContext(principal=Principal(id=bot.id, kind="service_account"))):
            return world.iam.authorize("nexus:PutFile", file).allowed

    assert writes()
    done = convert_platform_groups(world.iam, levels)
    world.iam.invalidate()
    assert writes()
    assert done.accounts == [(bot.id, MEMBER)]
