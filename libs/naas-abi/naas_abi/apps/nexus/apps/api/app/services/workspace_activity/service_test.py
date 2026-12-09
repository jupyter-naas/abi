"""Recording a workspace's changes and reading them back, on an in-memory store."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any

import pytest
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.adapters.secondary.memory import (  # noqa: E501
    InMemoryActivityStore,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.port import (
    InvalidActivityQuery,
    ReadAccessPort,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.recorder import (
    record_activity,
    recorded,
    use_activity_service,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.service import (
    WorkspaceActivityService,
)
from naas_abi_core.engine.call_context import Principal, use_call_context
from naas_abi_core.engine.call_context import current_call_context as ctx

T0 = datetime(2026, 12, 2, 9, 0)


class Hidden(ReadAccessPort):
    """Everything readable but the ``hidden`` ids."""

    def __init__(self, hidden: Iterable[str] = ()) -> None:
        self.hidden = set(hidden)

    async def readable(
        self, user: Any, workspace_id: str, resource_type: str, resource_ids: Iterable[str]
    ) -> set[str]:
        return set(resource_ids) - self.hidden


class Clock:
    def __init__(self) -> None:
        self.at = T0

    def __call__(self) -> datetime:
        self.at += timedelta(seconds=1)
        return self.at


def service(store=None, access=None, clock=None) -> WorkspaceActivityService:
    return WorkspaceActivityService(
        store or InMemoryActivityStore(), access or Hidden(), now=clock or Clock()
    )


async def test_a_change_is_recorded_with_its_actor_and_summary() -> None:
    store = InMemoryActivityStore()
    await service(store).record(
        "ws-1", "created", "graph", "urn:g", "Sales graph", actor_id="alice"
    )
    [entry] = store.entries
    assert (entry.workspace_id, entry.actor_id, entry.action) == ("ws-1", "alice", "created")
    assert (entry.resource_type, entry.resource_id, entry.summary) == (
        "graph",
        "urn:g",
        "Sales graph",
    )


async def test_saves_in_a_burst_are_one_change_and_others_are_not() -> None:
    store = InMemoryActivityStore()
    clock = Clock()
    svc = service(store, clock=clock)
    await svc.record("ws-1", "updated", "slides", "deck", "Saved", actor_id="alice")
    await svc.record("ws-1", "updated", "slides", "deck", "Saved again", actor_id="alice")
    assert [e.summary for e in store.entries] == ["Saved again"]
    # Someone else, another action, or later: a change of its own.
    await svc.record("ws-1", "updated", "slides", "deck", "Saved", actor_id="bob")
    await svc.record("ws-1", "deleted", "slides", "deck", "", actor_id="bob")
    clock.at += timedelta(minutes=30)
    await svc.record("ws-1", "updated", "slides", "deck", "Saved", actor_id="bob")
    assert len(store.entries) == 4


async def test_once_keeps_nothing_for_a_resource_with_a_change_already() -> None:
    store = InMemoryActivityStore()
    svc = service(store, clock=Clock())
    await svc.record("ws-1", "created", "work_task", "1/7", "Nightly", label="Nightly", once=True)
    # A repeated create (the same idempotency key) gives back the same task: no second row.
    await svc.record("ws-1", "created", "work_task", "1/7", "Nightly", label="Nightly", once=True)
    await svc.record("ws-1", "updated", "work_task", "1/7", "Edited", actor_id="a")
    await svc.record("ws-1", "created", "work_task", "1/7", "Nightly", label="Nightly", once=True)
    assert [e.action for e in store.entries] == ["created", "updated"]


async def test_a_change_keeps_its_resources_label_and_later_changes_inherit_it() -> None:
    store = InMemoryActivityStore()
    clock = Clock()
    svc = service(store, clock=clock)
    await svc.record("ws-1", "created", "work_task", "t-1", "Write spec", label="Write spec")
    await svc.record("ws-1", "updated", "work_task", "t-1", "Commented", actor_id="a")
    # A burst renames the resource: the one change carries the new label.
    await svc.record(
        "ws-1", "updated", "work_task", "t-1", "Renamed", label="Final spec", actor_id="a"
    )
    await svc.record("ws-1", "deleted", "work_task", "t-1")
    # A change recorded before labels were stored has none to hand down.
    await svc.record("ws-1", "deleted", "work_task", "t-old")
    assert [(e.action, e.resource_id, e.label) for e in store.entries] == [
        ("created", "t-1", "Write spec"),
        ("updated", "t-1", "Final spec"),
        ("deleted", "t-1", "Final spec"),
        ("deleted", "t-old", ""),
    ]


async def test_a_label_is_trimmed_and_bounded() -> None:
    store = InMemoryActivityStore()
    await service(store).record("ws-1", "created", "work_task", "t-1", label=f"  {'x' * 600}  ")
    assert store.entries[0].label == "x" * 255


class Broken(InMemoryActivityStore):
    async def append(self, entry) -> None:
        raise RuntimeError("database down")


async def test_a_failing_store_never_breaks_the_write(caplog) -> None:
    with use_activity_service(service(Broken())):
        assert await recorded("made", "ws-1", "created", "work_task", "t-1", "Task") == "made"
    assert "workspace activity not recorded" in caplog.text


async def test_an_unknown_action_or_type_is_not_recorded() -> None:
    store = InMemoryActivityStore()
    svc = service(store)
    await svc.record("ws-1", "viewed", "graph", "urn:g")
    await svc.record("ws-1", "created", "secret", "s-1")
    # Workspace Tasks was removed: its type is not recorded any more.
    await svc.record("ws-1", "created", "task", "t-1")
    assert store.entries == []


async def test_a_change_of_a_removed_type_is_never_shown() -> None:
    """Workspace Tasks' rows (type ``task``) stay in the table; no reader knows them."""
    store = InMemoryActivityStore()
    svc = service(store)
    await _seed(svc, 1)
    await svc.record("ws-1", "updated", "graph", "urn:g", actor_id="a")
    old = store.entries[0]
    store.entries.insert(
        0, old.__class__(**{**old.__dict__, "id": "e-old", "resource_type": "task"})
    )
    page = await svc.page("alice", "ws-1")
    assert {e.resource_type for e in page.entries} == {"work_task", "graph"}
    with pytest.raises(InvalidActivityQuery):
        await svc.page("alice", "ws-1", resource_type="task")


