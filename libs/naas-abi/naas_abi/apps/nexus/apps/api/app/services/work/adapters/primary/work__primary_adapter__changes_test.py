"""The board's live changes in one API process: the routes write, the document relay
publishes the outbox on a bus, the process's hub hears it, and each SSE stream of the
workspace sends what its caller may hear. The bus is in memory here; the test of two
API processes on a real ``nats-server`` is ``..._changes_two_processes_test.py``.

The people and workspaces are those of ``services/work/testing.py``.
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import signal
import subprocess
import sys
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
    grouped_iam,
    names,
    served_work,
    wait_for,
    work_iam,
)
from naas_abi_core.engine.call_context import ANONYMOUS, as_service_account
from naas_abi_core.engine.call_context_types import CallContext, Principal
from naas_abi_core.services.document.DocumentOutboxRelay import DocumentOutboxRelay
from naas_abi_core.services.document.DocumentPort import OutboxEvent
from naas_abi_core.services.work.coordinators.domain.models import project_key
from naas_abi_core.services.work.store.change_events import Change, OutboxChangeEvents
from naas_abi_core.services.work.store.documents import NAMESPACE, Partition
from naas_abi_core.services.work.WorkService import WorkService

CHANGES = "/workspaces/ws-1/changes"


class Bus:
    """A bus in memory: each publish calls every subscriber, as pub/sub does. Each
    subscription has its thread, as a bus adapter's: it runs until its callback
    raises ``StopIteration``, or until ``fail`` ends it (a lost connection)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.subscribed: list[tuple[str, str, Callable[[bytes], None]]] = []
        self._ends: dict[int, threading.Event] = {}
        self.refuse = False

    def subscribe(self, topic: str, routing_key: str, callback: Callable[[bytes], None]) -> Any:
        if self.refuse:
            raise ConnectionRefusedError("the bus is not reachable")
        end = threading.Event()
        subscription = (topic, routing_key, callback)
        with self._lock:
            self.subscribed.append(subscription)
            self._ends[id(subscription)] = end
        thread = threading.Thread(target=end.wait, daemon=True)
        thread.start()
        return thread

    def _end(self, subscription: tuple[str, str, Callable[[bytes], None]]) -> None:
        with self._lock:
            if subscription in self.subscribed:
                self.subscribed.remove(subscription)
            end = self._ends.pop(id(subscription), None)
        if end is not None:
            end.set()

    def fail(self) -> None:
        """End every subscription's thread, as a lost connection does."""
        with self._lock:
            found = list(self.subscribed)
        for subscription in found:
            self._end(subscription)

    def publish(self, topic: str, routing_key: str, payload: bytes) -> None:
        with self._lock:
            found = [s for s in self.subscribed if s[0] == topic]
        for subscription in found:
            try:
                subscription[2](payload)
            except StopIteration:
                self._end(subscription)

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
def live_world(
    tmp_path: Any,
    hub: changes.ChangeHub | None = None,
    *,
    organisations: bool = False,
    grouped: bool = False,
) -> Iterator[Live]:
    """The served work service, the outbox relay on an in-memory bus, a live hub and
    the routes on uvicorn. ``organisations``: with the organisations' coordinators and
    Masters; ``grouped``: ``ws-1`` as Nexus makes it (``grouped_iam``), and calls that name
    each person as Nexus does, by their Nexus id."""
    hub = hub or changes.ChangeHub()
    bus = Bus()
    with contextlib.ExitStack() as stack:
        nexus = (
            stack.enter_context(grouped_iam()).nexus if grouped else stack.enter_context(work_iam())
        )
        with _live(tmp_path, hub, bus, nexus, organisations, by_nexus_id=grouped) as live:
            yield live


@contextmanager
def _live(
    tmp_path: Any,
    hub: changes.ChangeHub,
    bus: Bus,
    nexus: NexusIam,
    organisations: bool,
    by_nexus_id: bool = False,
) -> Iterator[Live]:
    with (
        document_root(tmp_path) as root,
        served_work(nexus, root, tmp_path, organisations=organisations) as service,
        activity(),
    ):
        adapter: Any = root.adapter
        relay = DocumentOutboxRelay(adapter, adapter, bus, poll_interval=0.1)
        relay.start()
        hub.start(bus)
        readers: list[ChangeReader] = []
        try:
            with Served(build_app(nexus, service, hub, by_nexus_id=by_nexus_id)) as served:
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
MINE = {"collection": "coordinator_log", "id": "org-1:4", "version": 1, "person": "usr_ann"}
OF_ORG = {"workspace": None, "project": None, "organisation": "org-1", "documents": [MINE]}


def test_a_change_names_the_person_of_a_document_and_never_sends_it():
    made = OutboxChangeEvents().event(
        Partition.organisation("org-1"),
        None,
        [Change("coordinator_log", "org-1:4", 1, person="usr_ann"), Change("other", "x")],
    )
    assert made is not None and made.payload == OF_ORG
    change = changes.read_change(envelope("organisation:org-1", made.payload))
    assert change is not None
    assert (change.organisation, change.workspace, change.project) == ("org-1", "", None)
    assert change.documents[0].person == "usr_ann"
    assert change.data()["documents"] == [
        {"collection": "coordinator_log", "id": "org-1:4", "version": 1}
    ]
    mine = {**GOOD, "documents": [{**TASK, "person": "usr_ann"}]}
    read = changes.read_change(envelope("project:42", mine))
    assert read is not None and read.documents[0].person == "usr_ann"
    assert read.data() == GOOD
    every = {**OF_ORG, "documents": [], "all": True}
    read = changes.read_change(envelope("organisation:org-1", every))
    assert read is not None and read.all and read.organisation == "org-1"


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
        ("project:42", {**GOOD, "documents": [{**TASK, "person": "a/b"}]}, {}),
        ("project:42", {**GOOD, "documents": [{**TASK, "person": 7}]}, {}),
        ("project:42", {**GOOD, "organisation": "org-1"}, {}),
        # An organisation's change: of its own partition, with no workspace or project,
        # and only documents of a person.
        ("organisation:org-2", OF_ORG, {}),
        ("organisation:org-1", {**OF_ORG, "workspace": "ws-1"}, {}),
        ("organisation:org-1", {**OF_ORG, "project": 4}, {}),
        ("organisation:org-1", {**OF_ORG, "organisation": None}, {}),
        ("organisation:org-1", {**OF_ORG, "documents": [TASK]}, {}),
        ("organisation:org-1", {**OF_ORG, "documents": []}, {}),
        ("platform", {**OF_ORG}, {}),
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


