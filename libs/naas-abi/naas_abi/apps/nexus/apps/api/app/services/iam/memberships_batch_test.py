"""Who holds what, in a bounded number of IAM store reads (#1789).

Under load, listing a workspace's members read each group and each person with
its own SQL query (``members_by_scope`` -> ``_Reading.reached_at`` -> ``get_group``,
one per group attached at ``${my workspaces}``; ``_user_id`` one per person;
``roles_at`` two per person). The reads are now batched: these tests count the SQL
statements the IAM store runs (SQLite, through SQLAlchemy's ``before_cursor_execute``)
on a small and a large world, which must be the same, and check that the batched
reads answer exactly what the one-at-a-time reads answered (the prefetches off).

A real IAM (``NexusIam``) on the SQLite store, an organization with grouped
workspaces (#1585: "<W> workspace", "<W> admins" with ``builtin.admin`` at
``${my workspaces}``), a workspace recorded before #1585 (roles as attachments), a
platform group attached at ``${my workspaces}``, org admins and platform admins.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.iam import memberships as memberships_module
from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import MEMBERSHIPS, _Reading
from naas_abi.apps.nexus.apps.api.app.services.iam.names import org_below, org_container
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam import roles
from naas_abi_core.services.iam.adapters.secondary.IAMStoreSQLite import IAMStoreSQLite
from naas_abi_core.services.iam.names import MY_CONTAINERS_SCOPE
from sqlalchemy import event

ROLES = ("admin", "member", "viewer")


@dataclass
class World:
    nexus: NexusIam
    store: IAMStoreSQLite
    org_id: str
    org: str
    workspaces: list[str]
    legacy: str
    users: list[str]

    @contextmanager
    def statements(self, *, policies: bool = True) -> Iterator[list[str]]:
        """The SQL statements the IAM store runs meanwhile, but the revision
        checks (``iam_state``: time-driven, not read-driven) and SQLite's
        ``BEGIN`` (one per read, already counted by the read); without the policy
        reads when ``policies`` is False (one per distinct policy a list names,
        whatever the number of people)."""
        seen: list[str] = []

        def count(conn, cursor, statement, parameters, context, executemany):
            if "iam_state" in statement or statement.strip().upper() == "BEGIN":
                return
            if not policies and "FROM iam_policies" in statement:
                return
            seen.append(statement)

        engine = self.store._engine
        event.listen(engine, "before_cursor_execute", count)
        try:
            yield seen
        finally:
            event.remove(engine, "before_cursor_execute", count)


@contextmanager
def _world(tmp_path, *, workspaces: int, people: int) -> Iterator[World]:
    store = IAMStoreSQLite(str(tmp_path / f"iam-{uuid.uuid4().hex[:8]}.sqlite"))
    nexus = NexusIam(features_with_roles=False, store=store)
    org_id = f"org-{uuid.uuid4().hex[:6]}"
    with nexus.installed():
        nexus.grouped_org(org_id, "Acme")
        containers = [
            nexus.grouped_workspace(org_id, f"ws-{i}", f"W{i}").container for i in range(workspaces)
        ]
        legacy = nexus.workspace(org_id, "ws-legacy")
        users = [f"u{i:03d}" for i in range(people)]
        for user in users:
            nexus.user(user)
        nexus.platform_admin("root")
        yield World(nexus, store, org_id, org_container(org_id), containers, legacy, users)
    store.close()


async def _populate(world: World) -> None:
    nexus, users, spaces = world.nexus, world.users, world.workspaces
    await MEMBERSHIPS.grant(users[0], "admin", world.org)
    await MEMBERSHIPS.grant(users[1], "member", world.org)
    for i, user in enumerate(users[2:], start=2):
        await MEMBERSHIPS.grant(user, ROLES[i % 3], spaces[i % len(spaces)])
        if i % 4 == 0:
            await MEMBERSHIPS.grant(user, "member", spaces[(i + 1) % len(spaces)])
        if i % 5 == 0:
            nexus.grant(user, ROLES[i % 3], world.legacy)  # a role held directly
    # A platform group whose members are viewers wherever they are members.
    with as_service_account("engine"):
        contractors = nexus.iam.create_group("contractors")
        nexus.iam.attach_policy(roles.VIEWER, contractors.id, MY_CONTAINERS_SCOPE)
        for user in users[3::7]:
            nexus.iam.add_group_member(contractors.id, nexus.principal(user))


async def _reads(world: World) -> dict[str, Any]:
    """Everything the people pages read, keyed by what asked."""
    principals = [world.nexus.principal(u) for u in world.users]
    first = world.workspaces[0]
    return {
        "members": await MEMBERSHIPS.members(first),
        "members-legacy": await MEMBERSHIPS.members(world.legacy),
        "members-below-org": await MEMBERSHIPS.members(org_below(world.org_id)),
        "members-of": await MEMBERSHIPS.members_of([world.org, *world.workspaces]),
        "directory": await MEMBERSHIPS.org_directory(world.org_id),
        "directories": (await MEMBERSHIPS.org_directories()).get(world.org_id),
        "roles-at": await MEMBERSHIPS.roles_at(first, principals),
    }


async def _counts(world: World) -> dict[str, int]:
    principals = [world.nexus.principal(u) for u in world.users]
    first = world.workspaces[0]
    calls = {
        "members": lambda: MEMBERSHIPS.members(first),
        "members-of": lambda: MEMBERSHIPS.members_of([world.org, *world.workspaces]),
        "directory": lambda: MEMBERSHIPS.org_directory(world.org_id),
        "roles-at": lambda: MEMBERSHIPS.roles_at(first, principals),
    }
    found = {}
    for name, call in calls.items():
        await call()  # warm: the caller's own subject, the levels
        _cold_records(world)  # what the batches read, not what IAM keeps (#1833)
        with world.statements(policies=name != "roles-at") as seen:
            await call()
        found[name] = len(seen)
    return found


def _cold_records(world: World) -> None:
    """Drop the principal, attachment and policy records and the group memberships
    IAM keeps (#1833, #1850), not the subjects: the next read reads them from the
    store."""
    iam = world.nexus.iam
    for cache in (
        iam._principals,
        iam._attachments,
        iam._policies,
        iam._group_members,
        iam._member_groups,
        iam._container_groups,
    ):
        cache.clear()


@contextmanager
def _one_at_a_time() -> Iterator[None]:
    """The reads of before #1789: every prefetch off, so each group, member list
    and person is read on its own, lazily, as the code read them then."""
    saved = {
        name: getattr(_Reading, name)
        for name in ("prefetch_groups", "prefetch_members", "prefetch_containers")
    }
    saved_principals = _Reading.prefetch_principals
    saved_roles = memberships_module._prefetch_roles
    for name in saved:
        setattr(_Reading, name, lambda self, ids: None)
    _Reading.prefetch_principals = lambda self, ids: None  # type: ignore[method-assign]
    memberships_module._prefetch_roles = lambda store, ids, records: None
    try:
        yield
    finally:
        for name, original in saved.items():
            setattr(_Reading, name, original)
        _Reading.prefetch_principals = saved_principals  # type: ignore[method-assign]
        memberships_module._prefetch_roles = saved_roles


async def test_the_reads_stay_bounded_whatever_the_number_of_people_and_groups(tmp_path):
    with _world(tmp_path, workspaces=2, people=8) as small:
        await _populate(small)
        few = await _counts(small)
    with _world(tmp_path, workspaces=6, people=40) as large:
        await _populate(large)
        many = await _counts(large)
        with _one_at_a_time():
            before = await _counts(large)
    assert many == few, (few, many)
    assert all(count <= 40 for count in many.values()), many
    # What the one-at-a-time reads cost on the large world: one or more per person
    # and per group, which the batched reads no longer pay.
    # (members: 38 against 13 here; the more groups at ${my workspaces}, the more.)
    assert all(before[name] > 2 * many[name] for name in many), (before, many)
    assert before["roles-at"] > len(large.users) > many["roles-at"], (before, many)


async def test_the_batched_reads_answer_what_the_one_at_a_time_reads_answered(tmp_path):
    with _world(tmp_path, workspaces=5, people=30) as world:
        await _populate(world)
        batched = await _reads(world)
        with _one_at_a_time():
            before = await _reads(world)
    assert batched == before
    # A non-trivial world: group-held roles, levels, joining dates, direct roles.
    members = batched["members"]
    assert {m.role for m in members} >= {"admin", "member", "viewer"}
    assert any(m.since is not None for m in members)
    assert any(m.level is not None for m in members)
    assert batched["members-legacy"] and batched["directory"]
    assert any(len(refs) > 1 for refs in batched["roles-at"].values())


async def test_a_workspace_list_names_its_people_in_one_principal_read(tmp_path):
    """``members`` names each person from one batched principal read: the
    statements that read principals are as many for 3 people as for 25."""
    counts = []
    for people in (3, 25):
        with _world(tmp_path, workspaces=1, people=people) as world:
            for user in world.users:
                await MEMBERSHIPS.grant(user, "member", world.workspaces[0])
            await MEMBERSHIPS.members(world.workspaces[0])
            _cold_records(world)  # what a list reads, not what IAM keeps
            with world.statements() as seen:
                listed = await MEMBERSHIPS.members(world.workspaces[0])
            assert {m.user_id for m in listed} == set(world.users)
            counts.append(len([s for s in seen if "FROM iam_principals" in s]))
    assert counts[0] == counts[1], counts


async def test_a_list_read_again_reads_no_record_from_the_store(tmp_path):
    """IAM keeps the principal, attachment and policy records (#1833): a people list
    read again within the revision check reads none of them; only who is in which
    group, and the registered containers, are read again."""
    records = ("FROM iam_principals WHERE iam_principals.id", "FROM iam_attachments")
    with _world(tmp_path, workspaces=3, people=12) as world:
        await _populate(world)
        principals = [world.nexus.principal(u) for u in world.users]
        first = world.workspaces[0]
        calls = {
            "members": lambda: MEMBERSHIPS.members(first),
            "members-of": lambda: MEMBERSHIPS.members_of([world.org, *world.workspaces]),
            "directory": lambda: MEMBERSHIPS.org_directory(world.org_id),
            "roles-at": lambda: MEMBERSHIPS.roles_at(first, principals),
        }
        for name, call in calls.items():
            before = await call()
            with world.statements() as seen:
                again = await call()
            assert again == before, name
            flat = [" ".join(s.split()) for s in seen]
            read = [s for s in flat if any(r in s for r in records) or "FROM iam_policies" in s]
            assert read == [], (name, read)


# Who is in which group: a group's members, a member's groups (both from
# ``iam_group_members``) and a container's membership groups.
MEMBERSHIP_SQL = ("FROM iam_group_members", "iam_principals.membership_of =")


async def test_a_list_read_again_reads_no_membership_from_the_store(tmp_path):
    """IAM keeps who is in which group (#1850): a people list read again within the
    revision check reads no group member, no member's groups and no container's
    membership groups from the store."""
    with _world(tmp_path, workspaces=3, people=12) as world:
        await _populate(world)
        principals = [world.nexus.principal(u) for u in world.users]
        first = world.workspaces[0]
        calls = {
            "members": lambda: MEMBERSHIPS.members(first),
            "members-of": lambda: MEMBERSHIPS.members_of([world.org, *world.workspaces]),
            "directory": lambda: MEMBERSHIPS.org_directory(world.org_id),
            "roles-at": lambda: MEMBERSHIPS.roles_at(first, principals),
        }
        for name, call in calls.items():
            before = await call()
            with world.statements() as seen:
                again = await call()
            assert again == before, name
            flat = [" ".join(s.split()) for s in seen]
            read = [s for s in flat if any(r in s for r in MEMBERSHIP_SQL)]
            assert read == [], (name, read)
