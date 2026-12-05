"""The board's live changes in one API process: the routes write, the document relay
publishes the outbox on a bus, the process's hub hears it, and each SSE stream of the
workspace sends what its caller may hear. The bus is in memory here; the test of two
API processes on a real ``nats-server`` is ``..._changes_two_processes_test.py``.

The people and workspaces are those of ``services/work/testing.py``.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.testing import Served
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary import (
    work__primary_adapter__changes as changes,
)
from naas_abi.apps.nexus.apps.api.app.services.work.testing import (
    PREFIX,
    WITHOUT_FEATURE,
    ChangeReader,
    Clients,
    activity,
    build_app,
    document_root,
    names,
    served_work,
    wait_for,
    work_iam,
)
from naas_abi_core.engine.call_context import ANONYMOUS
from naas_abi_core.services.document.DocumentOutboxRelay import DocumentOutboxRelay
from naas_abi_core.services.document.DocumentPort import OutboxEvent
from naas_abi_core.services.work.store.change_events import Change, OutboxChangeEvents
from naas_abi_core.services.work.store.documents import NAMESPACE, Partition
from naas_abi_core.services.work.WorkService import WorkService

CHANGES = "/workspaces/ws-1/changes"


class Bus:
    """A bus in memory: each publish calls every subscriber, as pub/sub does."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.subscribed: list[tuple[str, str, Callable[[bytes], None]]] = []

    def subscribe(self, topic: str, routing_key: str, callback: Callable[[bytes], None]) -> Any:
        with self._lock:
            self.subscribed.append((topic, routing_key, callback))
        return threading.Thread()

    def publish(self, topic: str, routing_key: str, payload: bytes) -> None:
        with self._lock:
            found = [s for s in self.subscribed if s[0] == topic]
        for subscription in found:
            try:
                subscription[2](payload)
            except StopIteration:
                with self._lock:
                    self.subscribed.remove(subscription)

    def enqueue(self, topic: str, routing_key: str, payload: bytes) -> None:
        raise AssertionError("The work service's change events are published")


@dataclass
class Live:
    nexus: NexusIam
    service: WorkService
    hub: changes.ChangeHub
    bus: Bus
    served: Served
    readers: list[ChangeReader]

    def client(self, name: str) -> httpx.Client:
        return httpx.Client(
            base_url=self.served.url + PREFIX, headers={"X-Test-User": name}, timeout=30
        )

    def reader(self, name: str, path: str = CHANGES) -> ChangeReader:
        reader = ChangeReader(self.served.url + PREFIX + path, name).start()
        self.readers.append(reader)
        return reader


@contextmanager
def live_world(tmp_path: Any, hub: changes.ChangeHub | None = None) -> Iterator[Live]:
    """The served work service, the outbox relay on an in-memory bus, a live hub and
    the routes on uvicorn."""
    hub = hub or changes.ChangeHub()
    bus = Bus()
    with (
        work_iam() as nexus,
        document_root(tmp_path) as root,
        served_work(nexus, root, tmp_path) as service,
        activity(),
    ):
        adapter: Any = root.adapter
        relay = DocumentOutboxRelay(adapter, adapter, bus, poll_interval=0.1)
        relay.start()
        hub.start(bus)
        readers: list[ChangeReader] = []
        try:
            with Served(build_app(nexus, service, hub)) as served:
                try:
                    yield Live(nexus, service, hub, bus, served, readers)
                finally:
                    hub.stop()  # the streams end before the server does
                    for reader in readers:
                        reader.close()
        finally:
            hub.stop()
            relay.stop()


@pytest.fixture
def live(tmp_path) -> Iterator[Live]:
    with live_world(tmp_path) as world:
        yield world


def created(client: httpx.Client, path: str, body: dict[str, Any]) -> dict[str, Any]:
    answer = client.post(path, json=body)
    assert answer.status_code == 201, answer.text
    return answer.json()


def envelope(partition: str, payload: dict[str, Any], **changed: Any) -> bytes:
    """A bus message as the relay sends it."""
    fields: dict[str, Any] = {
        "namespace": NAMESPACE,
        "partition": partition,
        "seq": 1,
        "type": "work.changed",
        "payload": payload,
        "delivery": "publish",
        "created_at": datetime.now(UTC),
        **changed,
    }
    return OutboxEvent(**fields).envelope()


# -- what a stream reads from the bus ----------------------------------------------------