def test_a_schedule_changed_through_the_routes_reaches_the_streams_of_who_may_list_it(live):
    ada = live.client("ada")
    vera = live.reader("vera")  # a Viewer lists the schedules
    pid = created(ada, "/workspaces/ws-1/projects", {"name": "web"})["id"]
    made = created(
        ada,
        f"/projects/{pid}/schedules",
        {"title": "Nightly checks", "cron": "0 3 * * *", "timezone": "Europe/Paris"},
    )
    key = f"{pid}:{made['id']}"
    vera.wait(
        lambda h: h.data["project"] == pid and key in names(h.data, "schedules"),
        what="the new schedule",
    )
    paused = ada.post(f"/schedules/{made['id']}/pause")
    assert paused.status_code == 200, paused.text
    vera.wait(
        lambda h: (
            {"collection": "schedules", "id": key, "version": paused.json()["version"]}
            in h.data["documents"]
        ),
        what="the pause, with the schedule's new version",
    )
    assert ada.delete(f"/schedules/{made['id']}").status_code == 204
    vera.wait(
        lambda h: {"collection": "schedules", "id": key, "deleted": True} in h.data["documents"],
        what="the delete",
    )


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


def test_the_streams_of_one_user_are_limited(tmp_path):
    with live_world(tmp_path, changes.ChangeHub(max_user_streams=1)) as world:
        assert world.reader("max").status == 200
        second = world.reader("max")
        assert second.status == 429
        assert world.reader("ada").status == 200


def test_a_task_its_caller_may_not_list_is_not_sent_of_a_project_it_sees(live):
    ada = live.client("ada")
    pid = created(ada, "/workspaces/ws-1/projects", {"name": "web"})["id"]
    hidden = created(ada, f"/projects/{pid}/tasks", {"title": "Salaries"})
    live.nexus.deny(
        "mia",
        ["work:ListTasks"],
        [f"${{scope}}/work:project/{pid}/work:task/{hidden['id']}"],
        live.nexus.workspace("org-1", "ws-1"),
    )
    mia, max_ = live.reader("mia"), live.reader("max")
    assert ada.post(f"/tasks/{hidden['id']}/move", json={"stage": "ready"}).status_code == 200
    last = created(ada, f"/projects/{pid}/tasks", {"title": "Login"})
    for reader in (mia, max_):
        reader.wait(lambda h: str(last["id"]) in names(h.data, "task_cards"), what="the last task")
    max_.wait(lambda h: str(hidden["id"]) in names(h.data, "task_cards"), what="the move")
    time.sleep(0.3)
    heard = [d for h in mia.heard for d in h.data["documents"]]
    assert all(
        d["id"].partition(":")[0] != str(hidden["id"])
        for d in heard
        if d["collection"] != "projects"
    ), heard


def test_the_coordinators_and_masters_documents_of_a_workspace_are_not_sent(live):
    reader = live.reader("max")
    pid = created(live.client("ada"), "/workspaces/ws-1/projects", {"name": "web"})["id"]
    reader.wait(lambda h: str(pid) in names(h.data, "projects"), what="the project")
    others = {
        "workspace": "ws-1",
        "project": None,
        "documents": [
            {"collection": "coordinator_threads", "id": "org-1:work:7", "version": 2},
            {"collection": "master_sessions", "id": "org-1:ws-1:s1", "version": 1},
        ],
    }
    live.bus.publish(changes.TOPIC, "workspace:ws-1", envelope("workspace:ws-1", others))
    mixed = {
        **others,
        "documents": [*others["documents"], {"collection": "projects", "id": str(pid)}],
    }
    live.bus.publish(changes.TOPIC, "workspace:ws-1", envelope("workspace:ws-1", mixed))
    heard = reader.wait(
        lambda h: h.data["documents"] == [{"collection": "projects", "id": str(pid)}],
        what="the project alone",
    )
    time.sleep(0.3)
    sent = {d["collection"] for h in reader.heard for d in h.data["documents"]}
    # The board's documents (the project, the workspace's seeded workflows), and no other.
    assert "projects" in sent and sent <= {"projects", "workflows", "workspace_workflows"}, sent
    assert heard.data["project"] is None


def _ask_land(live: Live, person: str, project: int, task: int) -> int:
    """The coordinator of ``person`` (the id of their calls) of the project asks them to
    land the task (a step that takes an admin's right)."""

    async def ask() -> int:
        organisation = await live.service.host.organisation("org-1")
        key = project_key(project, person)
        place = await organisation.coordinators._places.place(key)
        request, _ = await organisation.requests.ask(place, task, ["land"], "It is done.")
        return request.id

    with as_service_account("engine"):
        return live.service.host.run(ask)


def _personal(reader: ChangeReader) -> set[str]:
    return {
        d["collection"]
        for h in list(reader.heard)
        for d in h.data["documents"]
        if d["collection"] in changes.PERSONAL_COLLECTIONS
    }


