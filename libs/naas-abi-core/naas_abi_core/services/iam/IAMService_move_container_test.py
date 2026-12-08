"""Moving a container to another parent (``IAMService.move_container``, #1857):
a workspace of org-1 moves to org-2, on each store (memory, SQLite, PostgreSQL
when ``IAM_TEST_POSTGRES_DSN`` is set).

What it holds keeps its access under the new path; org-1's policies stop
reaching it; a refused or failed move changes nothing.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam import roles
from naas_abi_core.services.iam.IAMPorts import (
    MOVE_COUNTS,
    IAMConflictError,
    IAMNotFoundError,
    IAMStore,
    PermissionDeniedError,
    PrincipalRecord,
)
from naas_abi_core.services.iam.IAMService import IAMService
from naas_abi_core.services.iam.names import (
    MY_CONTAINERS_SCOPE,
    PLATFORM,
    container_name,
    resource_name,
)
from naas_abi_core.services.iam.policy import PolicyDocument
from naas_abi_core.services.iam.tests.iam_harness import (
    ACTIVITY_LOG,
    NEXUS,
    TRIPLE_STORE,
    IAMHarness,
    below,
    document,
    org,
    statement,
    workspace,
)

QUERY = "triple_store:Query"
O1, O2 = org("org-1"), org("org-2")
W = workspace("ws-1", "org-1")
W_MOVED = workspace("ws-1", "org-2")
W2 = workspace("ws-2", "org-1")
REFUSED = (IAMNotFoundError, PermissionDeniedError)


def _graph(container: str, graph_id: str = "g-1") -> str:
    return resource_name("triple_store", "graph", graph_id, container=container)


@pytest.fixture(params=["memory", "sqlite", "postgresql"])
def iam(request, tmp_path) -> Iterator[IAMService]:
    store: IAMStore
    if request.param == "memory":
        from naas_abi_core.services.iam.adapters.secondary.IAMStoreMemory import (
            IAMStoreMemory,
        )

        store = IAMStoreMemory()
    elif request.param == "sqlite":
        from naas_abi_core.services.iam.adapters.secondary.IAMStoreSQLite import (
            IAMStoreSQLite,
        )

        store = IAMStoreSQLite(str(tmp_path / "iam.sqlite"))
    else:
        from naas_abi_core.services.iam.adapters.secondary.IAMStorePostgreSQL import (
            IAMStorePostgreSQL,
        )

        dsn, name = request.getfixturevalue("schema")
        store = IAMStorePostgreSQL(dsn, name)
    service = IAMService(store)
    service.bootstrap()
    for catalog in (TRIPLE_STORE, ACTIVITY_LOG, NEXUS):
        service._register_catalog(catalog)
    yield service
    store.close()


@pytest.fixture
def h(iam) -> IAMHarness:
    return IAMHarness(iam)


class World:
    """org-1 with ws-1 and ws-2, org-2 empty. In ws-1: a graph placed by the
    triple store, a membership group and its member, a policy ws-1 owns, an
    org-1 admin reaching it through ``<O1>/*``, and an org-2 admin."""

    def __init__(self, h: IAMHarness) -> None:
        self.h = h
        h.register("ws-1", "org-1")
        h.register("ws-2", "org-1")
        h.register("-", "org-2")
        with as_service_account("engine"):
            h.iam.claim_placement("triple_store", "g-1", W)
            h.iam.claim_placement("triple_store", "g-2", W2)
            self.members = h.iam.create_group(
                "ws-1 workspace", scope=W, membership_of=W
            )
            self.level = h.iam.create_group("members", level=True)
            h.iam.attach_policy(roles.MEMBER, self.level.id, MY_CONTAINERS_SCOPE)
            self.owned = h.iam.create_policy(
                "ws-1 readers",
                document(
                    statement("Allow", [QUERY], ["${scope}/triple_store:graph/*"])
                ),
                scope=W,
            )
            # Owned by ws-1 and naming it outright (given to no one here).
            self.named = h.iam.create_policy(
                "ws-1 graphs",
                document(statement("Allow", [QUERY], [W + "/triple_store:graph/*"])),
                scope=W,
            )
        self.member = h.user("mia")
        h.admin("add_group_member", self.members.id, self.member.id)
        h.admin("add_group_member", self.level.id, self.member.id)
        self.reader = h.user("rex")
        h.attach(self.owned.id, self.reader.id, W)
        self.o1_admin = h.user("ann")
        h.grant(self.o1_admin.id, statement("Allow", [QUERY], [below("org-1")]))
        self.o2_admin = h.user("otto")
        h.grant(self.o2_admin.id, statement("Allow", [QUERY], [below("org-2")]))

    def graph(self) -> str:
        """g-1's name, as the triple store names it from its placement."""
        return _graph(self.h.iam.resolve_placement("triple_store", "g-1"))

    def may(self, who: PrincipalRecord, name: str | None = None) -> bool:
        return self.h.allowed(QUERY, name or self.graph(), who)


def _move(h: IAMHarness, name: str = W, parent: str = O2):
    with as_service_account("api"):
        return h.iam.move_container(name, parent)


def test_a_moved_workspace_keeps_what_it_holds_under_its_new_organization(h):
    world = World(h)
    assert world.graph() == _graph(W)
    assert world.may(world.member) and world.may(world.reader)
    assert world.may(world.o1_admin) and not world.may(world.o2_admin)

    moved = _move(h)

    assert (moved.before, moved.after) == (W, W_MOVED)
    assert set(moved.counts) == set(MOVE_COUNTS)
    assert h.iam.container("nexus", "workspace", "ws-1") == W_MOVED
    assert world.graph() == _graph(W_MOVED)
    # Its people keep it: ``${my workspaces}`` and the policy it owns.
    assert world.may(world.member) and world.may(world.reader)
    assert h.iam.store.membership_groups(W_MOVED) == [world.members.id]
    # org-1's policies stop reaching it; org-2's reach it.
    assert not world.may(world.o1_admin)
    assert world.may(world.o2_admin)
    # Nothing it holds still names org-1, and the rest of org-1 is as it was.
    assert h.admin("get_policy", world.owned.id).owner_scope == W_MOVED
    named = h.admin("get_policy", world.named.id)
    assert named.owner_scope == W_MOVED
    assert named.document.statements[0].resources == (
        W_MOVED + "/triple_store:graph/*",
    )
    assert all(p.container != W for p in h.iam.store.list_placements("triple_store"))
    assert world.may(world.o1_admin, _graph(W2, "g-2"))
    assert not world.may(world.member, _graph(W2, "g-2"))


def test_registering_it_again_at_start_is_a_no_op_under_its_new_parent(h):
    World(h)
    _move(h)
    with as_service_account("api"):
        again = h.iam.register_container("nexus", "workspace", "ws-1", parent=O2)
        assert again.name == W_MOVED
        with pytest.raises(IAMConflictError):
            h.iam.register_container("nexus", "workspace", "ws-1", parent=O1)


def test_moving_it_back_restores_what_it_had(h):
    world = World(h)
    _move(h)
    back = _move(h, W_MOVED, O1)
    assert (back.before, back.after) == (W_MOVED, W)
    assert world.graph() == _graph(W)
    assert world.may(world.member) and world.may(world.o1_admin)
    assert not world.may(world.o2_admin)


def test_listeners_are_told_and_caches_forgotten(h):
    world = World(h)
    assert world.may(world.o1_admin)  # warms the caches
    seen: list[int] = []
    h.iam.add_change_listener(seen.append)
    _move(h)
    assert seen == [h.iam.store.revision()]
    assert not world.may(world.o1_admin)
    assert h.iam.container("nexus", "workspace", "ws-1") == W_MOVED


def test_a_move_into_the_parent_it_is_in_changes_nothing(h):
    World(h)
    revision = h.iam.store.revision()
    same = _move(h, W, O1)
    assert (same.before, same.after) == (W, W)
    assert set(same.counts.values()) == {0}
    assert h.iam.store.revision() == revision


def test_refused_moves_change_nothing(h):
    world = World(h)
    revision = h.iam.store.revision()
    nested = container_name("nexus", "workspace", "ws-9", parent=W)
    for name, parent, error in (
        (W, org("org-9"), IAMNotFoundError),  # an unknown parent
        (workspace("ws-9", "org-1"), O2, IAMNotFoundError),  # an unknown container
        (workspace("ws-1", "org-3"), O2, IAMNotFoundError),  # not under that path
        (W, W, ValueError),  # into itself
        (O1, W, ValueError),  # a cycle
        (O1, nested, ValueError),
    ):
        with pytest.raises(error):
            _move(h, name, parent)
    assert h.iam.store.revision() == revision
    assert world.graph() == _graph(W)


def test_a_taken_destination_is_refused(h):
    World(h)
    with as_service_account("engine"):
        h.iam.put_placement("triple_store", "stale", W_MOVED)
    revision = h.iam.store.revision()
    with pytest.raises(IAMConflictError):
        _move(h)
    assert h.iam.store.revision() == revision
    assert h.iam.container("nexus", "workspace", "ws-1") == W


def test_only_who_may_delete_it_here_and_create_it_there_moves_it(h):
    world = World(h)
    o1_owner, both = h.user("olga"), h.user("bea")
    h.attach(roles.OWNER, o1_owner.id, below("org-1"))
    for scope in (below("org-1"), below("org-2")):
        h.attach(roles.OWNER, both.id, scope)
    for who in (world.member, world.o1_admin, o1_owner):
        with h.as_(who), pytest.raises(REFUSED):
            h.iam.move_container(W, O2)
    assert h.iam.container("nexus", "workspace", "ws-1") == W
    with h.as_(both):
        assert h.iam.move_container(W, O2).after == W_MOVED


def test_a_store_failing_midway_changes_nothing(h, monkeypatch):
    world = World(h)
    revision = h.iam.store.revision()

    def broken(cls, data, *args, **kwargs):
        raise RuntimeError("the store fails while moving")

    monkeypatch.setattr(PolicyDocument, "from_dict", classmethod(broken))
    with pytest.raises(RuntimeError):
        _move(h)
    monkeypatch.undo()

    assert h.iam.store.revision() == revision
    h.iam.invalidate()
    assert h.iam.container("nexus", "workspace", "ws-1") == W
    assert world.graph() == _graph(W)
    assert world.may(world.member) and world.may(world.o1_admin)
    assert h.admin("get_policy", world.owned.id).owner_scope == W


def test_a_workspace_at_the_platform_moves_into_an_organization(h):
    h.register("-", "org-2")
    with as_service_account("api"):
        h.iam.register_container("nexus", "workspace", "solo")
        moved = h.iam.move_container(container_name("nexus", "workspace", "solo"), O2)
    assert moved.after == workspace("solo", "org-2")
    with as_service_account("api"):
        assert h.iam.move_container(moved.after, PLATFORM).after == container_name(
            "nexus", "workspace", "solo"
        )