def test_a_change_event_of_the_store_is_read_with_its_ids_and_versions():
    events = OutboxChangeEvents()
    made = events.event(
        Partition.project(42),
        "ws-1",
        [Change("tasks", "7", 3), Change("tasks", "8", deleted=True), Change("counters", "t")],
    )
    assert made is not None
    change = changes.read_change(envelope("project:42", made.payload))
    assert change is not None
    assert change.data() == {
        "workspace": "ws-1",
        "project": 42,
        "documents": [
            {"collection": "tasks", "id": "7", "version": 3},
            {"collection": "tasks", "id": "8", "deleted": True},
        ],
    }
    assert changes.sse_message(change) == (
        "event: work.changed\n"
        'data: {"workspace":"ws-1","project":42,"documents":[{"collection":"tasks","id":"7",'
        '"version":3},{"collection":"tasks","id":"8","deleted":true}]}\n\n'
    )
    # A workspace's own documents, and a change too large to name its documents.
    made = events.event(Partition.workspace("ws-1"), "ws-1", [Change("projects", "42")])
    assert made is not None
    change = changes.read_change(envelope("workspace:ws-1", made.payload))
    assert change is not None
    assert change.data() == {
        "workspace": "ws-1",
        "project": None,
        "documents": [{"collection": "projects", "id": "42"}],
    }
    every = {"workspace": "ws-1", "project": 42, "documents": [], "all": True}
    change = changes.read_change(envelope("project:42", every))
    assert change is not None and change.data() == every


TASK = {"collection": "tasks", "id": "7", "version": 3}
GOOD = {"workspace": "ws-1", "project": 42, "documents": [TASK]}


@pytest.mark.parametrize(
    ("partition", "payload", "changed"),
    [
        ("project:42", GOOD, {"namespace": "naas_abi_core.services.other"}),
        ("project:42", GOOD, {"type": "work.other"}),
        ("project:42", GOOD, {"delivery": "enqueue"}),
        ("project:43", GOOD, {}),  # the payload's project is not the partition's
        ("workspace:ws-1", GOOD, {}),
        ("workspace:ws-2", {**GOOD, "project": None}, {}),
        ("organisation:o", {**GOOD, "project": None}, {}),
        ("project:42", {**GOOD, "content": "a title"}, {}),  # a field no change has
        ("project:42", {**GOOD, "workspace": "ws 1"}, {}),
        ("project:42", {**GOOD, "workspace": None}, {}),
        ("project:42", {**GOOD, "project": "42"}, {}),
        ("project:42", {**GOOD, "documents": []}, {}),
        ("project:42", {**GOOD, "all": True}, {}),  # "all" names no document
        ("project:42", {**GOOD, "documents": [{**TASK, "title": "x"}]}, {}),
        ("project:42", {**GOOD, "documents": [{**TASK, "version": "3"}]}, {}),
        ("project:42", {**GOOD, "documents": [{**TASK, "version": 0}]}, {}),
        ("project:42", {**GOOD, "documents": [{**TASK, "deleted": True}]}, {}),
        ("project:42", {**GOOD, "documents": [{**TASK, "collection": "Tasks!"}]}, {}),
        ("project:42", {**GOOD, "documents": [{**TASK, "id": "a/b"}]}, {}),
    ],
)
def test_a_message_that_is_not_a_work_change_is_dropped(partition, payload, changed):
    assert changes.read_change(envelope(partition, payload, **changed)) is None


def test_a_message_that_is_not_an_outbox_envelope_is_dropped():
    assert changes.read_change(b"not json") is None
    assert changes.read_change(b'{"namespace": 1}') is None


# -- a stream through the routes --------------------------------------------------------


