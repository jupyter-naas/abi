"""Effective policies stay cached until the IAM store changes.

Every store write that changes who may do what bumps the store's revision. The
service compares it, at most every ``revision_check_seconds``, before it reads
a cached subject: a change made by another process (one this process never
heard of) applies within that interval, and a subject nothing changed is not
rebuilt every ``cache_ttl_seconds``. ``subject_ttl_seconds`` only bounds how long
an unchanged one is kept.
"""

from __future__ import annotations

import threading
import time

import pytest

from naas_abi_core.services.iam import IAMService as iam_service_module
from naas_abi_core.services.iam.IAMService import IAMService
from naas_abi_core.services.iam.tests.iam_harness import (
    IAMHarness,
    document,
    graph,
    statement,
)

QUERY = "triple_store:Query"


def _other_process(h: IAMHarness, **kwargs) -> IAMHarness:
    """A second service on the same store: it hears of no change made by ``h``."""
    return IAMHarness(IAMService(h.iam.store, **kwargs))


def _counting_computes(monkeypatch, service: IAMService) -> list[int]:
    computed = [0]
    original = service._compute_subject

    def counting(*args, **kwargs):
        computed[0] += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(service, "_compute_subject", counting)
    return computed


def test_another_process_s_change_applies_at_the_next_revision_check(h):
    other = _other_process(
        h, cache_ttl_seconds=60, subject_ttl_seconds=600, revision_check_seconds=0.05
    )
    bob = h.user()
    assert not other.allowed(QUERY, graph("a"), bob)
    h.grant(bob.id, statement("Allow", [QUERY], ["*"]))  # no notice reaches `other`
    time.sleep(0.1)
    assert other.allowed(QUERY, graph("a"), bob)


def test_an_unchanged_subject_outlives_the_cache_ttl(h, monkeypatch):
    bob = h.user()
    h.grant(bob.id, statement("Allow", [QUERY], ["*"]))
    # Started after those writes: the store has not changed since.
    other = _other_process(
        h, cache_ttl_seconds=0.05, subject_ttl_seconds=600, revision_check_seconds=0.01
    )
    computed = _counting_computes(monkeypatch, other.iam)
    assert other.allowed(QUERY, graph("a"), bob)
    first = computed[0]
    time.sleep(0.1)  # past cache_ttl_seconds, and past several revision checks
    assert other.allowed(QUERY, graph("a"), bob)
    assert computed[0] == first


def test_a_failed_revision_read_drops_the_cache(h, monkeypatch):
    other = _other_process(
        h, cache_ttl_seconds=60, subject_ttl_seconds=600, revision_check_seconds=0.01
    )
    bob = h.user()
    assert not other.allowed(QUERY, graph("a"), bob)
    h.grant(bob.id, statement("Allow", [QUERY], ["*"]))

    def unreadable() -> int:
        raise RuntimeError("store unreachable")

    with monkeypatch.context() as patched:
        patched.setattr(other.iam.store, "revision", unreadable)
        time.sleep(0.05)
        # The revision could not be read: nothing cached is trusted.
        assert other.allowed(QUERY, graph("a"), bob)


def _attach(h, bob):
    h.grant(bob.id, statement("Allow", [QUERY], ["*"]))


def _detach(h, bob):
    for attachment in h.iam.store.list_attachments(principal_id=bob.id):
        h.admin("detach_policy", attachment.policy_id, bob.id, scope=attachment.scope)


def _join_group(h, bob):
    sales = h.group()
    h.grant(sales.id, statement("Allow", [QUERY], ["*"]))
    h.admin("add_group_member", sales.id, bob.id)


def _leave_group(h, bob):
    for group_id in h.iam.store.groups_of(bob.id):
        h.admin("remove_group_member", group_id, bob.id)


def _suspend(h, bob):
    h.admin("suspend_principal", bob.id)


def _resume(h, bob):
    h.admin("resume_principal", bob.id)


def _edit_policy(h, bob):
    for attachment in h.iam.store.list_attachments(principal_id=bob.id):
        policy = h.iam.store.get_policy(attachment.policy_id)
        h.admin(
            "update_policy",
            policy.id,
            expected_revision=policy.revision,
            document=document(statement("Deny", [QUERY], ["*"])),
        )


