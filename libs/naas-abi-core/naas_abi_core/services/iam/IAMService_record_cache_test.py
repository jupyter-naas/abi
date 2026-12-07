"""Principal, attachment and policy records, read through the service's caches (#1833).

A session check (``get_principal`` on every request) and the people lists
(``list_attachments``, ``get_principals``, ``get_group``, ``get_policy``) read the
store on every call. They now read through caches kept like the subjects: dropped
by every change made through the service (``invalidate``), and when the store's
revision moved, compared at most every ``revision_check_seconds`` before a cached
record is served; never kept longer than ``cache_ttl_seconds``. The decision of
each call is still made for its caller: only the records are shared.
"""

from __future__ import annotations

import dataclasses
import threading
import time
from collections.abc import Iterator

import pytest

from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam import IAMService as iam_service_module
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
    document,
    statement,
)

QUERY = "triple_store:Query"
READS = (
    "get_principal",
    "get_principals",
    "get_policy",
    "list_attachments",
    "attachments_for",
)


def _counting(monkeypatch, store, service: IAMService | None = None) -> dict[str, int]:
    """The store's record reads from now on, by method. ``service``: its caller's
    (``engine``'s) own subject is read first, so only the records asked count."""
    if service is not None:
        with as_service_account("engine"):
            service.authorize(QUERY, "warm")
    calls: dict[str, int] = {}
    for name in READS:
        original = getattr(store, name)

        def counting(*args, _name=name, _original=original, **kwargs):
            calls[_name] = calls.get(_name, 0) + 1
            return _original(*args, **kwargs)

        monkeypatch.setattr(store, name, counting)
    return calls


def _service(store, **kwargs) -> IAMService:
    service = IAMService(store, **kwargs)
    service.bootstrap()
    for catalog in (TRIPLE_STORE, ACTIVITY_LOG, NEXUS):
        service._register_catalog(catalog)
    return service


@pytest.fixture
def two(tmp_path) -> Iterator[tuple[IAMHarness, IAMHarness]]:
    """Two services on one SQLite file, each with its own connection, as two API
    workers on one database: neither hears of the other's changes but through
    the store's revision. The second checks it every 50 ms."""
    path = str(tmp_path / "iam.sqlite")
    first = _service(IAMStoreSQLite(path))
    second = IAMService(IAMStoreSQLite(path), revision_check_seconds=0.05)
    try:
        yield IAMHarness(first), IAMHarness(second)
    finally:
        first.close()
        second.close()


def _past_the_revision_check() -> None:
    time.sleep(0.1)


# -- repeated reads read the store once ---------------------------------------------


def test_a_principal_is_read_from_the_store_once(h, monkeypatch):
    bob = h.user()
    calls = _counting(monkeypatch, h.iam.store, h.iam)
    for _ in range(5):
        assert h.admin("get_principal", bob.id).status == "active"
    assert calls == {"get_principal": 1}


def test_principals_are_read_together_and_once(h, monkeypatch):
    people = [h.user(f"p{n}") for n in range(4)]
    ids = [p.id for p in people]
    calls = _counting(monkeypatch, h.iam.store, h.iam)
    h.admin("get_principal", ids[0])  # one of them cached on its own
    first = h.admin("get_principals", [*ids, "usr_unknown"])
    again = h.admin("get_principals", ids)
    assert list(first) == ids and list(again) == ids
    # The three missing ones (and the unknown one) in one read; then none.
    assert calls == {"get_principal": 1, "get_principals": 1}


def test_an_unknown_principal_is_not_read_again(h, monkeypatch):
    calls = _counting(monkeypatch, h.iam.store, h.iam)
    for _ in range(3):
        with pytest.raises(IAMNotFoundError):
            h.admin("get_principal", "usr_unknown")
    assert calls == {"get_principal": 1}


def test_attachments_are_read_once_per_principal_and_policy(h, monkeypatch):
    bob = h.user()
    policy = h.grant(bob.id, statement("Allow", [QUERY], ["*"]))
    calls = _counting(monkeypatch, h.iam.store, h.iam)
    for _ in range(3):
        mine = h.admin("list_attachments", principal_id=bob.id)
        held = h.admin("list_attachments", policy_id=policy.id)
        assert [a.policy_id for a in mine] == [policy.id]
        assert [a.principal_id for a in held] == [bob.id]
    assert calls == {"list_attachments": 2}


def test_a_policy_is_read_once(h, monkeypatch):
    bob = h.user()
    policy = h.grant(bob.id, statement("Allow", [QUERY], ["*"]))
    calls = _counting(monkeypatch, h.iam.store, h.iam)
    for _ in range(3):
        assert h.admin("get_policy", policy.id).name == "test"
    assert calls == {"get_policy": 1}