def test_a_person_s_coordinators_and_master_reach_their_own_streams_alone(tmp_path):
    """Two streams of Olga (two browsers) hear each change of her coordinators, of her
    organisation coordinator and of her Master; Max and Ada, in the same workspace, hear
    none of it. A request of Max's coordinator that takes an admin goes to Max and to Ada,
    who may approve it; not to Mia."""
    with live_world(tmp_path, organisations=True) as live:
        live.nexus.grant("olga", "admin", live.nexus.org("org-1"))
        olga = live.client("olga")
        pid = created(live.client("ada"), "/workspaces/ws-1/projects", {"name": "web"})["id"]
        one, two = live.reader("olga"), live.reader("olga")
        max_, ada, mia = live.reader("max"), live.reader("ada"), live.reader("mia")
        me = live.nexus.principal("olga")

        on = olga.put(f"/coordinators/project:{pid}", json={"enabled": True})
        assert on.status_code == 200, on.text
        for reader in (one, two):
            reader.wait(
                lambda h: f"project:{pid}:{me}" in names(h.data, "coordinator_configs"),
                what="the switch, in each browser",
            )
        said = olga.post(f"/coordinators/project:{pid}/messages", json={"text": "Hello"})
        assert said.status_code == 201, said.text
        two.wait(lambda h: bool(names(h.data, "coordinator_log")), what="the message")

        ws = {"workspace_id": "ws-1"}
        org = olga.put("/coordinators/organisation:org-1", params=ws, json={"enabled": True})
        assert org.status_code == 200, org.text
        heard = one.wait(
            lambda h: f"organisation:org-1:{me}" in names(h.data, "coordinator_configs"),
            what="the organisation coordinator's switch",
        )
        # An organisation's change, as a change of the stream's workspace.
        assert (heard.data["workspace"], heard.data["project"]) == ("ws-1", None)
        assert heard.data["organisation"] == "org-1"
        started = olga.post("/masters/start", params=ws)
        assert started.status_code in (200, 422), started.text
        if started.status_code == 200:
            two.wait(lambda h: bool(names(h.data, "master_sessions")), what="the Master")

        time.sleep(0.5)

        # Olga's coordinators and Master are hers alone.
        for reader in (max_, ada, mia):
            assert _personal(reader) == set(), _personal(reader)
        for reader in (one, two):
            assert all("person" not in d for h in reader.heard for d in h.data["documents"])


def test_a_request_goes_to_its_person_and_to_who_may_approve_it_alone(tmp_path):
    """In a workspace as Nexus makes it: Mia's coordinator asks her to land a task, which
    takes an admin's right. Mia and Ada (an admin, a request approver of the project)
    hear the request; Max, a Member, hears nothing of Mia's coordinator. Ada's approval
    reaches Mia's stream."""
    with live_world(tmp_path, organisations=True, grouped=True) as live:
        pid = created(live.client("ada"), "/workspaces/ws-1/projects", {"name": "web"})["id"]
        mia_, ada, max_ = live.reader("mia"), live.reader("ada"), live.reader("max")
        mia = live.client("mia")
        assert mia.put(f"/coordinators/project:{pid}", json={"enabled": True}).status_code == 200
        task = created(mia, f"/projects/{pid}/tasks", {"title": "Docs", "stage": "ready"})["id"]
        asked = _ask_land(live, "mia", pid, task)
        for reader in (mia_, ada):
            reader.wait(
                lambda h: f"org-1:{asked}" in names(h.data, "coordinator_requests"),
                what="the request, to its person and to an approver",
            )
        count = len(mia_.heard)
        approved = live.client("ada").post(
            f"/coordinators/requests/{asked}/approve", params={"workspace_id": "ws-1"}
        )
        assert approved.status_code == 200, approved.text
        mia_.wait(
            lambda h: (
                h in mia_.heard[count:]
                and f"org-1:{asked}" in names(h.data, "coordinator_requests")
            ),
            what="the approval, in Mia's stream",
        )
        time.sleep(0.5)
        assert _personal(ada) == {"coordinator_requests"}, _personal(ada)
        assert _personal(max_) == set(), _personal(max_)


# -- the parts -------------------------------------------------------------------------


def a_change(project: int | None = 1, *documents: changes.ChangedDocument) -> changes.BoardChange:
    return changes.BoardChange(
        "ws-1", project, documents or (changes.ChangedDocument("task_cards", "1", 1),)
    )


def doc(collection: str, id_: str, version: int = 1) -> changes.ChangedDocument:
    return changes.ChangedDocument(collection, id_, version)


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
        hub.stop()
        return found

    assert asyncio.run(run()) == [changes.RESET, None, None]
    assert changes.reset_message("ws-1") == 'event: reset\ndata: {"workspace":"ws-1"}\n\n'


class CountingIam:
    """IAM in memory: every name is allowed but ``denied``; ``calls`` counts the
    calls of ``filter``, ``asked`` holds each (action, name) asked."""

    def __init__(self, denied: set[str] | None = None, container: str | None = None) -> None:
        self.denied, self.registered = denied or set(), container
        self.asked: list[tuple[str, str]] = []
        self.calls = 0

    def container(self, service: str, type_: str, id_: str) -> str | None:
        return self.registered

    def filter(self, action: str, resources: Any) -> Any:
        self.calls += 1
        names = list(resources)
        self.asked += [(action, name) for name in names]
        allowed = [name for name in names if name not in self.denied]
        return type("Filtered", (), {"allowed": allowed})()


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
        assert iam.calls == 1
        now[0] += 29
        await rights.visible(a_change(5))
        assert iam.calls == 1
        now[0] += 2
        await rights.visible(a_change(5))
        assert iam.calls == 2
        # Another project is its own decision.
        await rights.visible(a_change(6))
        assert iam.calls == 3

    asyncio.run(run())
    # The task's own name, in its project, in the workspace's container.
    assert iam.asked[0] == ("work:ListTasks", f"{WS}/work:project/5/work:task/1")