# (setup, change, allowed before, allowed after)
CHANGES = {
    "attach a policy": (lambda h, bob: None, _attach, False, True),
    "detach a policy": (_attach, _detach, True, False),
    "join a group": (lambda h, bob: None, _join_group, False, True),
    "leave a group": (_join_group, _leave_group, True, False),
    "suspend the principal": (_attach, _suspend, True, False),
    "resume the principal": (
        lambda h, bob: (_attach(h, bob), _suspend(h, bob)),
        _resume,
        False,
        True,
    ),
    "edit an attached policy": (_attach, _edit_policy, True, False),
}


@pytest.mark.parametrize("change", list(CHANGES))
def test_every_change_through_the_service_applies_at_once(h, change):
    setup, act, before, after = CHANGES[change]
    bob = h.user()
    setup(h, bob)
    assert h.allowed(QUERY, graph("a"), bob) is before  # now cached
    act(h, bob)
    assert h.allowed(QUERY, graph("a"), bob) is after  # no wait


@pytest.mark.parametrize("change", list(CHANGES))
def test_every_change_reaches_another_process_without_a_notice(h, change):
    setup, act, before, after = CHANGES[change]
    other = _other_process(
        h, cache_ttl_seconds=60, subject_ttl_seconds=600, revision_check_seconds=0.02
    )
    bob = h.user()
    setup(h, bob)
    assert other.allowed(QUERY, graph("a"), bob) is before
    act(h, bob)
    time.sleep(0.05)
    assert other.allowed(QUERY, graph("a"), bob) is after


def test_the_defaults_keep_subjects_ten_minutes_and_check_every_two_seconds():
    assert iam_service_module.SUBJECT_TTL_SECONDS == 600
    assert iam_service_module.REVISION_CHECK_SECONDS == 2


@pytest.mark.parametrize("change", list(CHANGES))
def test_authorization_revision_refreshes_without_waiting_for_a_notice(h, change):
    setup, act, before, after = CHANGES[change]
    person = h.user("reader")
    setup(h, person)
    other = _other_process(h, revision_check_seconds=60)
    assert other.allowed(QUERY, graph("a"), person) is before
    revision = other.iam.authorization_revision()

    act(h, person)

    assert other.iam.authorization_revision() != revision
    assert other.allowed(QUERY, graph("a"), person) is after


def test_authorization_revision_does_not_trust_cached_grants_on_store_failure(
    h, monkeypatch
):
    person = h.user("reader")
    _attach(h, person)
    other = _other_process(h, revision_check_seconds=60)
    assert other.allowed(QUERY, graph("a"), person)

    def unreadable():
        raise RuntimeError("store unavailable")

    with monkeypatch.context() as patched:
        patched.setattr(other.iam.store, "revision", unreadable)
        with pytest.raises(RuntimeError, match="store unavailable"):
            other.iam.authorization_revision()

    _detach(h, person)
    # The failed check dropped its subjects, even before the periodic check runs.
    assert not other.allowed(QUERY, graph("a"), person)


def test_a_change_notice_cannot_publish_a_revision_before_discarding_old_grants(
    h, monkeypatch
):
    person = h.user("reader")
    _attach(h, person)
    other = _other_process(h, revision_check_seconds=60)
    assert other.allowed(QUERY, graph("a"), person)
    _detach(h, person)
    started, release = threading.Event(), threading.Event()
    original = other.iam.invalidate

    def delayed_notice():
        if threading.current_thread() is notice:
            started.set()
            assert release.wait(5)
        original()

    monkeypatch.setattr(other.iam, "invalidate", delayed_notice)
    notice = threading.Thread(target=other.iam.refresh_if_changed)
    notice.start()
    try:
        assert started.wait(5)
        other.iam.authorization_revision()
        assert not other.allowed(QUERY, graph("a"), person)
    finally:
        release.set()
        notice.join(5)
        assert not notice.is_alive()


# -- one compute per key (#1819) --------------------------------------------------------
#
# When an entry expires, every thread that asks for it at that moment used to read
# the store for it. Now one computes and the others wait for its answer.