def test_a_group_is_read_once(h, monkeypatch):
    sales = h.group()
    calls = _counting(monkeypatch, h.iam.store, h.iam)
    for _ in range(3):
        assert h.admin("get_group", sales.id).name == "sales"
        assert set(h.admin("get_groups", [sales.id])) == {sales.id}
    assert calls == {"get_principal": 1}


def test_group_listings_read_each_group_record_once(h, monkeypatch):
    """The listings of groups and members read the groups they name through the
    cache (who is in which group too, #1850: IAMService_membership_cache_test)."""
    w1 = h.register("ws-1")
    team = h.admin("create_group", "team", scope=w1, membership_of=w1)
    bob = h.user()
    h.admin("add_group_member", team.id, bob.id)
    calls = _counting(monkeypatch, h.iam.store, h.iam)
    for _ in range(3):
        assert h.admin("list_group_members", team.id) == [bob.id]
        assert bob.id in h.admin("list_group_member_dates", team.id)
        assert [g.id for g in h.admin("list_principal_groups", bob.id)] == [team.id]
        assert [m.group_id for m in h.admin("list_memberships", bob.id)] == [team.id]
        assert h.admin("list_container_members", w1) == [bob.id]
    assert calls == {"get_principal": 1}

    h.admin("remove_group_member", team.id, bob.id)
    assert h.admin("list_principal_groups", bob.id) == []
    h.admin("add_group_member", team.id, bob.id)
    h.admin("delete_group", team.id)
    assert h.admin("list_principal_groups", bob.id) == []
    assert h.admin("list_container_members", w1) == []


def test_the_records_view_reads_through_the_same_caches(h, monkeypatch):
    bob = h.user()
    policy = h.grant(bob.id, statement("Allow", [QUERY], ["*"]))
    records = h.iam.records
    calls = _counting(monkeypatch, h.iam.store, h.iam)
    for _ in range(3):
        assert records.get_principal(bob.id).id == bob.id
        assert records.get_principals([bob.id]) == {
            bob.id: records.get_principal(bob.id)
        }
        assert records.get_policy(policy.id).id == policy.id
        assert [a.policy_id for a in records.attachments_for([bob.id])] == [policy.id]
        assert [a.policy_id for a in records.list_attachments(principal_id=bob.id)] == [
            policy.id
        ]
    assert calls == {"get_principal": 1, "get_policy": 1, "attachments_for": 1}
    with pytest.raises(IAMNotFoundError):
        records.get_principal("usr_unknown")
    with pytest.raises(IAMNotFoundError):
        records.get_policy("pol_unknown")


def test_the_records_view_reads_nothing_but_records():
    """No write: what changes IAM goes through the service (and its ``_changed``)."""
    view = iam_service_module.CachedRecords
    public = {name for name in vars(view) if not name.startswith("_")}
    assert public == {
        "get_principal",
        "get_principals",
        "get_policy",
        "list_attachments",
        "attachments_for",
        "groups_of",
        "groups_of_members",
    }


# -- each caller is still decided ---------------------------------------------------


def test_a_cached_principal_is_still_refused_to_a_caller_who_may_not_read_it(h):
    bob, eve = h.user("bob"), h.user("eve")
    assert h.admin("get_principal", bob.id).id == bob.id  # cached
    with h.as_(eve), pytest.raises((PermissionDeniedError, IAMNotFoundError)):
        h.iam.get_principal(bob.id)
    with h.as_(eve):
        assert h.iam.get_principals([bob.id]) == {}


def test_cached_attachments_are_filtered_for_each_caller(h):
    bob, eve = h.user("bob"), h.user("eve")
    h.grant(bob.id, statement("Allow", [QUERY], ["*"]))
    assert h.admin("list_attachments", principal_id=bob.id)  # cached
    with h.as_(eve):
        assert h.iam.list_attachments(principal_id=bob.id) == []


def test_a_cached_policy_is_still_refused_to_a_caller_who_may_not_read_it(h):
    bob, eve = h.user("bob"), h.user("eve")
    policy = h.grant(bob.id, statement("Allow", [QUERY], ["*"]))
    assert h.admin("get_policy", policy.id)  # cached
    with h.as_(eve), pytest.raises((PermissionDeniedError, IAMNotFoundError)):
        h.iam.get_policy(policy.id)


# -- a change made here is seen at once ---------------------------------------------