def test_each_task_of_a_change_is_checked_with_its_own_name_in_one_call(monkeypatch):
    iam = CountingIam(denied={f"{WS}/work:project/5/work:task/8"})
    monkeypatch.setattr(changes, "_iam", lambda: iam)
    rights = changes.StreamRights(ANONYMOUS, WS, _yes)
    change = a_change(
        5,
        doc("task_cards", "7"),
        doc("task_cards", "8"),
        doc("task_bodies", "7:9f2c"),
        doc("task_events", "8:1700000000000000000"),
        doc("runs", "7:3:move:run"),
        doc("pull_requests", "8"),
        # Not read by the board, or naming no task: never sent.
        doc("runs", "4b3c9d0e1f2a4b5c8d7e6f5a4b3c2d1e"),
        doc("task_files", "12"),
        doc("task_notes", "5:3"),
        doc("coordinator_proposals", "org-1:4"),
    )
    found = asyncio.run(rights.visible(change))
    assert found is not None
    assert [(d.collection, d.id) for d in found.documents] == [
        ("task_cards", "7"),
        ("task_bodies", "7:9f2c"),
        ("runs", "7:3:move:run"),
    ]
    assert iam.calls == 1
    assert sorted(name for _, name in iam.asked) == [
        f"{WS}/work:project/5/work:task/7",
        f"{WS}/work:project/5/work:task/8",
    ]
    # Only denied tasks, or nothing the board reads: nothing is sent.
    assert asyncio.run(rights.visible(a_change(5, doc("task_cards", "8")))) is None
    assert asyncio.run(rights.visible(a_change(5, doc("task_files", "12")))) is None


def test_each_schedule_of_a_change_is_checked_with_its_own_name(monkeypatch):
    """A project's schedules go to who may list each one (``ListSchedules`` on its own
    name), with its tasks, in one call for each action; a schedule document of another
    project's id, or one whose id names no schedule, is not sent."""
    project = f"{WS}/work:project/5"
    iam = CountingIam(denied={f"{project}/work:schedule/3"})
    monkeypatch.setattr(changes, "_iam", lambda: iam)
    rights = changes.StreamRights(ANONYMOUS, WS, _yes)
    change = a_change(
        5,
        doc("schedules", "5:2", 4),
        doc("schedules", "5:3"),
        doc("task_cards", "7"),
        doc("schedules", "6:2"),
        doc("schedules", "5"),
        doc("schedules", "5:x"),
    )
    found = asyncio.run(rights.visible(change))
    assert found is not None
    assert [(d.collection, d.id) for d in found.documents] == [
        ("schedules", "5:2"),
        ("task_cards", "7"),
    ]
    assert found.documents[0].version == 4
    assert iam.calls == 2
    assert sorted(iam.asked) == [
        ("work:ListSchedules", f"{project}/work:schedule/2"),
        ("work:ListSchedules", f"{project}/work:schedule/3"),
        ("work:ListTasks", f"{project}/work:task/7"),
    ]
    # A deleted schedule goes too, to who may list it.
    gone = a_change(5, changes.ChangedDocument("schedules", "5:2", deleted=True))
    assert asyncio.run(rights.visible(gone)) == gone
    assert asyncio.run(rights.visible(a_change(5, doc("schedules", "5:3")))) is None


def test_all_of_a_project_goes_to_who_may_list_the_project_whatever_tasks_they_may_list(
    monkeypatch,
):
    # A grant on task 7 only: "-" (some task) is not allowed, the project is.
    project = f"{WS}/work:project/5"
    iam = CountingIam(denied={f"{project}/work:task/-", f"{project}/work:task/8"})
    monkeypatch.setattr(changes, "_iam", lambda: iam)
    rights = changes.StreamRights(ANONYMOUS, WS, _yes)
    every = changes.BoardChange("ws-1", 5, (), True)
    assert asyncio.run(rights.visible(every)) == every
    assert iam.asked == [("work:ListProjects", project)]
    found = asyncio.run(rights.visible(a_change(5, doc("task_cards", "7"), doc("task_cards", "8"))))
    assert found is not None and [d.id for d in found.documents] == ["7"]
    # Who may not list the project does not get it.
    iam.denied.add(project)
    hidden = changes.StreamRights(ANONYMOUS, WS, _yes)
    assert asyncio.run(hidden.visible(every)) is None


def test_a_project_registered_outside_the_workspace_gives_nothing(monkeypatch):
    elsewhere = "abi:nexus:organization/org-1/nexus:workspace/ws-2/work:project/5"
    iam = CountingIam(container=elsewhere)
    monkeypatch.setattr(changes, "_iam", lambda: iam)
    rights = changes.StreamRights(ANONYMOUS, WS, _yes)
    assert asyncio.run(rights.visible(a_change(5))) is None
    assert iam.asked == []


def test_of_a_workspace_change_a_stream_sends_only_what_the_board_reads_and_may_list(
    monkeypatch,
):
    iam = CountingIam(denied={f"{WS}/work:project/6", f"{WS}/work:workflow/3"})
    monkeypatch.setattr(changes, "_iam", lambda: iam)
    rights = changes.StreamRights(ANONYMOUS, WS, _yes)
    change = a_change(
        None,
        doc("projects", "5", 2),
        doc("projects", "6"),
        doc("workflows", "ws-1:2", 4),
        doc("workflows", "ws-1:3"),
        doc("workspace_workflows", "ws-1", 2),
        # The coordinator's and Master's documents of the workspace, its settings:
        # no route of the board reads them.
        doc("coordinator_threads", "org-1:work:7"),
        doc("coordinator_log", "org-1:work:7:12"),
        doc("master_sessions", "org-1:ws-1:s1"),
        doc("wait_spans", "40"),
        doc("board_settings", "ws-1"),
        doc("workspace_settings", "ws-1"),
        # A workflow of another workspace's id: not this workspace's.
        doc("workflows", "ws-2:2"),
    )
    found = asyncio.run(rights.visible(change))
    assert found is not None
    assert [(d.collection, d.id) for d in found.documents] == [
        ("projects", "5"),
        ("workflows", "ws-1:2"),
        ("workspace_workflows", "ws-1"),
    ]
    assert ("work:ListProjects", f"{WS}/work:project/6") in iam.asked
    assert ("work:ListWorkflows", f"{WS}/work:workflow/2") in iam.asked
    assert ("work:ListWorkflows", f"{WS}/work:workflow/-") in iam.asked
    assert iam.calls == 2  # one for each action
    only = a_change(None, doc("projects", "6"), doc("master_sessions", "org-1:ws-1:s1"))
    assert asyncio.run(rights.visible(only)) is None
    # "all" of a workspace: the board reads again, through the routes.
    every = changes.BoardChange("ws-1", None, (), True)
    assert asyncio.run(rights.visible(every)) == every


