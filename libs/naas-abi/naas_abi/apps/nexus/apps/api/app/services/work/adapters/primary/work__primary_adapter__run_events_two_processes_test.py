"""A run's events through a client engine: two API processes on one ``nats-server``.

* **A** is a serving engine with the Nexus API: the work service holds the work lease,
  and the ``agent_session`` service runs the run's agent (the fake ACP agent).
* **B** is a client engine with the Nexus API: its routes call the work service's NATS
  client only, and it has no ``agent_session`` service. Its
  ``/runs/{run_id}/events`` reads the ``run_events`` stream of the serving engine,
  which keeps the events of the run's stay.

Both use one document database (PostgreSQL with ``DOCUMENT_TEST_POSTGRES_DSN``,
SQLite without). Each has its own uvicorn server. IAM is the test's, in memory.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

import pytest
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.testing import (
    Served,
    SseReader,
    build_service,
)
from naas_abi.apps.nexus.apps.api.app.services.work.adapters.primary.work__primary_adapter__FastAPI_runs_test import (  # noqa: E501
    SESSIONS,
    World,
    _served_work,
    _started,
    build_app,
)
from naas_abi.apps.nexus.apps.api.app.services.work.testing import (
    PREFIX,
    WITHOUT_FEATURE,
    activity,
    document_root,
    wait_for,
    work_iam,
)
from naas_abi_core.services.iam.tests.authorization_contract import nats_server
from naas_abi_core.services.work.tests.nats_support import Served as WorkOverNats


@dataclass
class Two:
    a: World  # the serving engine's API, with the agent sessions
    b: Served  # the client engine's API

    def events_url(self, task_id: int, run_id: str) -> str:
        """The run's events, through B."""
        return f"{self.b.url}{PREFIX}/tasks/{task_id}/runs/{run_id}/events"


@pytest.fixture(params=["sqlite", "postgresql"])
def two(request, tmp_path) -> Iterator[Two]:
    with (
        work_iam() as nexus,
        document_root(tmp_path, request.param) as root,
        activity(),
        nats_server() as url,
    ):
        agent = build_service(tmp_path, nexus, root)
        agent.start_runner("engine-1")
        work = _served_work(nexus, root, tmp_path, agent)
        remote = WorkOverNats(work, url)
        try:
            with (
                Served(build_app(nexus, work, agent)) as http_a,
                # B has no agent session service: only the work service's NATS client.
                Served(build_app(nexus, remote.client("api"), None)) as http_b,
            ):
                yield Two(World(nexus, work, agent, http_a, tmp_path / "agents"), http_b)
        finally:
            remote.stop()
            work.host.stop()
            agent.stop_runner()


def test_a_reader_on_the_client_engine_gets_the_run_s_events(two):
    task_id, run = _started(two.a)
    session_id = run["session_id"]
    # Vera, a viewer, reads the task: through B she follows the run to the end of its turn.
    reader = SseReader(
        two.events_url(task_id, run["id"]),
        user="vera",
        stop_when=lambda e: e.event == "turn_end",
    ).start()
    reader.wait(lambda e: e.event == "user_message", "the brief")
    assert reader.status == 200
    assert reader.response_headers["content-type"].startswith("text/event-stream")
    assert all(e.data["session_id"] == session_id for e in reader.events)
    two.a.release(session_id)
    reader.join()
    assert reader.events[-1].data["data"]["stop_reason"] == "end_turn"
    ids = [e.id for e in reader.events]
    assert ids == sorted(set(ids))
    # A stream starts after ``Last-Event-ID``: the events after it, and only those.
    last = ids[-1]
    later = SseReader(
        two.events_url(task_id, run["id"]),
        user="vera",
        headers={"Last-Event-ID": str(last - 1)},
        stop_when=lambda e: True,
    ).start()
    later.join()
    assert [e.id for e in later.events] == [last]

    # A stop through B ends the run: the stream ends after the run's last turn.
    stopping = SseReader(two.events_url(task_id, run["id"]), user="max").start()
    stopping.wait(lambda e: e.id == last, "the events so far")
    stopped = two.b.client("max").post(f"{PREFIX}/tasks/{task_id}/runs/{run['id']}/stop")
    assert stopped.status_code == 200, stopped.text
    stopping.join()
    assert stopping.status == 200 and stopping.ended


def test_a_user_without_get_task_gets_a_404_from_the_client_engine(two):
    task_id, run = _started(two.a)
    url = f"{PREFIX}/tasks/{task_id}/runs/{run['id']}/events"
    # Carol, an admin of ws-2, does not read the task; Dave may not use the feature.
    for person in ("carol", WITHOUT_FEATURE):
        reader = SseReader(f"{two.b.url}{url}", user=person).start().join()
        assert reader.status == 404, person
    # Vera, without GetTask (nor ListTasks) in ws-1, does not see it either.
    workspace = two.a.nexus.workspace("org-1", "ws-1")
    two.a.nexus.deny("vera", ["work:GetTask", "work:ListTasks"], ["${scope}/*"], workspace)
    assert two.b.client("vera").get(url).status_code == 404
    # A run that does not exist, and a task that does not exist, are not found.
    ada = two.b.client("ada")
    assert ada.get(f"{PREFIX}/tasks/{task_id}/runs/no-such-run/events").status_code == 404
    assert ada.get(f"{PREFIX}/tasks/999999/runs/{run['id']}/events").status_code == 404
    two.a.release(run["session_id"])


def test_what_the_owner_does_with_the_session_after_the_run_is_not_given_on_the_client_engine(
    two,
):
    task_id, run = _started(two.a)
    session_id = run["session_id"]
    stopped = two.b.client("max").post(f"{PREFIX}/tasks/{task_id}/runs/{run['id']}/stop")
    assert stopped.status_code == 200, stopped.text
    wait_for(lambda: two.a.turn_ends(session_id) == ["cancelled"], what="the cancel")
    wait_for(lambda: two.a.state(session_id) == "stopped", what="its agent's stop")
    # Mia, its owner, uses her session (through A, which serves agent sessions).
    later = two.a.client("mia").post(f"{SESSIONS}/{session_id}/prompt", json={"content": "text"})
    assert later.status_code == 202, later.text
    turn = later.json()["turn_id"]
    wait_for(lambda: len(two.a.turn_ends(session_id)) == 2, what="her own turn")

    reader = SseReader(two.events_url(task_id, run["id"]), user="vera").start().join()

    assert reader.status == 200 and reader.ended
    assert turn not in {e.data["turn_id"] for e in reader.events}
    assert any(
        e.event == "turn_end" and e.data["data"]["stop_reason"] == "cancelled"
        for e in reader.events
    )