_WAIT = 5  # seconds: a test that waits longer than this has deadlocked


def _in_threads(*targets) -> list[threading.Thread]:
    threads = [threading.Thread(target=target, daemon=True) for target in targets]
    for thread in threads:
        thread.start()
    return threads


def _joined(threads: list[threading.Thread]) -> None:
    for thread in threads:
        thread.join(_WAIT)
    assert not any(thread.is_alive() for thread in threads), "deadlocked"


def _waiting(cache, key, count: int) -> None:
    """Until ``count`` callers wait for the compute of ``key`` in flight."""
    deadline = time.monotonic() + _WAIT
    while time.monotonic() < deadline:
        with cache._lock:
            flight = cache._flights.get(key)
            if flight is not None and flight.waiters >= count:
                return
        time.sleep(0.001)
    raise AssertionError(f"{count} waiters never came")


class _Blocked:
    """A compute that blocks until released, counting its runs."""

    def __init__(self, value="value", error: Exception | None = None) -> None:
        self.value = value
        self.error = error
        self.runs = 0
        self.started = threading.Event()
        self.release = threading.Event()

    def __call__(self):
        self.runs += 1
        self.started.set()
        assert self.release.wait(_WAIT)
        if self.error is not None:
            raise self.error
        return self.value


def test_concurrent_callers_on_an_expired_key_compute_it_once():
    cache = iam_service_module._TTLCache(60, 10)
    assert cache.get("k", lambda: "old") == "old"
    with cache._lock:  # expired
        cache._entries["k"] = (time.monotonic() - 1, "old")
    compute = _Blocked("new")
    got: list[str] = []
    leader = _in_threads(lambda: got.append(cache.get("k", compute)))
    assert compute.started.wait(_WAIT)
    others = _in_threads(*[lambda: got.append(cache.get("k", compute))] * 7)
    _waiting(cache, "k", 7)
    compute.release.set()
    _joined(leader + others)
    assert compute.runs == 1
    assert got == ["new"] * 8
    assert cache.get("k", lambda: "never") == "new"  # and it was stored


def test_other_keys_do_not_wait_for_a_compute_in_flight():
    cache = iam_service_module._TTLCache(60, 10)
    compute = _Blocked()
    leader = _in_threads(lambda: cache.get("slow", compute))
    assert compute.started.wait(_WAIT)
    assert cache.get("fast", lambda: "fast") == "fast"
    compute.release.set()
    _joined(leader)


def test_a_failed_compute_reaches_every_waiter_and_stores_nothing():
    cache = iam_service_module._TTLCache(60, 10)
    compute = _Blocked(error=RuntimeError("store unreachable"))
    errors: list[BaseException] = []

    def call():
        try:
            cache.get("k", compute)
        except RuntimeError as exc:
            errors.append(exc)

    leader = _in_threads(call)
    assert compute.started.wait(_WAIT)
    others = _in_threads(call, call, call)
    _waiting(cache, "k", 3)
    compute.release.set()
    _joined(leader + others)
    assert compute.runs == 1
    assert len(errors) == 4
    assert all(str(exc) == "store unreachable" for exc in errors)
    assert cache.get("k", lambda: "fresh") == "fresh"  # nothing was stored


def test_a_clear_during_a_compute_is_honoured():
    """A compute that straddles a ``clear`` answers the calls that were already
    waiting for it (they began before the change), but no call made after the
    ``clear`` gets it, and it is not stored."""
    cache = iam_service_module._TTLCache(60, 10)
    stale = _Blocked("stale")
    got: dict[str, str] = {}
    leader = _in_threads(lambda: got.__setitem__("leader", cache.get("k", stale)))
    assert stale.started.wait(_WAIT)
    early = _in_threads(lambda: got.__setitem__("early", cache.get("k", stale)))
    _waiting(cache, "k", 1)

    cache.clear()  # a change lands while the old state is being read
    # A call after the change does not wait for the read that began before it.
    assert cache.get("k", lambda: "fresh") == "fresh"
    stale.release.set()
    _joined(leader + early)
    assert stale.runs == 1
    assert got == {"leader": "stale", "early": "stale"}
    assert cache.get("k", lambda: "never") == "fresh"