# -- the coordinators panel: a person's documents ---------------------------------------

ORG_1 = "abi:nexus:organization/org-1"
ANN, BOB = "usr_ann", "usr_bob"


def as_(person: str) -> CallContext:
    """A stream's context whose caller is ``person``."""
    return CallContext(principal=Principal(id=person, kind="user"))


def mine(collection: str, id_: str, person: str = ANN) -> changes.ChangedDocument:
    return changes.ChangedDocument(collection, id_, 1, person=person)


def coordinator(project: int | str, person: str = ANN, place: str = "project") -> str:
    container = {"project": f"{WS}/work:project/{project}", "workspace": WS}.get(place, ORG_1)
    return f"{container}/work:coordinator/{person}/{place}%3A{project}"


def test_a_coordinator_s_documents_go_only_to_its_person_who_may_read_it(monkeypatch):
    iam = CountingIam()
    monkeypatch.setattr(changes, "_iam", lambda: iam)
    ann = changes.StreamRights(as_(ANN), WS, _yes, workspace="ws-1")
    bob = changes.StreamRights(as_(BOB), WS, _yes, workspace="ws-1")
    change = a_change(
        5,
        mine("coordinator_configs", f"project:5:{ANN}"),
        mine("coordinator_log", "org-1:12"),
        mine("coordinator_threads", "org-1:2"),
        mine("coordinator_proposals", "org-1:3"),
        mine("coordinator_log", "org-1:13", BOB),
        doc("coordinator_log", "org-1:14"),  # of no known person: no one
        doc("coordinator_reasons", "org-1:9"),  # no page reads it
    )
    found = asyncio.run(ann.visible(change))
    assert found is not None
    assert [d.id for d in found.documents] == [f"project:5:{ANN}", "org-1:12", "org-1:2", "org-1:3"]
    # Its own coordinator's name, as the routes check it; nothing else is asked.
    assert set(iam.asked) == {("work:GetCoordinator", coordinator(5))}
    assert "person" not in changes.sse_message(found)
    seen = asyncio.run(bob.visible(change))
    assert seen is not None and [d.id for d in seen.documents] == ["org-1:13"]
    # A person who may not read their coordinator (a cap, a lost right) hears nothing of it.
    iam.denied.add(coordinator(5))
    denied = changes.StreamRights(as_(ANN), WS, _yes, workspace="ws-1")
    assert asyncio.run(denied.visible(change)) is None


def test_a_workspace_s_and_an_organisation_s_coordinator_are_named_in_their_place(monkeypatch):
    iam = CountingIam()
    monkeypatch.setattr(changes, "_iam", lambda: iam)
    ann = changes.StreamRights(as_(ANN), WS, _yes, workspace="ws-1")
    assert (ann.organisation, ann.me) == ("org-1", ANN)
    of_workspace = a_change(None, mine("coordinator_log", "org-1:12"))
    assert asyncio.run(ann.visible(of_workspace)) == of_workspace
    of_org = changes.BoardChange(
        "",
        None,
        (mine("coordinator_log", "org-1:13"), mine("master_sessions", f"person:org-1:{ANN}")),
        organisation="org-1",
    )
    found = asyncio.run(ann.visible(of_org))
    # As a change of the stream's own workspace, naming the organisation.
    assert found is not None and found.workspace == "ws-1" and found.organisation == "org-1"
    assert [d.collection for d in found.documents] == ["coordinator_log", "master_sessions"]
    assert set(iam.asked) == {
        ("work:GetCoordinator", coordinator("ws-1", place="workspace")),
        ("work:GetCoordinator", coordinator("org-1", place="organisation")),
        ("work:GetCoordinator", f"{ORG_1}/work:master/{ANN}"),
    }
    assert changes.sse_message(found).startswith(
        'event: work.changed\ndata: {"workspace":"ws-1","project":null,'
    )


def test_a_master_session_goes_to_its_person_in_its_own_partition(monkeypatch):
    iam = CountingIam()
    monkeypatch.setattr(changes, "_iam", lambda: iam)
    ann = changes.StreamRights(as_(ANN), WS, _yes, workspace="ws-1")
    # A coordinator's Master, keyed as its coordinator: checked as the coordinator.
    found = asyncio.run(ann.visible(a_change(5, mine("master_sessions", f"project:5:{ANN}"))))
    assert found is not None
    assert iam.asked == [("work:GetCoordinator", coordinator(5))]
    # A Master's document in a partition that is not its own: sent to no one.
    for change in (
        a_change(5, mine("master_sessions", f"person:org-1:{ANN}")),
        a_change(None, mine("master_sessions", f"project:5:{ANN}")),
        a_change(5, mine("master_sessions", f"odd:5:{ANN}")),
    ):
        assert asyncio.run(ann.visible(change)) is None


