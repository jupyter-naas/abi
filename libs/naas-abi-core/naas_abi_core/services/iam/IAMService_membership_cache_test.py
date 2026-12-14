"""Who is in which group, read through the service's caches (#1850).

A workspace's people list reads the members of its groups (with when they
joined), the groups of each person, and the membership groups of a container on
every call. They are now kept like the records of #1833: dropped by every change
made through the service (``invalidate``), and when the store's revision moved,
compared at most every ``revision_check_seconds`` before a cached one is served;
never kept longer than ``cache_ttl_seconds``. Each call is still decided for its
caller: only who is in which group is shared.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from typing import Any

import pytest

from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam.adapters.secondary.IAMStorePostgreSQL import (
    IAMStorePostgreSQL,
)
from naas_abi_core.services.iam.adapters.secondary.IAMStoreSQLite import IAMStoreSQLite
from naas_abi_core.services.iam.IAMPorts import (
    IAMNotFoundError,
    PermissionDeniedError,
)
from naas_abi_core.services.iam.IAMService import IAMService
from naas_abi_core.services.iam.tests.iam_harness import (
    ACTIVITY_LOG,
    NEXUS,
    TRIPLE_STORE,
    IAMHarness,
)

QUERY = "triple_store:Query"
# The store's reads of who is in which group.
MEMBERSHIP_READS = (
    "list_group_members",
    "group_member_dates",
    "group_member_dates_of",
    "groups_of",
    "groups_of_members",
    "memberships_of",
    "membership_groups",
)


def _counting(monkeypatch, store, service: IAMService | None = None) -> dict[str, list]:
    """The store's membership reads from now on, by method, with their arguments.
    ``service``: its caller's (``engine``'s) own subject is read first, so only the
    reads asked count."""
    if service is not None:
        with as_service_account("engine"):
            service.authorize(QUERY, "warm")
    calls: dict[str, list] = {}
    for name in MEMBERSHIP_READS:
        original = getattr(store, name)

        def counting(*args, _name=name, _original=original, **kwargs):
            calls.setdefault(_name, []).append(args)
            return _original(*args, **kwargs)

        monkeypatch.setattr(store, name, counting)
    return calls


def _service(store, **kwargs) -> IAMService:
    service = IAMService(store, **kwargs)
    service.bootstrap()
    for catalog in (TRIPLE_STORE, ACTIVITY_LOG, NEXUS):
        service._register_catalog(catalog)
    return service


class World:
    """A workspace with two membership groups: bob in ``team``, carol in ``other``."""

    def __init__(self, h: IAMHarness) -> None:
        self.h = h
        self.w1 = h.register("ws-1")
        self.team = h.admin(
            "create_group", "team", scope=self.w1, membership_of=self.w1
        )
        self.other = h.admin(
            "create_group", "other", scope=self.w1, membership_of=self.w1
        )
        self.bob, self.carol = h.user("bob"), h.user("carol")
        h.admin("add_group_member", self.team.id, self.bob.id)
        h.admin("add_group_member", self.other.id, self.carol.id)

    def reads(self, h: IAMHarness | None = None) -> dict[str, Any]:
        """Every read of who is in which group, as the engine (of ``h``: another
        service on the same store)."""
        h = h or self.h
        team, other, bob, carol = (
            self.team.id,
            self.other.id,
            self.bob.id,
            self.carol.id,
        )
        return {
            "list_group_members": h.admin("list_group_members", team),
            "list_group_member_dates": sorted(h.admin("list_group_member_dates", team)),
            "list_groups_member_dates": {
                g: sorted(dates)
                for g, dates in h.admin(
                    "list_groups_member_dates", [team, other]
                ).items()
            },
            "list_principal_groups": [
                g.id for g in h.admin("list_principal_groups", bob)
            ],
            "list_memberships": [
                (m.group_id, m.container) for m in h.admin("list_memberships", bob)
            ],
            "list_memberships_of": {
                p: [(m.group_id, m.container) for m in held]
                for p, held in h.admin("list_memberships_of", [bob, carol]).items()
            },
            "list_container_members": h.admin("list_container_members", self.w1),
            "records.groups_of": h.iam.records.groups_of(bob),
            "records.groups_of_members": h.iam.records.groups_of_members([bob, carol]),
        }


@pytest.fixture
def world(h) -> World:
    return World(h)


@pytest.fixture(params=["sqlite", "postgresql"])
def two(request, tmp_path) -> Iterator[tuple[IAMHarness, IAMHarness]]:
    """Two services on one database, each with its own connection, as two API
    workers: neither hears of the other's changes but through the store's
    revision. The second checks it every 50 ms."""
    if request.param == "sqlite":
        path = str(tmp_path / "iam.sqlite")

        def make() -> Any:
            return IAMStoreSQLite(path)
    else:
        dsn, name = request.getfixturevalue("schema")

        def make() -> Any:
            return IAMStorePostgreSQL(dsn, name)

    first = _service(make())
    second = IAMService(make(), revision_check_seconds=0.05)
    try:
        yield IAMHarness(first), IAMHarness(second)
    finally:
        first.close()
        second.close()


def _past_the_revision_check() -> None:
    time.sleep(0.1)


# -- repeated reads read the store once ---------------------------------------------


def test_membership_reads_read_again_make_no_store_read(world, h, monkeypatch):
    first = world.reads()
    assert first["list_group_members"] == [world.bob.id]
    assert first["list_container_members"] == sorted([world.bob.id, world.carol.id])
    assert first["records.groups_of"] == [world.team.id]
    calls = _counting(monkeypatch, h.iam.store, h.iam)
    for _ in range(3):
        assert world.reads() == first
    assert calls == {}


def test_membership_reads_after_invalidate_read_the_store_once(world, h, monkeypatch):
    first = world.reads()
    h.iam.invalidate()
    calls = _counting(monkeypatch, h.iam.store, h.iam)
    assert world.reads() == first
    cold = {name: len(args) for name, args in calls.items()}
    assert cold, "a cold read reads the store"
    assert world.reads() == first
    assert {name: len(args) for name, args in calls.items()} == cold


def test_a_batch_reads_only_the_groups_and_members_not_cached(world, h, monkeypatch):
    calls = _counting(monkeypatch, h.iam.store, h.iam)
    h.admin("list_group_members", world.team.id)
    h.admin("list_groups_member_dates", [world.team.id, world.other.id])
    h.admin("list_groups_member_dates", [world.team.id, world.other.id])
    assert calls == {
        "group_member_dates": [(world.team.id,)],
        "group_member_dates_of": [([world.other.id],)],
    }
    calls.clear()
    h.iam.records.groups_of(world.bob.id)
    h.iam.records.groups_of_members([world.bob.id, world.carol.id])
    h.admin("list_memberships_of", [world.bob.id, world.carol.id])
    assert calls == {
        "groups_of": [(world.bob.id,)],
        "groups_of_members": [([world.carol.id],)],
    }


def test_one_store_read_for_many_concurrent_readers(world, h, monkeypatch):
    """Single flight: the callers asking while a group's members are read wait for
    that read."""
    h.iam.invalidate()
    with as_service_account("engine"):
        h.iam.authorize(QUERY, "warm")  # the caller's own subject
    original = h.iam.store.group_member_dates
    started, release = threading.Event(), threading.Event()
    reads: list[str] = []

    def slow(group_id):
        reads.append(group_id)
        started.set()
        assert release.wait(5)
        return original(group_id)

    monkeypatch.setattr(h.iam.store, "group_member_dates", slow)
    got: list[list[str]] = []

    def read() -> None:
        with as_service_account("engine"):
            got.append(h.iam.list_group_members(world.team.id))

    threads = [threading.Thread(target=read) for _ in range(5)]
    threads[0].start()
    assert started.wait(5)
    for thread in threads[1:]:
        thread.start()
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        with h.iam._group_members._lock:
            flight = h.iam._group_members._flights.get(world.team.id)
            if flight is not None and flight.waiters >= 4:
                break
        time.sleep(0.001)
    release.set()
    for thread in threads:
        thread.join(5)
    assert got == [[world.bob.id]] * 5
    assert reads == [world.team.id]


# -- each caller is still decided ---------------------------------------------------


def test_cached_memberships_are_still_decided_for_each_caller(world, h):
    world.reads()  # cached, as the engine
    eve = h.user("eve")
    with h.as_(eve):
        with pytest.raises((PermissionDeniedError, IAMNotFoundError)):
            h.iam.list_group_members(world.team.id)
        with pytest.raises((PermissionDeniedError, IAMNotFoundError)):
            h.iam.list_group_member_dates(world.team.id)
        assert h.iam.list_groups_member_dates([world.team.id, world.other.id]) == {}
        assert h.iam.list_principal_groups(world.bob.id) == []
        assert h.iam.list_memberships(world.bob.id) == []
        assert h.iam.list_memberships_of([world.bob.id, world.carol.id]) == {
            world.bob.id: [],
            world.carol.id: [],
        }
        assert h.iam.list_container_members(world.w1) == []
    # And the engine still reads them all.
    assert h.admin("list_container_members", world.w1) == sorted(
        [world.bob.id, world.carol.id]
    )


# -- a change made here is seen at once ---------------------------------------------


def test_a_member_added_or_removed_here_is_seen_at_once(world, h):
    world.reads()
    team, bob, carol = world.team.id, world.bob.id, world.carol.id
    h.admin("add_group_member", team, carol)
    assert h.admin("list_group_members", team) == sorted([bob, carol])
    assert carol in h.admin("list_group_member_dates", team)
    assert carol in h.admin("list_groups_member_dates", [team])[team]
    assert team in [g.id for g in h.admin("list_principal_groups", carol)]
    assert team in h.iam.records.groups_of(carol)
    assert team in h.iam.records.groups_of_members([carol])[carol]
    assert team in [m.group_id for m in h.admin("list_memberships", carol)]

    h.admin("remove_group_member", team, bob)
    assert h.admin("list_group_members", team) == [carol]
    assert h.admin("list_principal_groups", bob) == []
    assert h.admin("list_memberships", bob) == []
    assert h.admin("list_memberships_of", [bob]) == {bob: []}
    assert h.iam.records.groups_of(bob) == []
    assert h.admin("list_container_members", world.w1) == [carol]


def test_a_group_deleted_here_is_seen_at_once(world, h):
    world.reads()
    h.admin("delete_group", world.team.id)
    assert h.admin("list_principal_groups", world.bob.id) == []
    assert h.admin("list_memberships", world.bob.id) == []
    assert h.iam.records.groups_of(world.bob.id) == []
    assert h.admin("list_container_members", world.w1) == [world.carol.id]


def test_a_principal_deleted_here_leaves_its_groups_at_once(world, h):
    world.reads()
    h.admin("delete_principal", world.bob.id)
    assert h.admin("list_group_members", world.team.id) == []
    assert h.iam.records.groups_of(world.bob.id) == []
    assert h.admin("list_container_members", world.w1) == [world.carol.id]


def test_a_container_change_here_is_seen_at_once(world, h):
    world.reads()
    # The group is no longer a membership group of the workspace.
    h.admin("mark_group", world.team.id, membership_of=None)
    assert h.admin("list_memberships", world.bob.id) == []
    assert h.admin("list_container_members", world.w1) == [world.carol.id]
    # The workspace is deleted: no group is a membership group of it.
    with as_service_account("api"):  # Nexus deletes its workspaces
        h.iam.delete_container("nexus", "workspace", "ws-1")
    assert h.admin("list_container_members", world.w1) == []
    assert h.admin("list_memberships", world.carol.id) == []


def test_invalidate_drops_the_membership_caches(world, h):
    world.reads()
    h.iam.invalidate()
    for cache in (
        h.iam._group_members,
        h.iam._member_groups,
        h.iam._container_groups,
    ):
        assert not cache._entries


# -- a change made by another service is seen after the revision check -------------


def test_another_service_s_membership_changes_are_seen_within_the_check(two):
    here, there = two
    world = World(here)
    team, bob, carol = world.team.id, world.bob.id, world.carol.id
    before = world.reads(there)
    assert before["list_group_members"] == [bob]

    here.admin("add_group_member", team, carol)  # no notice reaches `there`
    _past_the_revision_check()
    assert there.admin("list_group_members", team) == sorted([bob, carol])
    assert team in there.iam.records.groups_of(carol)

    here.admin("remove_group_member", team, bob)
    _past_the_revision_check()
    assert there.admin("list_group_members", team) == [carol]
    assert there.admin("list_principal_groups", bob) == []
    assert there.iam.records.groups_of_members([bob]) == {bob: []}

    here.admin("delete_group", world.other.id)
    _past_the_revision_check()
    held = there.admin("list_memberships_of", [carol])[carol]
    assert [m.group_id for m in held] == [team]
    assert [m.group_id for m in there.admin("list_memberships", carol)] == [team]

    here.admin("mark_group", team, membership_of=None)
    _past_the_revision_check()
    assert there.admin("list_container_members", world.w1) == []
    assert there.admin("list_memberships", carol) == []


def test_another_service_s_change_waits_for_the_revision_check(tmp_path):
    """Within the interval the cached memberships are served (that is the bound),
    and the first read after it is fresh: an add, a removal, a group deleted and a
    container changed."""
    path = str(tmp_path / "iam.sqlite")
    here = IAMHarness(_service(IAMStoreSQLite(path)))
    there = IAMHarness(IAMService(IAMStoreSQLite(path), revision_check_seconds=60))
    try:
        world = World(here)
        team, other = world.team.id, world.other.id
        bob, carol = world.bob.id, world.carol.id
        before = world.reads(there)

        here.admin("add_group_member", team, carol)
        here.admin("remove_group_member", team, bob)
        here.admin("delete_group", other)
        h_dave = here.user("dave")
        here.admin("add_group_member", team, h_dave.id)
        here.admin("mark_group", team, membership_of=None)

        assert world.reads(there) == before  # within 60 s: as it was
        there.iam.refresh_if_changed()  # a change notice, or the next check
        after = world.reads(there)
        assert after["list_group_members"] == sorted([carol, h_dave.id])
        assert after["list_principal_groups"] == []
        assert after["records.groups_of"] == []
        assert after["list_container_members"] == []
        assert after["list_memberships_of"] == {bob: [], carol: []}
    finally:
        here.iam.close()
        there.iam.close()


def test_memberships_are_never_kept_past_the_cache_ttl(world, h, monkeypatch):
    service = IAMService(h.iam.store, cache_ttl_seconds=0.05)  # the store as it is
    calls = _counting(monkeypatch, h.iam.store, service)
    with as_service_account("engine"):
        service.list_group_members(world.team.id)
        service.list_group_members(world.team.id)
        time.sleep(0.1)
        service.list_group_members(world.team.id)
    assert len(calls["group_member_dates"]) == 2


def test_an_unreadable_revision_drops_the_memberships(two, monkeypatch):
    here, there = two
    world = World(here)
    assert there.admin("list_group_members", world.team.id) == [world.bob.id]
    here.admin("add_group_member", world.team.id, world.carol.id)

    def unreadable() -> int:
        raise RuntimeError("store unreachable")

    with monkeypatch.context() as patched:
        patched.setattr(there.iam.store, "revision", unreadable)
        _past_the_revision_check()
        assert there.admin("list_group_members", world.team.id) == sorted(
            [world.bob.id, world.carol.id]
        )


# -- callers cannot change what is cached -------------------------------------------


def test_cached_memberships_cannot_be_changed_by_a_caller(world, h):
    team, bob, carol = world.team.id, world.bob.id, world.carol.id
    first = world.reads()
    h.admin("list_group_members", team).append("usr_intruder")
    h.admin("list_group_member_dates", team).clear()
    h.admin("list_groups_member_dates", [team])[team].clear()
    h.admin("list_principal_groups", bob).clear()
    h.admin("list_memberships", bob).clear()
    h.admin("list_memberships_of", [bob])[bob].clear()
    h.admin("list_container_members", world.w1).clear()
    h.iam.records.groups_of(bob).append("grp_intruder")
    h.iam.records.groups_of_members([bob, carol])[carol].clear()
    assert world.reads() == first