def test_a_change_made_through_the_routes_reaches_the_stream_of_its_workspace(live):
    ada, max_ = live.client("ada"), live.client("max")
    reader = live.reader("max")
    assert reader.status == 200
    assert reader.headers["content-type"].startswith("text/event-stream")
    assert reader.headers["cache-control"] == "no-cache, no-transform"
    assert reader.headers["x-accel-buffering"] == "no"
    wait_for(lambda: reader.comments, what="the first byte")
    assert reader.comments[0] == ": open"

    project = created(ada, "/workspaces/ws-1/projects", {"name": "web"})
    pid = project["id"]
    heard = reader.wait(
        lambda h: h.data["project"] is None and str(pid) in names(h.data, "projects"),
        what="the new project",
    )
    assert heard.event == "work.changed" and heard.data["workspace"] == "ws-1"

    task = created(max_, f"/projects/{pid}/tasks", {"title": "Fix the login"})
    reader.wait(
        lambda h: h.data["project"] == pid and str(task["id"]) in names(h.data, "task_cards"),
        what="the new task",
    )
    moved = max_.post(f"/tasks/{task['id']}/move", json={"stage": "ready"})
    assert moved.status_code == 200, moved.text
    reader.wait(
        lambda h: any(
            d
            == {
                "collection": "task_cards",
                "id": str(task["id"]),
                "version": moved.json()["version"],
            }
            for d in h.data["documents"]
        ),
        what="the move, with the task's new version",
    )
    # ws-2's changes go to ws-2's streams only.
    theirs = live.reader("carol", "/workspaces/ws-2/changes")
    other = created(live.client("carol"), "/workspaces/ws-2/projects", {"name": "api"})
    theirs.wait(lambda h: str(other["id"]) in names(h.data, "projects"), what="ws-2's project")
    created(ada, f"/projects/{pid}/tasks", {"title": "After"})
    reader.wait(lambda h: h.data["project"] == pid and len(reader.changes(pid)) >= 3)
    assert all(h.data["workspace"] == "ws-1" for h in reader.heard)
    assert all(h.data["workspace"] == "ws-2" for h in theirs.heard)


def test_a_change_of_a_project_goes_only_to_who_may_list_its_tasks(live):
    ada = live.client("ada")
    seen = created(ada, "/workspaces/ws-1/projects", {"name": "web"})["id"]
    hidden = created(ada, "/workspaces/ws-1/projects", {"name": "payroll"})["id"]
    one = live.nexus.workspace("org-1", "ws-1")
    live.nexus.deny(
        "mia",
        ["work:ListTasks", "work:ListProjects"],
        [f"${{scope}}/work:project/{hidden}", f"${{scope}}/work:project/{hidden}/*"],
        one,
    )
    mia, max_ = live.reader("mia"), live.reader("max")

    # In the hidden project: a task, a move, and the project's new name.
    task = created(ada, f"/projects/{hidden}/tasks", {"title": "Salaries"})
    assert ada.post(f"/tasks/{task['id']}/move", json={"stage": "ready"}).status_code == 200
    assert ada.patch(f"/projects/{hidden}", json={"name": "pay"}).status_code == 200
    max_.wait(lambda h: str(hidden) in names(h.data, "projects"), what="the renamed project")
    max_.wait(lambda h: h.data["project"] == hidden, what="the hidden project's task")
    # Then one in the project Mia sees: she hears it, and nothing of the other.
    last = created(ada, f"/projects/{seen}/tasks", {"title": "Login"})
    mia.wait(
        lambda h: str(last["id"]) in names(h.data, "task_cards"), what="the seen project's task"
    )
    max_.wait(lambda h: str(last["id"]) in names(h.data, "task_cards"))
    time.sleep(0.3)
    assert mia.changes(hidden) == []
    assert all(str(hidden) not in names(h.data, "projects") for h in mia.heard)
    # Without the deny, Mia, a Member, hears the hidden project too.
    assert len(max_.changes(hidden)) >= 2


def test_who_may_not_use_the_feature_in_the_workspace_opens_no_stream(live):
    as_ = Clients(build_app(live.nexus, live.service, live.hub))
    try:
        for who, path in [
            (WITHOUT_FEATURE, CHANGES),
            ("carol", CHANGES),  # an admin of another workspace
            ("ada", "/workspaces/nowhere/changes"),
        ]:
            answer = as_(who).get(path)
            assert answer.status_code == 404, (who, path, answer.text)
        assert live.hub.open_streams == 0
    finally:
        as_.close()
    # Without the work service, a 404 as every work route; with no live hub, a 503.
    off = Clients(build_app(live.nexus, None, live.hub))
    still = Clients(build_app(live.nexus, live.service, changes.ChangeHub()))
    try:
        assert off("ada").get(CHANGES).status_code == 404
        answer = still("ada").get(CHANGES)
        assert answer.status_code == 503
        assert answer.json()["detail"]["code"] == "UNAVAILABLE"
    finally:
        off.close()
        still.close()