def test_a_request_of_another_person_goes_to_who_may_approve_one_where_it_is(monkeypatch):
    project = f"{WS}/work:project/5"
    iam = CountingIam()
    monkeypatch.setattr(changes, "_iam", lambda: iam)
    ada = changes.StreamRights(as_("usr_ada"), WS, _yes, workspace="ws-1")
    of_project = a_change(
        5, mine("coordinator_requests", "org-1:7"), mine("coordinator_log", "org-1:8")
    )
    found = asyncio.run(ada.visible(of_project))
    # The request alone: Ann's chat is hers.
    assert found is not None and [d.id for d in found.documents] == ["org-1:7"]
    assert iam.asked == [("work:ApproveRequest", project)]
    iam.asked.clear()
    of_workspace = a_change(None, mine("coordinator_requests", "org-1:9"))
    assert asyncio.run(ada.visible(of_workspace)) == of_workspace
    of_org = changes.BoardChange(
        "",
        None,
        (mine("coordinator_requests", "org-1:10"), mine("master_requests", "org-1:3")),
        organisation="org-1",
    )
    found = asyncio.run(ada.visible(of_org))
    assert found is not None and len(found.documents) == 2
    assert set(iam.asked) == {
        ("work:ApproveRequest", f"{ORG_1}/work:project/-"),
        ("work:ApproveRequest", f"{WS}/work:project/-"),
    }
    # Who may approve no request there hears none of them.
    iam.denied |= {project, f"{WS}/work:project/-", f"{ORG_1}/work:project/-"}
    mia = changes.StreamRights(as_("usr_mia"), WS, _yes, workspace="ws-1")
    for change in (of_project, of_workspace, of_org):
        assert asyncio.run(mia.visible(change)) is None


def test_the_hub_gives_an_organisation_s_change_to_the_streams_of_its_workspaces():
    async def run() -> list[int]:
        hub = changes.ChangeHub()
        hub.start(Bus())
        one = hub.open("ws-1", "ann", organisation="org-1")
        two = hub.open("ws-2", "ann", organisation="org-1")
        other = hub.open("ws-3", "ann", organisation="org-2")
        alone = hub.open("ws-4", "ann")
        assert one and two and other and alone
        of_org = changes.BoardChange(
            "", None, (mine("coordinator_log", "org-1:1"),), organisation="org-1"
        )
        counts = [hub.deliver(of_org), hub.deliver(a_change())]
        for listener in (one, two, other, alone):
            listener.close()
        counts.append(hub.deliver(of_org))
        assert hub.open_streams == 0
        hub.stop()
        return counts

    assert asyncio.run(run()) == [2, 1, 0]


def test_the_organisation_of_a_workspace_is_the_one_its_container_sits_in():
    assert changes.organisation_of("ws-1", WS) == ("org-1", ORG_1)
    alone = "abi:nexus:workspace/ws-9"
    assert changes.organisation_of("ws-9", alone) == (
        "ws-9",
        "abi:nexus:organization/ws-9",
    )


def test_a_failed_check_raises_and_keeps_nothing(monkeypatch):
    calls = [0]

    def unavailable() -> Any:
        calls[0] += 1
        raise RuntimeError("IAM is not reachable")

    monkeypatch.setattr(changes, "_iam", unavailable)
    rights = changes.StreamRights(ANONYMOUS, WS, _yes)
    for _ in range(2):
        with pytest.raises(changes.CheckFailed):
            asyncio.run(rights.visible(a_change(5)))
    assert calls[0] == 2


def test_a_stream_resets_at_the_first_failed_check_and_when_iam_answers_again(monkeypatch):
    working = [False]
    asked = [0]
    iam = CountingIam()

    def maybe() -> Any:
        asked[0] += 1
        if not working[0]:
            raise RuntimeError("IAM is not reachable")
        return iam

    monkeypatch.setattr(changes, "_iam", maybe)

    async def run() -> list[str]:
        hub = changes.ChangeHub()
        hub.start(Bus())
        listener = hub.open("ws-1")
        assert listener is not None
        body = changes.ChangeStream(hub, listener, changes.StreamRights(ANONYMOUS, WS, _yes))
        sent: list[str] = []

        async def read() -> None:
            async for message in body.events():
                sent.append(message)

        reading = asyncio.create_task(read())
        # Three changes while IAM fails: one reset, then the others are dropped.
        for project in (5, 6, 7):
            hub.deliver(a_change(project))
        await until(lambda: asked[0] == 3)
        assert len(sent) == 2
        # IAM answers again: the first change checked gives a reset (for 6 and 7).
        working[0] = True
        hub.deliver(a_change(5))
        await until(lambda: len(sent) == 3)
        # The next one goes as it is.
        hub.deliver(a_change(6))
        await until(lambda: len(sent) == 4)
        # It fails again: a reset, a drop, then a reset when IAM answers.
        working[0] = False
        for project in (8, 9):
            hub.deliver(a_change(project))
        await until(lambda: asked[0] == 7)
        working[0] = True
        hub.deliver(a_change(10))
        await until(lambda: len(sent) == 6)
        hub.stop()
        await reading
        return sent

    sent = asyncio.run(run())
    reset = changes.reset_message("ws-1")
    assert sent[1:3] == [reset, reset]
    assert sent[3].startswith("event: work.changed\n") and '"project":6' in sent[3]
    assert sent[4:] == [reset, reset]
    assert iam.calls == 3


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
        hub.stop()
        return sent

    started = time.monotonic()
    assert asyncio.run(run()) == [f"retry: {changes.RETRY_MS}\n: open\n\n"]
    assert time.monotonic() - started < 2