def test_a_change_made_through_this_service_is_seen_at_once(h):
    bob = h.user()
    sales = h.group()
    policy = h.grant(bob.id, statement("Allow", [QUERY], ["*"]))
    # Cached.
    assert h.admin("get_principal", bob.id).status == "active"
    assert h.admin("get_group", sales.id).name == "sales"
    assert len(h.admin("list_attachments", principal_id=bob.id)) == 1
    assert h.admin("get_policy", policy.id).revision == 1

    h.admin("suspend_principal", bob.id)
    h.admin("update_group", sales.id, name="sales emea")
    other = h.grant(bob.id, statement("Allow", [QUERY], ["*"]))
    h.admin(
        "update_policy",
        policy.id,
        expected_revision=1,
        document=document(statement("Deny", [QUERY], ["*"])),
    )

    assert h.admin("get_principal", bob.id).status == "suspended"
    assert h.admin("get_group", sales.id).name == "sales emea"
    assert {a.policy_id for a in h.admin("list_attachments", principal_id=bob.id)} == {
        policy.id,
        other.id,
    }
    assert h.admin("get_policy", policy.id).revision == 2


def test_a_deleted_principal_is_seen_at_once(h):
    bob = h.user()
    assert h.admin("get_principal", bob.id).status == "active"
    h.admin("delete_principal", bob.id)
    assert h.admin("get_principal", bob.id).status == "deleted"
    assert h.admin("list_attachments", principal_id=bob.id) == []


def test_invalidate_drops_the_record_caches(h, monkeypatch):
    bob = h.user()
    policy = h.grant(bob.id, statement("Allow", [QUERY], ["*"]))
    h.admin("get_principal", bob.id)
    h.admin("get_policy", policy.id)
    h.admin("list_attachments", principal_id=bob.id)
    h.iam.invalidate()
    calls = _counting(monkeypatch, h.iam.store, h.iam)  # the caller's subject again
    h.admin("get_principal", bob.id)
    h.admin("get_policy", policy.id)
    h.admin("list_attachments", principal_id=bob.id)
    assert calls == {"get_principal": 1, "get_policy": 1, "list_attachments": 1}


# -- a change made by another service is seen after the revision check -------------


def test_a_principal_suspended_by_another_service_is_refused_within_the_check(two):
    here, there = two
    bob = here.user()
    assert there.admin("get_principal", bob.id).status == "active"  # cached there
    here.admin("suspend_principal", bob.id)  # no notice reaches `there`
    _past_the_revision_check()
    assert there.admin("get_principal", bob.id).status == "suspended"
    assert there.iam.records.get_principal(bob.id).status == "suspended"


def test_a_principal_deleted_by_another_service_is_refused_within_the_check(two):
    here, there = two
    bob = here.user()
    assert there.admin("get_principals", [bob.id])[bob.id].active
    here.admin("delete_principal", bob.id)
    _past_the_revision_check()
    assert there.admin("get_principals", [bob.id])[bob.id].status == "deleted"


def test_records_another_service_changed_are_seen_within_the_check(two):
    here, there = two
    bob = here.user()
    policy = here.grant(bob.id, statement("Allow", [QUERY], ["*"]))
    assert there.admin("get_policy", policy.id).revision == 1
    assert len(there.admin("list_attachments", principal_id=bob.id)) == 1
    with pytest.raises(IAMNotFoundError):
        there.admin("get_principal", "usr_later")  # cached as unknown

    here.admin(
        "update_policy",
        policy.id,
        expected_revision=1,
        document=document(statement("Deny", [QUERY], ["*"])),
    )
    here.admin("detach_policy", policy.id, bob.id)
    carol = here.user("carol")
    _past_the_revision_check()

    assert there.admin("get_policy", policy.id).revision == 2
    assert there.admin("list_attachments", principal_id=bob.id) == []
    assert there.admin("get_principal", carol.id).id == carol.id


def test_another_service_s_change_waits_for_the_revision_check(tmp_path):
    """Within the interval the cached record is served (that is the bound), and the
    first read after it is fresh."""
    path = str(tmp_path / "iam.sqlite")
    here = IAMHarness(_service(IAMStoreSQLite(path)))
    there = IAMHarness(IAMService(IAMStoreSQLite(path), revision_check_seconds=60))
    try:
        bob = here.user()
        assert there.admin("get_principal", bob.id).status == "active"
        here.admin("suspend_principal", bob.id)
        assert there.admin("get_principal", bob.id).status == "active"  # within 60 s
        there.iam.refresh_if_changed()  # a change notice, or the next check
        assert there.admin("get_principal", bob.id).status == "suspended"
    finally:
        here.iam.close()
        there.iam.close()