async def test_the_recorder_names_the_calls_user() -> None:
    store = InMemoryActivityStore()
    user = Principal(id="alice", kind="user")
    with use_activity_service(service(store)):
        with use_call_context(ctx().__class__(principal=user, on_behalf_of=None)):
            await record_activity("ws-1", "created", "work_task", "t-1", "Task")
        await record_activity("ws-1", "created", "work_task", "t-2", "Task", actor_id="bob")
        await record_activity(None, "created", "work_task", "t-3")  # no workspace: nothing
    assert [(e.resource_id, e.actor_id) for e in store.entries] == [
        ("t-1", "alice"),
        ("t-2", "bob"),
    ]


async def _seed(svc: WorkspaceActivityService, n: int, *, resource_id=None) -> None:
    for i in range(n):
        await svc.record("ws-1", "created", "work_task", resource_id or f"t-{i}", actor_id="a")


async def test_pages_go_back_in_time_with_the_cursor() -> None:
    svc = service()
    await _seed(svc, 5)
    first = await svc.page("alice", "ws-1", limit=2)
    assert [e.resource_id for e in first.entries] == ["t-4", "t-3"]
    second = await svc.page("alice", "ws-1", limit=2, before=first.next_before)
    assert [e.resource_id for e in second.entries] == ["t-2", "t-1"]
    third = await svc.page("alice", "ws-1", limit=2, before=second.next_before)
    assert [e.resource_id for e in third.entries] == ["t-0"]
    assert third.next_before is None


async def test_unreadable_changes_are_skipped_and_the_page_still_fills() -> None:
    svc = service(access=Hidden({"t-3", "t-2", "t-1"}))
    await _seed(svc, 6)
    page = await svc.page("alice", "ws-1", limit=2)
    assert [e.resource_id for e in page.entries] == ["t-5", "t-4"]
    rest = await svc.page("alice", "ws-1", limit=2, before=page.next_before)
    assert [e.resource_id for e in rest.entries] == ["t-0"]


async def test_this_page_reads_one_resource_and_other_workspaces_stay_apart() -> None:
    svc = service()
    await _seed(svc, 2)
    await svc.record("ws-1", "updated", "graph", "urn:g", actor_id="a")
    await svc.record("ws-2", "updated", "graph", "urn:g", actor_id="a")
    page = await svc.page("alice", "ws-1", resource_type="graph", resource_id="urn:g")
    assert [(e.workspace_id, e.resource_id) for e in page.entries] == [("ws-1", "urn:g")]
    typed = await svc.page("alice", "ws-1", resource_type="work_task")
    assert {e.resource_type for e in typed.entries} == {"work_task"}


@pytest.mark.parametrize(
    "query",
    [
        {"resource_type": "secret"},
        {"resource_id": "urn:g"},
        {"before": "not-a-cursor"},
    ],
)
async def test_a_malformed_read_is_refused(query) -> None:
    with pytest.raises(InvalidActivityQuery):
        await service().page("alice", "ws-1", **query)