def test_the_open_streams_of_a_process_are_limited_and_given_back(tmp_path):
    with live_world(tmp_path, changes.ChangeHub(max_streams=1)) as world:
        first = world.reader("max")
        assert first.status == 200
        second = world.reader("ada")
        assert second.status == 503
        # A client that goes away frees its place.
        first.close()
        wait_for(lambda: world.hub.open_streams == 0, what="the place given back")
        assert world.reader("ada").status == 200


def test_a_quiet_stream_sends_a_comment_and_ends_after_its_time_limit(tmp_path):
    hub = changes.ChangeHub(keep_alive_seconds=0.2, max_stream_seconds=1.0)
    with live_world(tmp_path, hub) as world:
        started = time.monotonic()
        reader = world.reader("max")
        wait_for(lambda: reader.ended, timeout=10, what="the end of the stream")
        assert 0.9 <= time.monotonic() - started < 5
        assert ": keep-alive" in reader.comments
        assert reader.heard == []
        wait_for(lambda: hub.open_streams == 0, what="the place given back")


def test_the_streams_end_when_the_hub_stops(live):
    reader = live.reader("max")
    wait_for(lambda: live.hub.open_streams == 1)
    live.hub.stop()
    wait_for(lambda: reader.ended, timeout=5, what="the end of the stream")
    wait_for(lambda: live.hub.open_streams == 0)
    assert not live.hub.live
    # Its subscription ends at the next message on the bus.
    live.bus.publish(changes.TOPIC, "project:1", b"{}")
    assert live.bus.subscribed == []


# -- the parts -------------------------------------------------------------------------


def a_change(project: int | None = 1, *documents: changes.ChangedDocument) -> changes.BoardChange:
    return changes.BoardChange(
        "ws-1", project, documents or (changes.ChangedDocument("tasks", "1", 1),)
    )


def test_a_slow_stream_loses_what_waits_and_gets_a_reset():
    async def run() -> list[Any]:
        hub = changes.ChangeHub(queue_size=2)
        hub.start(Bus())
        listener = hub.open("ws-1")
        assert listener is not None
        for _ in range(5):
            assert hub.deliver(a_change()) == 1
        await asyncio.sleep(0)
        found = [await listener.next(0.05) for _ in range(3)]
        listener.close()
        assert hub.open_streams == 0
        return found

    assert asyncio.run(run()) == [changes.RESET, None, None]
    assert changes.reset_message("ws-1") == 'event: reset\ndata: {"workspace":"ws-1"}\n\n'


class CountingIam:
    def __init__(self, allowed: bool = True, container: str | None = None) -> None:
        self.allowed, self.registered = allowed, container
        self.asked: list[tuple[str, str]] = []

    def container(self, service: str, type_: str, id_: str) -> str | None:
        return self.registered

    def authorize(self, action: str, resource: str) -> Any:
        self.asked.append((action, resource))
        return type("Decision", (), {"allowed": self.allowed})()


WS = "abi:nexus:organization/org-1/nexus:workspace/ws-1"


async def _yes() -> bool:
    return True


def test_a_stream_keeps_each_decision_for_its_check_time(monkeypatch):
    iam = CountingIam()
    monkeypatch.setattr(changes, "_iam", lambda: iam)
    now = [100.0]
    rights = changes.StreamRights(ANONYMOUS, WS, _yes, check_seconds=30, clock=lambda: now[0])

    async def run() -> None:
        assert await rights.visible(a_change(5)) is not None
        assert await rights.visible(a_change(5)) is not None
        assert len(iam.asked) == 1
        now[0] += 29
        await rights.visible(a_change(5))
        assert len(iam.asked) == 1
        now[0] += 2
        await rights.visible(a_change(5))
        assert len(iam.asked) == 2
        # Another project is its own decision.
        await rights.visible(a_change(6))
        assert len(iam.asked) == 3

    asyncio.run(run())
    # The name of a project's tasks, in the workspace's container.
    assert iam.asked[0] == ("work:ListTasks", f"{WS}/work:project/5/work:task/-")


def test_a_project_registered_outside_the_workspace_gives_nothing(monkeypatch):
    elsewhere = "abi:nexus:organization/org-1/nexus:workspace/ws-2/work:project/5"
    iam = CountingIam(container=elsewhere)
    monkeypatch.setattr(changes, "_iam", lambda: iam)
    rights = changes.StreamRights(ANONYMOUS, WS, _yes)
    assert asyncio.run(rights.visible(a_change(5))) is None
    assert iam.asked == []