def test_the_context_of_a_stream_is_its_callers(monkeypatch):
    """The checks run as the caller the stream was opened for, on the pool of the checks."""
    from naas_abi_core.engine.call_context import current_call_context

    seen: list[Any] = []
    iam = CountingIam()
    trace: contextvars.ContextVar[str] = contextvars.ContextVar("trace", default="")

    def filter_(action: str, resources: Any) -> Any:
        assert trace.get() == "the request's trace"
        seen.append((current_call_context(), threading.current_thread().name))
        return type("Filtered", (), {"allowed": list(resources)})()

    monkeypatch.setattr(iam, "filter", filter_)
    monkeypatch.setattr(changes, "_iam", lambda: iam)
    caller = replace(ANONYMOUS, container=WS)
    rights = changes.StreamRights(caller, WS, _yes)

    async def run() -> None:
        trace.set("the request's trace")
        await rights.visible(a_change(5))

    asyncio.run(run())
    assert [context for context, _ in seen] == [caller]
    assert seen[0][1].startswith("work-board-check")


# -- the hub's subscription ---------------------------------------------------------------


def quick_hub(**limits: Any) -> changes.ChangeHub:
    return changes.ChangeHub(
        watch_seconds=0.02,
        resubscribe_seconds=0.05,
        max_resubscribe_seconds=0.4,
        confirm_seconds=0.15,
        **limits,
    )


async def until(check: Callable[[], bool], timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < deadline, "not in time"
        await asyncio.sleep(0.02)


def test_a_lost_subscription_keeps_the_streams_and_resets_them_when_it_is_back(caplog):
    bus = Bus()
    hub = quick_hub()

    async def run() -> None:
        assert hub.start(bus)
        listener = hub.open("ws-1")
        assert listener is not None
        await until(lambda: hub.subscribed)
        bus.refuse = True
        bus.fail()  # the connection is lost, and the bus refuses for a while
        await until(lambda: not hub.subscribed)
        await asyncio.sleep(0.3)
        # The hub is live: its streams stay open, and a new one opens.
        assert hub.live and await listener.next(0) is None
        other = hub.open("ws-1")
        assert other is not None
        bus.refuse = False
        # Back: each stream gets a reset (the changes in between are lost).
        assert await listener.next(5) is changes.RESET
        assert await other.next(5) is changes.RESET
        assert hub.subscribed and len(bus.subscribed) == 1
        bus.publish(changes.TOPIC, "project:1", envelope("project:1", GOOD_1))
        assert isinstance(await listener.next(2), changes.BoardChange)
        listener.close()
        other.close()

    with caplog.at_level("INFO", logger=changes.__name__):
        try:
            asyncio.run(run())
        finally:
            hub.stop()
    warnings = [r for r in caplog.records if r.levelname == "WARNING"]
    assert len(warnings) == 1 and "subscription ended" in warnings[0].getMessage()
    assert any("subscribed to the bus again" in r.getMessage() for r in caplog.records)


class ShortBus(Bus):
    """A bus whose subscription threads end soon after they start, as the NATS
    adapter's does when it cannot connect, until ``healthy``."""

    def __init__(self) -> None:
        super().__init__()
        self.healthy = False
        self.tries: list[float] = []

    def subscribe(self, topic: str, routing_key: str, callback: Callable[[bytes], None]) -> Any:
        self.tries.append(time.monotonic())
        if self.healthy:
            return super().subscribe(topic, routing_key, callback)
        thread = threading.Thread(target=time.sleep, args=(0.05,), daemon=True)
        thread.start()
        return thread


def test_a_try_that_does_not_hold_doubles_the_wait_and_logs_no_more_warnings(caplog):
    bus = ShortBus()
    hub = quick_hub()

    async def run() -> None:
        hub.start(bus)
        listener = hub.open("ws-1")
        assert listener is not None
        await until(lambda: len(bus.tries) >= 5, timeout=10)
        bus.healthy = True
        assert await listener.next(10) is changes.RESET
        listener.close()

    with caplog.at_level("INFO", logger=changes.__name__):
        try:
            asyncio.run(run())
        finally:
            hub.stop()
    waits = [b - a for a, b in zip(bus.tries, bus.tries[1:5], strict=False)]
    # 0.05, 0.1, 0.2, 0.4 s (and the life of each try): growing, up to the longest.
    assert all(later > earlier for earlier, later in zip(waits, waits[1:], strict=False)), waits
    assert waits[-1] >= 0.4, waits
    warnings = [r for r in caplog.records if r.levelname == "WARNING"]
    assert len(warnings) == 1, [r.getMessage() for r in warnings]
    again = [r for r in caplog.records if "subscribed to the bus again" in r.getMessage()]
    assert len(again) == 1


def test_an_old_watcher_does_not_touch_the_hub_of_a_new_start():
    bus = Bus()
    hub = quick_hub()

    async def run() -> None:
        hub.start(bus)
        hub.stop()
        hub.start(bus)
        listener = hub.open("ws-1")
        assert listener is not None
        # The first subscription ends at its next message; the second one stays.
        bus.publish(changes.TOPIC, "project:1", envelope("project:1", GOOD_1))
        assert isinstance(await listener.next(2), changes.BoardChange)
        await asyncio.sleep(0.5)  # several watch ticks of both watchers
        assert len(bus.subscribed) == 1
        assert await listener.next(0) is None  # no reset, no close
        bus.publish(changes.TOPIC, "project:1", envelope("project:1", GOOD_1))
        assert isinstance(await listener.next(2), changes.BoardChange)
        assert await listener.next(0.1) is None  # delivered once
        listener.close()

    try:
        asyncio.run(run())
    finally:
        hub.stop()


def test_a_route_of_a_hub_that_is_not_started_or_stopped_answers_503(live):
    reader = live.reader("max")
    assert reader.status == 200
    live.bus.fail()  # lost: the hub still opens streams (a reset comes when it is back)
    assert live.reader("ada").status == 200
    live.hub.stop()
    wait_for(lambda: reader.ended, timeout=5, what="the end of the stream")
    answer = live.client("max").get(CHANGES)
    assert answer.status_code == 503
    assert answer.json()["detail"]["code"] == "UNAVAILABLE"


def test_the_stream_of_a_lost_subscription_gets_a_reset_when_it_is_back(tmp_path):
    hub = quick_hub()
    with live_world(tmp_path, hub) as world:
        reader = world.reader("max")
        wait_for(lambda: reader.comments, what="the first byte")
        world.bus.fail()
        heard = reader.wait(lambda h: h.event == "reset", what="the reset", timeout=10)
        assert heard.data == {"workspace": "ws-1"} and not reader.ended
        # Changes reach it again.
        pid = created(world.client("ada"), "/workspaces/ws-1/projects", {"name": "web"})["id"]
        reader.wait(
            lambda h: h.event == "work.changed" and str(pid) in names(h.data, "projects"),
            what="the next change",
        )


def test_closed_goes_before_the_changes_that_wait():
    async def run() -> list[Any]:
        hub = changes.ChangeHub()
        hub.start(Bus())
        listener = hub.open("ws-1")
        assert listener is not None
        for _ in range(5):
            hub.deliver(a_change())
        hub.stop()
        await asyncio.sleep(0)
        found = [await listener.next(0.05) for _ in range(2)]
        listener.close()
        return found

    assert asyncio.run(run()) == [changes.CLOSED, None]


def test_a_stopped_hub_starts_again_with_one_subscription():
    bus = Bus()
    hub = quick_hub()
    assert hub.start(bus)
    hub.stop()
    assert not hub.live
    assert hub.start(bus) and hub.live
    # The first subscription ends at its next message; the second one stays.
    bus.publish(changes.TOPIC, "project:1", envelope("project:1", GOOD_1))
    assert len(bus.subscribed) == 1
    assert hub.start(bus)  # a hub that runs keeps its subscription
    assert len(bus.subscribed) == 1
    hub.stop()


GOOD_1 = {"workspace": "ws-1", "project": 1, "documents": [{"collection": "task_cards", "id": "1"}]}


# -- the exit of the server -----------------------------------------------------------------

SERVER = """
import socket, sys, threading
import uvicorn
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary import (
    work__primary_adapter__changes as changes,
)


class Bus:
    def subscribe(self, topic, routing_key, callback):
        thread = threading.Thread(target=threading.Event().wait, daemon=True)
        thread.start()
        return thread


class Rights:
    async def still_open(self):
        return True

    async def visible(self, change):
        return change


hub = changes.ChangeHub()


@asynccontextmanager
async def lifespan(app):
    hub.start(Bus())
    if sys.argv[1] == "hooked":
        assert changes.stop_on_exit(hub)
    yield
    hub.stop()


app = FastAPI(lifespan=lifespan)


@app.get("/changes")
async def stream():
    listener = hub.open("ws-1")
    return StreamingResponse(
        changes.ChangeStream(hub, listener, Rights()).events(), media_type="text/event-stream"
    )


sock = socket.socket()
sock.bind(("127.0.0.1", 0))
print(sock.getsockname()[1], flush=True)
uvicorn.Server(uvicorn.Config(app, log_level="warning")).run(sockets=[sock])
"""


@pytest.mark.parametrize("hooked", [True, False])
def test_a_served_app_with_an_open_stream_stops_at_its_exit_signal(tmp_path, hooked):
    script = tmp_path / "server.py"
    script.write_text(SERVER)
    process = subprocess.Popen(
        [sys.executable, str(script), "hooked" if hooked else "plain"],
        stdout=subprocess.PIPE,
        text=True,
    )
    reader: ChangeReader | None = None
    try:
        assert process.stdout is not None
        port = int(process.stdout.readline())
        url = f"http://127.0.0.1:{port}/changes"
        wait_for(lambda: _answers(url), timeout=20, what="the server")
        reader = ChangeReader(url, "max").start()
        wait_for(lambda: reader.comments, what="the first byte")
        process.send_signal(signal.SIGTERM)
        if hooked:
            process.wait(timeout=5)  # the stream ends, then the server
            wait_for(lambda: reader.ended, timeout=5, what="the end of the stream")
        else:
            # Without the hook, uvicorn waits for the open stream: it does not stop.
            with pytest.raises(subprocess.TimeoutExpired):
                process.wait(timeout=2)
    finally:
        if reader is not None:
            reader.close()
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)