def test_a_record_is_never_kept_past_the_cache_ttl(h, monkeypatch):
    bob = h.user()
    service = IAMService(h.iam.store, cache_ttl_seconds=0.05)  # the store as it is
    calls = _counting(monkeypatch, h.iam.store, service)
    with as_service_account("engine"):
        service.get_principal(bob.id)
        time.sleep(0.1)
        service.get_principal(bob.id)
    assert calls == {"get_principal": 2}


def test_an_unreadable_revision_drops_the_records(two, monkeypatch):
    here, there = two
    bob = here.user()
    assert there.admin("get_principal", bob.id).status == "active"
    here.admin("suspend_principal", bob.id)

    def unreadable() -> int:
        raise RuntimeError("store unreachable")

    with monkeypatch.context() as patched:
        patched.setattr(there.iam.store, "revision", unreadable)
        _past_the_revision_check()
        assert there.admin("get_principal", bob.id).status == "suspended"


# -- callers cannot change what is cached -------------------------------------------


def test_cached_records_cannot_be_changed_by_a_caller(h):
    bob = h.user()
    policy = h.grant(bob.id, statement("Allow", [QUERY], ["*"]))
    record = h.admin("get_principal", bob.id)
    with pytest.raises(dataclasses.FrozenInstanceError):
        record.status = "deleted"  # type: ignore[misc]
    found = h.admin("get_policy", policy.id)
    with pytest.raises(dataclasses.FrozenInstanceError):
        found.document = None  # type: ignore[misc]
    assert isinstance(found.document.statements, tuple)

    listed = h.admin("list_attachments", principal_id=bob.id)
    listed.clear()
    assert len(h.admin("list_attachments", principal_id=bob.id)) == 1
    many = h.admin("get_principals", [bob.id])
    many.clear()
    assert h.admin("get_principals", [bob.id]) == {bob.id: record}
    via = h.iam.records.attachments_for([bob.id])
    via.clear()
    assert len(h.iam.records.attachments_for([bob.id])) == 1


# -- many keys at once, one compute per key ------------------------------------------

_WAIT = 5


def test_get_many_computes_only_the_missing_keys_together():
    cache = iam_service_module._TTLCache(60, 10)
    assert cache.get("a", lambda: 1) == 1
    asked: list[list[str]] = []

    def compute(keys):
        asked.append(list(keys))
        return {k: k.upper() for k in keys}

    assert cache.get_many(["a", "b", "c"], compute) == {"a": 1, "b": "B", "c": "C"}
    assert cache.get_many(["b", "c"], compute) == {"b": "B", "c": "C"}
    assert asked == [["b", "c"]]


def test_get_many_waits_for_a_key_another_caller_computes():
    cache = iam_service_module._TTLCache(60, 10)
    started, release = threading.Event(), threading.Event()
    runs = {"single": 0, "many": []}

    def slow():
        runs["single"] += 1
        started.set()
        assert release.wait(_WAIT)
        return "from single"

    def compute(keys):
        runs["many"].append(list(keys))
        return {k: f"from many {k}" for k in keys}

    got: dict = {}
    leader = threading.Thread(target=lambda: got.update(one=cache.get("k", slow)))
    leader.start()
    assert started.wait(_WAIT)
    batch = threading.Thread(
        target=lambda: got.update(many=cache.get_many(["k", "j"], compute))
    )
    batch.start()
    deadline = time.monotonic() + _WAIT
    while time.monotonic() < deadline:
        with cache._lock:
            if cache._flights["k"].waiters >= 1:
                break
        time.sleep(0.001)
    release.set()
    leader.join(_WAIT)
    batch.join(_WAIT)
    assert not leader.is_alive() and not batch.is_alive()
    assert runs == {"single": 1, "many": [["j"]]}
    assert got["many"] == {"k": "from single", "j": "from many j"}


def test_get_many_across_a_clear_stores_nothing():
    cache = iam_service_module._TTLCache(60, 10)

    def compute(keys):
        cache.clear()  # a change lands while the old state is being read
        return {k: "stale" for k in keys}

    assert cache.get_many(["a"], compute) == {"a": "stale"}
    assert cache.get("a", lambda: "fresh") == "fresh"


def test_get_many_s_failure_stores_nothing_and_frees_the_keys():
    cache = iam_service_module._TTLCache(60, 10)

    def failing(keys):
        raise RuntimeError("store unreachable")

    with pytest.raises(RuntimeError):
        cache.get_many(["a", "b"], failing)
    assert cache._flights == {}
    assert cache.get_many(["a", "b"], lambda keys: dict.fromkeys(keys, 1)) == {
        "a": 1,
        "b": 1,
    }
