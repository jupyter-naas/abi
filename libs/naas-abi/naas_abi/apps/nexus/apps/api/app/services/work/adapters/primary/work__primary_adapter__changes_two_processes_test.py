"""One board, two API processes: a change made through one gets to an SSE client of
the other in 2 seconds or less.

* **A** is a serving engine with the Nexus API: its routes call the work service
  itself, which holds the work lease, and the engine's document relay publishes the
  outbox on the bus.
* **B** is a client engine with the Nexus API: its routes call the work service's
  NATS client only.

Both use one ``nats-server`` and one document database (PostgreSQL with
``DOCUMENT_TEST_POSTGRES_DSN``, SQLite without). Each has its own ``ChangeHub`` with
its own bus connection, and its own uvicorn server: nothing of the live path is
shared in memory. IAM is the test's, in memory (a client engine reads the same IAM
over NATS).
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.testing import Served as Http
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary import (
    work__primary_adapter__changes as changes,
)
from naas_abi.apps.nexus.apps.api.app.services.work.testing import (
    PREFIX,
    ChangeReader,
    Heard,
    activity,
    build_app,
    document_root,
    names,
    served_work,
    work_iam,
)
from naas_abi_core.services.bus.adapters.secondary.NATSJetStreamAdapter import (
    NATSJetStreamAdapter,
)
from naas_abi_core.services.bus.BusService import BusService
from naas_abi_core.services.document.DocumentOutboxRelay import DocumentOutboxRelay
from naas_abi_core.services.iam.tests.authorization_contract import nats_server
from naas_abi_core.services.work.tests.nats_support import Served as WorkOverNats

# The longest a change may take from the request that makes it to a client of the
# other process.
LIVE_SECONDS = 2.0
CHANGES = "/workspaces/ws-1/changes"


@dataclass
class Process:
    """One API process: its routes on uvicorn, and its hub."""

    name: str
    http: Http
    hub: changes.ChangeHub
    readers: list[ChangeReader]

    def client(self, user: str) -> httpx.Client:
        return httpx.Client(
            base_url=self.http.url + PREFIX, headers={"X-Test-User": user}, timeout=30
        )

    def reader(self, user: str) -> ChangeReader:
        reader = ChangeReader(self.http.url + PREFIX + CHANGES, user).start()
        self.readers.append(reader)
        return reader


@dataclass
class Two:
    nexus: NexusIam
    a: Process
    b: Process


@pytest.fixture(params=["sqlite", "postgresql"])
def two(request, tmp_path) -> Iterator[Two]:
    with (
        work_iam() as nexus,
        document_root(tmp_path, request.param) as root,
        nats_server() as url,
        served_work(nexus, root, tmp_path) as service,
        activity(),
    ):
        buses = [NATSJetStreamAdapter(url) for _ in range(3)]
        relay_bus, bus_a, bus_b = buses
        # A's engine: the relay, as the engine starts it, with the default poll interval.
        adapter: Any = root.adapter
        relay = DocumentOutboxRelay(adapter, adapter, BusService(relay_bus))
        relay.start()
        hub_a, hub_b = changes.ChangeHub(), changes.ChangeHub()
        hub_a.start(BusService(bus_a))
        hub_b.start(BusService(bus_b))
        # B's engine reaches the work service over NATS only.
        remote = WorkOverNats(service, url)
        try:
            with (
                Http(build_app(nexus, service, hub_a)) as http_a,
                Http(build_app(nexus, remote.client("api"), hub_b)) as http_b,
            ):
                a, b = Process("A", http_a, hub_a, []), Process("B", http_b, hub_b, [])
                try:
                    yield Two(nexus, a, b)
                finally:
                    for process in (a, b):
                        process.hub.stop()
                        for reader in process.readers:
                            reader.close()
                    # A stopped hub's subscription ends at its next message.
                    relay_bus.publish(changes.TOPIC, "end", b"{}")
                    time.sleep(0.2)
        finally:
            remote.stop()
            relay.stop()
            for bus in buses:
                bus.close()


def created(client: httpx.Client, path: str, body: dict[str, Any]) -> dict[str, Any]:
    answer = client.post(path, json=body)
    assert answer.status_code == 201, answer.text
    return answer.json()


def card(task_id: int, version: int | None = None) -> Any:
    """A message that names the task's card (at ``version``)."""

    def check(heard: Heard) -> bool:
        return any(
            d["collection"] == "task_cards"
            and d["id"] == str(task_id)
            and (version is None or d.get("version") == version)
            for d in heard.data["documents"]
        )

    return check