def _answers(url: str) -> bool:
    try:
        with httpx.stream("GET", url.replace("/changes", "/docs"), timeout=1) as answer:
            return answer.status_code == 200
    except httpx.TransportError:
        return False


def test_the_exit_hook_wraps_only_uvicorns_handler_and_stops_the_hub_first(monkeypatch):
    import uvicorn

    handlers: dict[int, Any] = {}
    monkeypatch.setattr(signal, "getsignal", lambda number: handlers.get(number))
    monkeypatch.setattr(signal, "signal", lambda number, h: handlers.__setitem__(number, h))
    server = uvicorn.Server(uvicorn.Config("nowhere:app"))
    handlers[signal.SIGTERM] = server.handle_exit
    handlers[signal.SIGINT] = signal.default_int_handler  # not uvicorn's: left as it is
    hub = quick_hub()
    hub.start(Bus())
    assert changes.stop_on_exit(hub)
    assert handlers[signal.SIGINT] is signal.default_int_handler
    assert not changes.stop_on_exit(hub)  # once
    handlers[signal.SIGTERM](signal.SIGTERM, None)
    assert server.should_exit
    wait_for(lambda: not hub.live, timeout=5, what="the hub stopped")
    # Outside uvicorn (no server's handler), nothing is wrapped.
    handlers.clear()
    handlers[signal.SIGTERM] = lambda number, frame: None
    handlers[signal.SIGINT] = signal.default_int_handler
    assert not changes.stop_on_exit(quick_hub())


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