def test_a_compute_across_a_clear_is_not_stored_even_when_nothing_replaced_it():
    cache = iam_service_module._TTLCache(60, 10)
    stale = _Blocked("stale")
    leader = _in_threads(lambda: cache.get("k", stale))
    assert stale.started.wait(_WAIT)
    cache.clear()
    stale.release.set()
    _joined(leader)
    assert cache.get("k", lambda: "fresh") == "fresh"


def test_a_compute_that_reads_another_cache_does_not_deadlock():
    """Subjects are computed from floors and placements, each a cache of its own:
    nothing is locked cache-wide while a value is computed."""
    subjects = iam_service_module._TTLCache(60, 10)
    floors = iam_service_module._TTLCache(60, 10)
    load = _Blocked({"usr": 1})

    def subject(name):
        return lambda: (name, floors.get("floors", load))

    got: list = []
    first = _in_threads(lambda: got.append(subjects.get("bob", subject("bob"))))
    assert load.started.wait(_WAIT)
    # While floors load: the same subject waits, another one reads floors too,
    # and an unrelated key is answered at once.
    others = _in_threads(
        lambda: got.append(subjects.get("bob", subject("bob"))),
        lambda: got.append(subjects.get("alice", subject("alice"))),
    )
    _waiting(subjects, "bob", 1)
    _waiting(floors, "floors", 1)
    assert subjects.get("carol", lambda: "carol") == "carol"
    load.release.set()
    _joined(first + others)
    assert load.runs == 1
    assert sorted(got) == [
        ("alice", {"usr": 1}),
        ("bob", {"usr": 1}),
        ("bob", {"usr": 1}),
    ]


def test_a_compute_that_asks_for_its_own_key_does_not_wait_for_itself():
    cache = iam_service_module._TTLCache(60, 10)

    def outer():
        return ("outer", cache.get("k", lambda: "inner"))

    done = _in_threads(lambda: cache.get("k", outer))
    _joined(done)
    assert cache.get("k", lambda: "never") == ("outer", "inner")


# -- token floors in one read (#1819) ---------------------------------------------------


def _counting_store_reads(monkeypatch, store) -> dict[str, int]:
    calls: dict[str, int] = {}
    for name in (
        "token_floors",
        "list_token_floors",
        "get_principal",
        "get_principals",
    ):
        original = getattr(store, name)

        def counting(*args, _name=name, _original=original, **kwargs):
            calls[_name] = calls.get(_name, 0) + 1
            return _original(*args, **kwargs)

        monkeypatch.setattr(store, name, counting)
    return calls


def test_floors_load_in_one_store_read_with_legacy_subjects_mapped(h, monkeypatch):
    legacy = [
        h.admin("ensure_user", iam_service_module.LEGACY_NEXUS_ISSUER, f"user-{n:012x}")
        for n in range(5)
    ]
    other = h.user("bob")
    account = h.service_account("ci/nightly")
    for record in (*legacy, other, account):
        h.admin("revoke_tokens", record.id)
    stored = h.iam.store.token_floors()

    calls = _counting_store_reads(monkeypatch, h.iam.store)
    floors = h.iam._load_floors()

    assert calls == {"list_token_floors": 1}
    expected = dict(stored)
    for record in legacy:
        expected[record.subject] = stored[record.id]  # the Nexus id its tokens carry
    assert floors == expected
    assert other.subject not in floors  # only the old Nexus login's subjects


def test_a_legacy_subject_is_revoked_at_its_floor_a_tie_included(h):
    record = h.admin("ensure_user", iam_service_module.LEGACY_NEXUS_ISSUER, "user-1")
    h.admin("revoke_tokens", record.id)
    floor = h.iam.store.token_floors()[record.id]
    at = floor.timestamp()
    for name in (record.id, "user-1"):
        assert h.iam.revoked_since(name, at)  # a tie is refused
        assert h.iam.revoked_since(name, at - 1)
        assert not h.iam.revoked_since(name, at + 1)
