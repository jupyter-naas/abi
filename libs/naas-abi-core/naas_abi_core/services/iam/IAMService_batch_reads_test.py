"""Batch reads (#1789): ``get_groups``, ``get_principals``,
``list_groups_member_dates`` and ``list_memberships_of`` answer, in a bounded
number of store reads, what the one-at-a-time reads answer for each id, as the
same caller: the same records, the same ids left out (unknown, or hidden from the
caller), the same ``PermissionDeniedError`` for one the caller sees but may not
read."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest

from naas_abi_core.engine.call_context import (
    as_service_account,
    current_call_context,
)
from naas_abi_core.services.iam import roles
from naas_abi_core.services.iam.IAMPorts import (
    IAMNotFoundError,
    IIAMService,
    PermissionDeniedError,
    ResourceNotFoundError,
    new_id,
)
from naas_abi_core.services.iam.tests.iam_harness import org, workspace

W1 = workspace("ws-1")
W2 = workspace("ws-2")


@pytest.fixture
def world(h):
    h.register("ws-1")
    h.register("ws-2")
    admin, member, stranger = h.user("admin"), h.user("member"), h.user("stranger")
    h.attach(roles.ADMIN, admin.id, W1)
    with as_service_account("engine"):
        g1 = h.iam.create_group("w1 people", scope=W1, membership_of=W1)
        g2 = h.iam.create_group("w2 people", scope=W2, membership_of=W2)
        org_people = h.iam.create_group("org people", scope=org(), membership_of=org())
        platform = h.iam.create_group("sales")
        gone = h.iam.create_group("gone", scope=W1, membership_of=W1)
        for group in (g1, g2, org_people, platform, gone):
            h.iam.add_group_member(group.id, member.id)
        h.iam.add_group_member(g1.id, admin.id)
        h.iam.delete_group(gone.id)
    groups = [g1.id, g2.id, org_people.id, platform.id, gone.id, new_id("grp")]
    people = [admin.id, member.id, stranger.id, new_id("usr"), g1.id]
    callers = {"engine": None, "api": None, "admin": admin, "stranger": stranger}
    return groups, people, callers


def _one_by_one(ids: list[str], read: Callable[[str], Any]) -> dict[str, Any]:
    """What the singular read answers for each id: its value, the ids it does
    not find left out; a ``PermissionDeniedError`` raised as it is."""
    found = {}
    for one in ids:
        try:
            found[one] = read(one)
        except (IAMNotFoundError, ResourceNotFoundError):
            continue
    return found


def _same(h, caller, ids, batch: Callable[[], Any], single: Callable[[str], Any]):
    def answer(read):
        try:
            return ("ok", read())
        except PermissionDeniedError as exc:
            return ("denied", type(exc))

    def run():
        return answer(batch), answer(lambda: _one_by_one(ids, single))

    if caller is None:
        return run()
    with h.as_(caller):
        return run()


@pytest.mark.parametrize("who", ["engine", "api", "admin", "stranger"])
def test_batch_reads_answer_as_the_singular_reads(h, world, who):
    groups, people, callers = world
    caller = callers[who]
    context = as_service_account(who) if caller is None else None
    if context is not None:
        context.__enter__()
    try:
        cases = [
            (groups, lambda: h.iam.get_groups(groups), h.iam.get_group),
            (people, lambda: h.iam.get_principals(people), h.iam.get_principal),
            (
                groups,
                lambda: h.iam.list_groups_member_dates(groups),
                h.iam.list_group_member_dates,
            ),
            (
                people,
                lambda: h.iam.list_memberships_of(people),
                h.iam.list_memberships,
            ),
        ]
        for ids, batch, single in cases:
            got, expected = _same(h, caller, ids, batch, single)
            assert got == expected, (who, single.__name__)
    finally:
        if context is not None:
            context.__exit__(None, None, None)


def test_the_port_s_defaults_read_one_at_a_time(h, world):
    """An adapter without batch reads (the NATS client) answers through the
    port's defaults, which ask the singular reads: the same answers."""
    groups, people, _callers = world
    with as_service_account("api"):
        assert IIAMService.get_groups(h.iam, groups) == h.iam.get_groups(groups)
        assert IIAMService.get_principals(h.iam, people) == h.iam.get_principals(people)
        assert IIAMService.list_groups_member_dates(
            h.iam, groups
        ) == h.iam.list_groups_member_dates(groups)
        assert IIAMService.list_memberships_of(
            h.iam, people
        ) == h.iam.list_memberships_of(people)