def test_of_a_workspace_change_a_stream_drops_the_projects_its_caller_may_not_list(monkeypatch):
    iam = CountingIam()
    monkeypatch.setattr(changes, "_iam", lambda: iam)

    def authorize(action: str, resource: str) -> Any:
        iam.asked.append((action, resource))
        return type("Decision", (), {"allowed": not resource.endswith("/6")})()

    monkeypatch.setattr(iam, "authorize", authorize)
    rights = changes.StreamRights(ANONYMOUS, WS, _yes)
    workflow = changes.ChangedDocument("workflows", "2", 4)
    change = a_change(
        None,
        changes.ChangedDocument("projects", "5", 2),
        changes.ChangedDocument("projects", "6", 1),
        workflow,
    )
    found = asyncio.run(rights.visible(change))
    assert found is not None and [d.id for d in found.documents] == ["5", "2"]
    assert ("work:ListProjects", f"{WS}/work:project/6") in iam.asked
    only = a_change(None, changes.ChangedDocument("projects", "6", 1))
    assert asyncio.run(rights.visible(only)) is None


def test_a_failed_check_sends_nothing_and_keeps_nothing(monkeypatch):
    calls = [0]

    def unavailable() -> Any:
        calls[0] += 1
        raise RuntimeError("IAM is not reachable")

    monkeypatch.setattr(changes, "_iam", unavailable)
    rights = changes.StreamRights(ANONYMOUS, WS, _yes)
    assert asyncio.run(rights.visible(a_change(5))) is None
    assert asyncio.run(rights.visible(a_change(5))) is None
    assert calls[0] == 2


def test_a_stream_ends_when_the_feature_is_refused_again(monkeypatch):
    monkeypatch.setattr(changes, "_iam", lambda: CountingIam())

    async def refused() -> bool:
        return False

    async def run() -> list[str]:
        hub = changes.ChangeHub(check_seconds=0.2)
        hub.start(Bus())
        listener = hub.open("ws-1")
        assert listener is not None
        rights = changes.StreamRights(ANONYMOUS, WS, refused, check_seconds=0.2)
        body = changes.ChangeStream(hub, listener, rights)
        sent = [message async for message in body.events()]
        assert hub.open_streams == 0
        return sent

    started = time.monotonic()
    assert asyncio.run(run()) == [f"retry: {changes.RETRY_MS}\n: open\n\n"]
    assert time.monotonic() - started < 2


def test_the_context_of_a_stream_is_its_callers(monkeypatch):
    """The checks run as the caller the stream was opened for, in a worker thread."""
    from naas_abi_core.engine.call_context import current_call_context

    seen: list[Any] = []
    iam = CountingIam()

    def authorize(action: str, resource: str) -> Any:
        seen.append(current_call_context())
        return type("Decision", (), {"allowed": True})()

    monkeypatch.setattr(iam, "authorize", authorize)
    monkeypatch.setattr(changes, "_iam", lambda: iam)
    caller = replace(ANONYMOUS, container=WS)
    rights = changes.StreamRights(caller, WS, _yes)
    asyncio.run(rights.visible(a_change(5)))
    assert seen == [caller]


class ModuleServices:
    """A module's engine services (``EngineProxy``): ``bus``, and no ``bus_available``."""

    def __init__(self, bus: Bus | None) -> None:
        self._bus = bus

    def work_available(self) -> bool:
        return True

    @property
    def bus(self) -> Bus:
        assert self._bus is not None, "Bus service is not initialized"
        return self._bus


@pytest.mark.parametrize("has_bus", [True, False])
def test_the_api_starts_its_hub_on_the_bus_of_its_module_engine(monkeypatch, has_bus):
    from naas_abi import ABIModule

    bus = Bus() if has_bus else None
    engine = type("Engine", (), {"services": ModuleServices(bus)})()
    module = type("Module", (), {"engine": engine})()
    monkeypatch.setattr(ABIModule, "get_instance", classmethod(lambda cls: module))
    hub = changes.ChangeHub()
    monkeypatch.setattr(changes, "HUB", hub)
    assert changes.start_on_engine() is has_bus
    assert hub.live is has_bus
    if bus is not None:
        assert [(t, k) for t, k, _ in bus.subscribed] == [(changes.TOPIC, "#")]