def in_time(reader: ChangeReader, check: Any, started: float, what: str) -> Heard:
    heard = reader.wait(check, what=what, timeout=10)
    elapsed = heard.at - started
    assert elapsed <= LIVE_SECONDS, f"{what}: {elapsed:.2f} s"
    return heard


def test_a_change_made_through_one_process_reaches_a_client_of_the_other(two):
    a, b = two.a, two.b
    ada_a, ada_b = a.client("ada"), b.client("ada")
    on_a, on_b = a.reader("max"), b.reader("max")
    assert (on_a.status, on_b.status) == (200, 200)

    # The first change also shows that both subscriptions are ready.
    pid = created(ada_a, "/workspaces/ws-1/projects", {"name": "web"})["id"]
    for reader in (on_a, on_b):
        reader.wait(lambda h: str(pid) in names(h.data, "projects"), what="the project")

    # Through A, to B: a task created, then moved.
    started = time.monotonic()
    task = created(ada_a, f"/projects/{pid}/tasks", {"title": "Fix the login"})
    in_time(on_b, card(task["id"]), started, "a task created through A, on B")
    started = time.monotonic()
    moved = ada_a.post(f"/tasks/{task['id']}/move", json={"stage": "ready"})
    assert moved.status_code == 200, moved.text
    in_time(on_b, card(task["id"], moved.json()["version"]), started, "its move, on B")

    # Through B, to A.
    started = time.monotonic()
    other = created(ada_b, f"/projects/{pid}/tasks", {"title": "Write the spec"})
    in_time(on_a, card(other["id"]), started, "a task created through B, on A")
    started = time.monotonic()
    moved = ada_b.post(f"/tasks/{other['id']}/move", json={"stage": "ready"})
    assert moved.status_code == 200, moved.text
    in_time(on_a, card(other["id"], moved.json()["version"]), started, "its move, on A")

    # Each process's own client hears its own changes too.
    on_a.wait(card(task["id"]), what="A's own change")
    on_b.wait(card(other["id"]), what="B's own change")


def test_a_user_without_rights_in_a_project_gets_none_of_its_changes(two):
    a, b = two.a, two.b
    ada_a, ada_b = a.client("ada"), b.client("ada")
    seen = created(ada_a, "/workspaces/ws-1/projects", {"name": "web"})["id"]
    hidden = created(ada_a, "/workspaces/ws-1/projects", {"name": "payroll"})["id"]
    two.nexus.deny(
        "mia",
        ["work:ListTasks", "work:ListProjects"],
        [f"${{scope}}/work:project/{hidden}", f"${{scope}}/work:project/{hidden}/*"],
        two.nexus.workspace("org-1", "ws-1"),
    )
    mia_a, mia_b, ada_on_b = a.reader("mia"), b.reader("mia"), b.reader("ada")
    # Ready: a change of the project Mia sees reaches each of them.
    first = created(ada_a, f"/projects/{seen}/tasks", {"title": "Login"})
    for reader in (mia_a, mia_b, ada_on_b):
        reader.wait(card(first["id"]), what="the first change")

    # The hidden project changes through both processes.
    through_a = created(ada_a, f"/projects/{hidden}/tasks", {"title": "Salaries"})
    through_b = created(ada_b, f"/projects/{hidden}/tasks", {"title": "Bonuses"})
    assert ada_b.post(f"/tasks/{through_a['id']}/move", json={"stage": "ready"}).status_code == 200
    assert ada_a.patch(f"/projects/{hidden}", json={"name": "pay"}).status_code == 200
    # Then the seen one, last.
    last = created(ada_b, f"/projects/{seen}/tasks", {"title": "Logout"})

    ada_on_b.wait(card(through_a["id"]), what="the hidden task, for Ada")
    ada_on_b.wait(card(through_b["id"]), what="the other hidden task, for Ada")
    ada_on_b.wait(lambda h: str(hidden) in names(h.data, "projects"), what="the new name")
    for reader in (mia_a, mia_b):
        reader.wait(card(last["id"]), what="the last change, for Mia")
    time.sleep(0.5)
    for reader in (mia_a, mia_b):
        assert reader.changes(hidden) == [], reader.changes(hidden)
        assert all(str(hidden) not in names(h.data, "projects") for h in reader.heard)
    # Someone of another workspace opens no stream of this one, on either process.
    for process in (a, b):
        assert process.client("carol").get(CHANGES).status_code == 404