def test_batch_reads_make_a_bounded_number_of_store_reads(h):
    """However many groups and people, each batch read asks the store a fixed
    number of times."""
    reads: list[str] = []
    store = h.iam.store
    for name in (
        "get_principal",
        "get_principals",
        "group_member_dates",
        "group_member_dates_of",
        "groups_of",
        "groups_of_members",
        "memberships_of",
    ):
        original = getattr(store, name)

        def counted(*args, _name=name, _original=original, **kwargs):
            reads.append(_name)
            return _original(*args, **kwargs)

        setattr(store, name, counted)
    h.register("ws-1")
    with as_service_account("engine"):
        people = [
            h.iam.ensure_user("https://idp.example", f"u{i}").id for i in range(30)
        ]
        groups = []
        for i in range(20):
            group = h.iam.create_group(f"g{i}", scope=W1, membership_of=W1)
            groups.append(group.id)
            for person in people[i:]:
                h.iam.add_group_member(group.id, person)
    with as_service_account("api"):
        for read, ids in (
            (h.iam.get_groups, groups),
            (h.iam.get_principals, people),
            (h.iam.list_groups_member_dates, groups),
            (h.iam.list_memberships_of, people),
        ):
            read(ids[:2])  # the caller's own decisions read (and cache) its subject
            counts = []
            for some in (ids[:2], ids):
                # Cold records and memberships (#1833, #1850 cache them): what a
                # first read costs.
                h.iam._principals.clear()
                h.iam._attachments.clear()
                h.iam._group_members.clear()
                h.iam._member_groups.clear()
                reads.clear()
                read(some)
                counts.append(len(reads))
            assert counts[0] == counts[1] <= 3, (read.__name__, counts, reads)


def test_the_rights_of_a_principal_read_each_of_its_groups_once(h, monkeypatch):
    """After each change of access the rights of each caller are computed again, so a
    group read many times in one compute made every save slow."""
    person = h.user("person")
    with as_service_account("engine"):
        for n in range(4):
            at = workspace(f"ws-{n}")
            h.register(f"ws-{n}")
            people = h.iam.create_group(f"people {n}", scope=at, membership_of=at)
            h.iam.add_group_member(people.id, person.id)
            h.attach(roles.MEMBER, people.id, at)
        team = h.iam.create_group("team")
        h.iam.add_group_member(team.id, person.id)
        h.attach(roles.VIEWER, team.id, W1)
    store = h.iam.store
    asked: list[str] = []
    reads = 0
    one, many = store.get_principal, store.get_principals

    def get_principal(principal_id: str):
        nonlocal reads
        reads += 1
        asked.append(principal_id)
        return one(principal_id)

    def get_principals(principal_ids):
        nonlocal reads
        reads += 1
        asked.extend(principal_ids)
        return many(principal_ids)

    monkeypatch.setattr(store, "get_principal", get_principal)
    monkeypatch.setattr(store, "get_principals", get_principals)
    with h.as_(person):
        ctx = current_call_context()

    subject = h.iam._compute_subject(ctx.principal)

    assert subject.statements
    groups = [p for p in asked if p.startswith("grp_")]
    assert len(groups) == len(set(groups)) == 5
    assert reads == 2  # the person, then all the groups
    # The next compute reads the groups again: a change of one counts at once.
    monkeypatch.undo()
    store.update_principal(replace(store.get_principal(team.id), status="suspended"))
    again = h.iam._compute_subject(ctx.principal)
    assert {s.via_group for s in subject.statements} > {
        s.via_group for s in again.statements
    }
    assert team.id not in {s.via_group for s in again.statements}
