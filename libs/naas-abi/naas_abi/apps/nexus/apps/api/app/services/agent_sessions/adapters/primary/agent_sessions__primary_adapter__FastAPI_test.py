"""The agent session routes, through the real router, a real IAM and the core
service with the fake ACP agent; the events are in the document store (SQLite, and
PostgreSQL with ``DOCUMENT_TEST_POSTGRES_DSN``).

The first test is the job's "done when": a session runs over ACP through the
routes, a client that goes away during a turn comes back with ``Last-Event-ID``
and gets every later event once, and a stopped session resumes with
``session/load``.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

import pytest
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.core.workspace_catalog_seed import live_settings
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.adapters.primary import (
    agent_sessions__primary_adapter__FastAPI as routes,
)
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.adapters.primary import (
    agent_sessions__primary_adapter__streaming as sse,
)
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.testing import (
    WITHOUT_FEATURE,
    Served,
    SseReader,
    build_app,
    build_service,
    document_root,
    flags,
    sessions_iam,
    wait_for,
)
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.repo_access import (
    canonical_repo_id,
)
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.testing import principal_of
from naas_abi_core.engine.call_context import (
    as_service_account,
    call_subject,
    current_call_context,
)
from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreDocumentAdapter import (  # noqa: E501
    EVENTS,
    NAMESPACE,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    SessionSandbox,
    SessionSandboxes,
    StartedFor,
)
from naas_abi_core.services.agent_session.AgentSessionRunner import RunnerSettings
from naas_abi_core.services.agent_session.MachinePorts import Machine, NodeFacts

pytestmark = pytest.mark.usefixtures("engine_iam")

PREFIX = "/api/agent-sessions"


@pytest.fixture
def world(request, tmp_path) -> Iterator[tuple]:
    kind = getattr(request, "param", "sqlite")
    with sessions_iam() as nexus, document_root(tmp_path, kind) as documents:
        service = build_service(tmp_path, nexus, documents)
        service.start_runner("engine-1")
        try:
            yield nexus, service, documents
        finally:
            service.stop_runner()


@pytest.fixture
def served(world) -> Iterator[Served]:
    nexus, service, _ = world
    with Served(build_app(nexus, service)) as server:
        yield server


def _state(client, session_id: str) -> str:
    return client.get(f"{PREFIX}/{session_id}").json()["state"]


def _turn_end(reader: SseReader, turn_id: str):
    return reader.wait(
        lambda e: e.event == "turn_end" and e.data["data"]["turn_id"] == turn_id,
        f"the end of turn {turn_id}",
    )


@pytest.mark.parametrize("world", ["sqlite", "postgresql"], indirect=True)
def test_a_session_runs_over_acp_through_the_routes_and_its_stream_resumes(world, served):
    _, service, documents = world
    alice = served.client("alice")

    # Start, then follow the stream from the start.
    started = alice.post(
        PREFIX, json={"workspace_id": "ws-1", "profile_id": "fake", "title": "First"}
    )
    assert started.status_code == 201, started.text
    session = started.json()
    sid = session["id"]
    assert session["state"] == "starting" and session["workspace_id"] == "ws-1"
    stream_url = f"{served.url}{PREFIX}/{sid}/stream"
    first = SseReader(stream_url, stop_when=lambda e: e.event == "permission").start()
    wait_for(lambda: _state(alice, sid) == "idle", what="idle")
    assert first.status == 200
    assert first.response_headers["content-type"].startswith("text/event-stream")
    assert first.response_headers["x-accel-buffering"] == "no"
    assert "no-cache" in first.response_headers["cache-control"]

    # A turn with text, a tool call, a diff, a plan and usage.
    prompted = alice.post(f"{PREFIX}/{sid}/prompt", json={"content": "text tool diff plan usage"})
    assert prompted.status_code == 202, prompted.text
    turn = prompted.json()["turn_id"]
    assert _turn_end(first, turn).data["data"]["stop_reason"] == "end_turn"
    kinds = {e.event for e in first.events}
    for kind in ("status", "mode", "turn_start", "user_message", "text", "tool_call", "diff"):
        assert kind in kinds, kind
    for kind in ("plan", "usage", "turn_end"):
        assert kind in kinds, kind
    # A second prompt during the turn is refused.
    wait_for(lambda: _state(alice, sid) == "idle", what="idle")

    # A permission request: the first client goes away as soon as it sees it.
    turn = alice.post(f"{PREFIX}/{sid}/prompt", json={"content": "permission"}).json()["turn_id"]
    first.join()
    assert first.stopped
    request = first.events[-1].data["data"]
    busy = alice.post(f"{PREFIX}/{sid}/prompt", json={"content": "text"})
    assert busy.status_code == 409 and busy.json()["detail"]["code"] == "TURN_RUNNING"
    wrong = alice.post(
        f"{PREFIX}/{sid}/answers/{request['request_id']}", json={"option_id": "maybe"}
    )
    assert wrong.status_code == 422 and wrong.json()["detail"]["code"] == "INVALID_ANSWER"
    # Answered while no client reads: the tool runs and the turn ends.
    answered = alice.post(
        f"{PREFIX}/{sid}/answers/{request['request_id']}", json={"option_id": "allow"}
    )
    assert answered.status_code == 204, answered.text
    again = alice.post(
        f"{PREFIX}/{sid}/answers/{request['request_id']}", json={"option_id": "allow"}
    )
    assert again.status_code == 409 and again.json()["detail"]["code"] == "REQUEST_NOT_OPEN"
    wait_for(lambda: _state(alice, sid) == "idle", what="idle")

    # The client comes back with Last-Event-ID: every later event, once.
    last_seen = first.events[-1].id
    second = SseReader(stream_url, headers={"Last-Event-ID": str(last_seen)}).start()
    end = _turn_end(second, turn)
    assert end.data["data"]["stop_reason"] == "end_turn"
    assert second.events[0].id == last_seen + 1
    assert "permission_answer" in {e.event for e in second.events}

    # A cancel during a turn.
    turn = alice.post(f"{PREFIX}/{sid}/prompt", json={"content": "wait"}).json()["turn_id"]
    second.wait(lambda e: e.event == "turn_start" and e.data["data"]["turn_id"] == turn)
    cancelled = alice.post(f"{PREFIX}/{sid}/cancel")
    assert cancelled.status_code == 200 and cancelled.json() == {"cancelled": True}
    assert _turn_end(second, turn).data["data"]["stop_reason"] == "cancelled"
    wait_for(lambda: _state(alice, sid) == "idle", what="idle")
    assert alice.post(f"{PREFIX}/{sid}/cancel").json() == {"cancelled": False}

    # An engine restart during a turn: the turn ends interrupted, the session stays.
    turn = alice.post(f"{PREFIX}/{sid}/prompt", json={"content": "wait"}).json()["turn_id"]
    second.wait(lambda e: e.event == "turn_start" and e.data["data"]["turn_id"] == turn)
    service.stop_runner()
    assert _turn_end(second, turn).data["data"]["stop_reason"] == "interrupted"
    assert _state(alice, sid) == "stopped"
    # With no runner in the process, a cancel is UNAVAILABLE, as a prompt is.
    refused = alice.post(f"{PREFIX}/{sid}/cancel")
    assert refused.status_code == 503 and refused.json()["detail"]["code"] == "UNAVAILABLE"
    service.start_runner("engine-1")

    # A new prompt resumes the stopped session with session/load; the updates it
    # sends again are not stored again.
    stored_before = alice.get(f"{PREFIX}/{sid}").json()["last_seq"]
    turn = alice.post(f"{PREFIX}/{sid}/prompt", json={"content": "text"}).json()["turn_id"]
    assert _turn_end(second, turn).data["data"]["stop_reason"] == "end_turn"
    after = [e for e in list(second.events) if e.id > stored_before]
    turn_start = next(i for i, e in enumerate(after) if e.event == "turn_start")
    assert [e.event for e in after[:turn_start]] == ["status", "status"]
    assert after[0].data["data"]["detail"] == "resume"
    wait_for(lambda: _state(alice, sid) == "idle", what="idle")

    # Close: the stream ends after the last event of the closed session.
    closed = alice.post(f"{PREFIX}/{sid}/close")
    assert closed.status_code == 200 and closed.json()["state"] == "closed"
    second.join()
    assert second.ended
    assert second.events[-1].event == "status"
    assert second.events[-1].data["data"]["state"] == "closed"
    assert alice.post(f"{PREFIX}/{sid}/close").json()["state"] == "closed"

    # Every event reached the clients once, in order, with no gap.
    last_seq = alice.get(f"{PREFIX}/{sid}").json()["last_seq"]
    received = [e.id for e in first.events] + [e.id for e in second.events]
    assert received == list(range(1, last_seq + 1))

    # The events are in the document store, in seq order; the page route reads them.
    stored = documents.for_namespace(NAMESPACE)
    ids = [f"{sid}#{seq:020d}" for seq in range(1, last_seq + 1)]
    assert all(stored.exists(EVENTS, doc_id) for doc_id in ids)
    assert not stored.exists(EVENTS, f"{sid}#{last_seq + 1:020d}")
    page = alice.get(f"{PREFIX}/{sid}/events", params={"after_seq": 0, "limit": 500}).json()
    assert [e["seq"] for e in page["items"]] == list(range(1, last_seq + 1))
    assert [e["kind"] for e in page["items"]] == [e.event for e in first.events + second.events]
    tail = alice.get(f"{PREFIX}/{sid}/events", params={"after_seq": last_seq - 2}).json()
    assert [e["seq"] for e in tail["items"]] == [last_seq - 1, last_seq]
    wait_for(lambda: sse.OPEN_STREAMS.count == 0, what="the streams to close")


def test_the_stream_starts_after_last_event_id_else_after_seq(world, served):
    alice = served.client("alice")
    sid = alice.post(PREFIX, json={"workspace_id": "ws-1", "profile_id": "fake"}).json()["id"]
    wait_for(lambda: _state(alice, sid) == "idle", what="idle")
    alice.post(f"{PREFIX}/{sid}/close")
    total = alice.get(f"{PREFIX}/{sid}").json()["last_seq"]
    url = f"{served.url}{PREFIX}/{sid}/stream"

    everything = SseReader(url).start().join()
    assert [e.id for e in everything.events] == list(range(1, total + 1))
    by_query = SseReader(f"{url}?after_seq={total - 1}").start().join()
    assert [e.id for e in by_query.events] == [total]
    # Last-Event-ID wins over after_seq: what a browser sends when it connects again.
    by_header = (
        SseReader(f"{url}?after_seq=0", headers={"Last-Event-ID": str(total - 2)}).start().join()
    )
    assert [e.id for e in by_header.events] == [total - 1, total]
    # A stream after the last event of a closed session ends at once.
    nothing = SseReader(url, headers={"Last-Event-ID": str(total)}).start().join()
    assert nothing.events == [] and nothing.ended
    bad = SseReader(url, headers={"Last-Event-ID": "abc"}).start().join()
    assert bad.status == 422
    message = everything.events[0]
    assert message.data["seq"] == message.id and message.data["kind"] == message.event
    assert message.data["session_id"] == sid


def test_a_quiet_stream_gets_keep_alives_and_a_client_that_goes_away_frees_it(
    world, served, monkeypatch
):
    monkeypatch.setattr(sse, "KEEP_ALIVE_SECONDS", 0.2)
    monkeypatch.setattr(sse, "READ_SECONDS", 0.05)
    alice = served.client("alice")
    sid = alice.post(PREFIX, json={"workspace_id": "ws-1", "profile_id": "fake"}).json()["id"]
    wait_for(lambda: _state(alice, sid) == "idle", what="idle")
    reader = SseReader(f"{served.url}{PREFIX}/{sid}/stream", stop_when=lambda e: False).start()
    wait_for(lambda: ": keep-alive" in reader.comments, what="a keep-alive")
    assert reader.comments[0] == ": open"
    assert sse.OPEN_STREAMS.count == 1
    # Going away closes nothing but the stream: the session is still live.
    reader.stop_when = lambda e: True
    alice.post(f"{PREFIX}/{sid}/prompt", json={"content": "text"})
    reader.join()
    wait_for(lambda: sse.OPEN_STREAMS.count == 0, what="the stream to close")
    wait_for(lambda: _state(alice, sid) == "idle", what="idle")


def test_open_streams_are_bounded(world, served, monkeypatch):
    monkeypatch.setattr(sse, "MAX_OPEN_STREAMS", 1)
    alice = served.client("alice")
    sid = alice.post(PREFIX, json={"workspace_id": "ws-1", "profile_id": "fake"}).json()["id"]
    one = SseReader(f"{served.url}{PREFIX}/{sid}/stream").start()
    wait_for(lambda: sse.OPEN_STREAMS.count == 1, what="one stream")
    refused = alice.get(f"{PREFIX}/{sid}/stream")
    assert refused.status_code == 503 and refused.json()["detail"]["code"] == "CAPACITY"
    alice.post(f"{PREFIX}/{sid}/close")
    one.join()
    wait_for(lambda: sse.OPEN_STREAMS.count == 0, what="the stream to close")


# -- refusals (the test client: no stream is read) --------------------------------------

# A route's body that is one uploaded file (multipart), not JSON.
FILE = ("a.txt", b"a", "text/plain")


def _routes(sid: str, request_id: str = "r-1") -> list[tuple[str, str, dict | None]]:
    return [
        ("POST", PREFIX, {"workspace_id": "ws-1", "profile_id": "fake"}),
        ("GET", f"{PREFIX}?workspace_id=ws-1", None),
        ("GET", f"{PREFIX}/{sid}", None),
        ("POST", f"{PREFIX}/{sid}/prompt", {"content": "text"}),
        ("POST", f"{PREFIX}/{sid}/answers/{request_id}", {"option_id": "allow"}),
        ("POST", f"{PREFIX}/{sid}/cancel", None),
        ("POST", f"{PREFIX}/{sid}/resume", None),
        ("POST", f"{PREFIX}/{sid}/files", FILE),
        ("POST", f"{PREFIX}/{sid}/close", None),
        ("POST", f"{PREFIX}/{sid}/takeover", {"cancel_turn": False}),
        ("POST", f"{PREFIX}/{sid}/give-back", None),
        ("GET", f"{PREFIX}/{sid}/events", None),
        ("GET", f"{PREFIX}/{sid}/stream", None),
    ]


def _bodies_checked_later(sid: str) -> list[tuple[str, str, dict | None]]:
    """Bodies of the right shape that a route refuses (422) once the feature is
    known: with the feature off, a 404 comes first."""
    return [
        ("POST", f"{PREFIX}/{sid}/answers/r-1", {}),
        ("POST", f"{PREFIX}/{sid}/answers/r-1", {"option_id": "allow", "action": "accept"}),
        ("POST", f"{PREFIX}/{sid}/answers/r-1", {"action": "decline", "content": {"a": 1}}),
    ]


def _send(client: TestClient, user: str, method: str, url: str, body: Any):
    headers = {"X-Test-User": user}
    if isinstance(body, tuple):
        return client.request(method, url, files={"file": body}, headers=headers)
    return client.request(method, url, json=body, headers=headers)


def _started(client: TestClient, user: str = "alice") -> str:
    started = _send(client, user, "POST", PREFIX, {"workspace_id": "ws-1", "profile_id": "fake"})
    assert started.status_code == 201, started.text
    return started.json()["id"]


def test_every_route_is_a_404_when_the_feature_is_not_offered(world, monkeypatch):
    nexus, service, _ = world
    client = TestClient(build_app(nexus, service))
    sid = _started(client)  # a session of the time the feature was offered
    monkeypatch.setattr(live_settings(), "feature_flags", flags(offered=False))
    for method, url, body in _routes(sid) + _bodies_checked_later(sid):
        answer = _send(client, "alice", method, url, body)
        assert answer.status_code == 404, (method, url, answer.text)
        assert answer.json() == {"detail": "Not found"}


def test_every_route_is_a_404_for_a_level_that_does_not_use_the_feature(world):
    nexus, service, _ = world
    client = TestClient(build_app(nexus, service))
    sid = _started(client, "alice")
    for method, url, body in _routes(sid) + _bodies_checked_later(sid):
        answer = _send(client, WITHOUT_FEATURE, method, url, body)
        assert answer.status_code == 404, (method, url, answer.text)


def test_a_session_the_caller_may_not_read_is_a_404(world, monkeypatch):
    # The caller sees the session (it may do other things on it), but may not read
    # it: a 404, as with the feature off, not a 403 that comes before the feature.
    nexus, service, _ = world
    client = TestClient(build_app(nexus, service))
    sid = _started(client, "alice")
    nexus.deny(
        "alice",
        ["agent_session:GetSession"],
        ["${scope}/agent_session:session/*"],
        nexus.workspace("org-1", "ws-1"),
    )
    for offered in (True, False):
        monkeypatch.setattr(live_settings(), "feature_flags", flags(offered=offered))
        for method, url, body in _routes(sid)[2:]:
            answer = _send(client, "alice", method, url, body)
            assert answer.status_code == 404, (offered, method, url, answer.text)
            assert answer.json() == {"detail": "Not found"}


def test_every_route_is_a_404_when_the_service_is_not_configured(world):
    nexus, service, _ = world
    sid = _started(TestClient(build_app(nexus, service)))
    client = TestClient(build_app(nexus, None))
    for method, url, body in _routes(sid):
        answer = _send(client, "alice", method, url, body)
        assert answer.status_code == 404, (method, url, answer.text)
        assert answer.json() == {"detail": "Not found"}


def test_another_user_gets_a_404_for_a_session(world):
    nexus, service, _ = world
    client = TestClient(build_app(nexus, service))
    sid = _started(client, "alice")
    for user in ("bob", "carol"):
        for method, url, body in _routes(sid)[2:]:
            answer = _send(client, user, method, url, body)
            assert answer.status_code == 404, (user, method, url, answer.text)
            assert answer.json() == {"detail": "Not found"}
    # Bob lists his own sessions only.
    listed = _send(client, "bob", "GET", f"{PREFIX}?workspace_id=ws-1", None)
    assert listed.status_code == 200 and listed.json()["items"] == []
    mine = _send(client, "alice", "GET", f"{PREFIX}?workspace_id=ws-1", None).json()
    assert [s["id"] for s in mine["items"]] == [sid]


def test_a_platform_admin_reads_a_session_and_may_not_act_on_it(world):
    nexus, service, _ = world
    client = TestClient(build_app(nexus, service))
    sid = _started(client, "alice")
    nexus.give_features(
        nexus.principal("root"), ["agent_session"], nexus.workspace("org-1", "ws-1")
    )
    assert _send(client, "root", "GET", f"{PREFIX}/{sid}", None).status_code == 200
    assert _send(client, "root", "GET", f"{PREFIX}/{sid}/events", None).status_code == 200
    refused = _send(client, "root", "POST", f"{PREFIX}/{sid}/prompt", {"content": "text"})
    assert refused.status_code == 403
    refused = _send(client, "root", "POST", f"{PREFIX}/{sid}/files", FILE)
    assert refused.status_code == 403


def test_a_start_is_placed_in_the_workspace_it_names(world):
    nexus, service, _ = world
    client = TestClient(build_app(nexus, service))
    # The query names another workspace: the body's decides, for the feature and the place.
    started = client.post(
        f"{PREFIX}?workspace_id=ws-2",
        json={"workspace_id": "ws-1", "profile_id": "fake"},
        headers={"X-Test-User": "alice"},
    )
    assert started.status_code == 201, started.text
    stored = service.store.get_session(started.json()["id"])
    assert stored.workspace_id == "ws-1"
    assert stored.container == nexus.workspace("org-1", "ws-1")
    # A workspace the caller is not in, and one that does not exist.
    for workspace in ("ws-2", "ws-unknown"):
        refused = _send(
            client, "alice", "POST", PREFIX, {"workspace_id": workspace, "profile_id": "fake"}
        )
        assert refused.status_code == 404, (workspace, refused.text)


def test_invalid_input_is_a_422(world):
    nexus, service, _ = world
    client = TestClient(build_app(nexus, service))
    sid = _started(client)
    cases = [
        ("POST", PREFIX, {"workspace_id": "ws-1"}),
        ("POST", PREFIX, {"workspace_id": "ws-1", "profile_id": "fake", "owner": "bob"}),
        ("GET", PREFIX, None),  # no workspace
        ("GET", f"{PREFIX}?workspace_id=ws-1&state=sleeping", None),
        ("GET", f"{PREFIX}?workspace_id=ws-1&cursor=not-a-cursor", None),
        ("POST", f"{PREFIX}/{sid}/prompt", {"content": [{"type": "image", "data": "x"}]}),
        ("POST", f"{PREFIX}/{sid}/prompt", {}),
        ("POST", f"{PREFIX}/{sid}/prompt", {"content": ""}),
        ("POST", f"{PREFIX}/{sid}/prompt", {"content": []}),
        ("POST", f"{PREFIX}/{sid}/prompt", {"content": [{"type": "text", "text": ""}]}),
        ("POST", PREFIX, {"workspace_id": "ws-1", "profile_id": "fake", "prompt": ""}),
        ("POST", PREFIX, {"workspace_id": "ws-1", "profile_id": "fake", "prompt": []}),
        ("POST", f"{PREFIX}/{sid}/answers/r-1", {}),
        ("POST", f"{PREFIX}/{sid}/answers/r-1", {"option_id": "allow", "action": "accept"}),
        ("POST", f"{PREFIX}/{sid}/answers/r-1", {"action": "decline", "content": {"a": 1}}),
        ("GET", f"{PREFIX}/{sid}/events?after_seq=-1", None),
        ("GET", f"{PREFIX}/{sid}/stream?after_seq=-1", None),
    ]
    for method, url, body in cases:
        answer = _send(client, "alice", method, url, body)
        assert answer.status_code == 422, (method, url, body, answer.text)
    unknown = _send(client, "alice", "POST", PREFIX, {"workspace_id": "ws-1", "profile_id": "x"})
    assert unknown.status_code == 404
    assert unknown.json()["detail"]["code"] == "PROFILE_NOT_FOUND"
    closed_request = _send(
        client, "alice", "POST", f"{PREFIX}/{sid}/answers/r-1", {"option_id": "a"}
    )
    assert closed_request.status_code == 409
    assert closed_request.json()["detail"]["code"] == "REQUEST_NOT_OPEN"


def test_in_a_view_the_sessions_are_private(world, monkeypatch):
    nexus, service, _ = world
    client = TestClient(build_app(nexus, service))
    sid = _started(client)
    monkeypatch.setattr(routes, "viewing", lambda: True)
    listed = _send(client, "alice", "GET", f"{PREFIX}?workspace_id=ws-1", None)
    assert listed.status_code == 200 and listed.json() == {"items": [], "cursor": None}
    assert _send(client, "alice", "GET", f"{PREFIX}/{sid}", None).status_code == 404
    assert _send(client, "alice", "GET", f"{PREFIX}/{sid}/events", None).status_code == 404


# -- a start on an enrolled machine ---------------------------------------------------------


def _alices_machine(nexus, service) -> Machine:
    return service.machines.store.create_machine(
        Machine(
            id="m-1",
            owner=principal_of(nexus, "alice"),
            name="Laptop",
            account_id="sa_m1",
            account_name="machine/laptop-abc123",
            subject_token="NODE1",
            os="linux",
            arch="x86_64",
            node_version="test",
            created_at=datetime(2026, 12, 3, tzinfo=UTC),
        )
    )


def test_a_start_on_a_machine_is_for_its_owner_and_needs_it_online(tmp_path):
    with sessions_iam() as nexus, document_root(tmp_path) as documents:
        service = build_service(tmp_path, nexus, documents, machines=True)
        service.start_runner("engine-1")
        try:
            machine = _alices_machine(nexus, service)
            client = TestClient(build_app(nexus, service))
            body = {"workspace_id": "ws-1", "profile_id": "fake", "machine_id": machine.id}
            offline = _send(client, "alice", "POST", PREFIX, body)
            assert offline.status_code == 409, offline.text
            assert offline.json()["detail"]["code"] == "MACHINE_OFFLINE"
            service.machines.heartbeat(machine.subject_token, NodeFacts(os="linux"))
            # Another user, and the platform admin: as a machine that does not exist.
            for user in ("bob", "root"):
                refused = _send(client, user, "POST", PREFIX, body)
                assert refused.status_code == 404, (user, refused.text)
                assert refused.json() == {"detail": "Not found"}
            unknown = _send(client, "alice", "POST", PREFIX, {**body, "machine_id": "m-2"})
            assert unknown.status_code == 404
            # The organisation does not allow direct mode (by default): jailed.
            started = _send(client, "alice", "POST", PREFIX, {**body, "direct": True})
            assert started.status_code == 201, started.text
            session = started.json()
            assert (session["machine_id"], session["direct"]) == (machine.id, False)
            got = _send(client, "alice", "GET", f"{PREFIX}/{session['id']}", None).json()
            assert (got["machine_id"], got["direct"]) == (machine.id, False)
            hosted = _send(client, "alice", "GET", f"{PREFIX}/{_started(client)}", None).json()
            assert (hosted["machine_id"], hosted["direct"]) == (None, False)
        finally:
            service.stop_runner()


def test_a_start_on_a_machine_where_machines_are_off_is_a_422(world):
    nexus, service, _ = world
    client = TestClient(build_app(nexus, service))
    body = {"workspace_id": "ws-1", "profile_id": "fake"}
    refused = _send(client, "alice", "POST", PREFIX, {**body, "machine_id": "m-1"})
    assert refused.status_code == 422, refused.text
    for bad in ({"machine_id": ""}, {"machine_id": "m" * 257}, {"direct": "maybe"}):
        assert _send(client, "alice", "POST", PREFIX, {**body, **bad}).status_code == 422


class _Forge:
    """A forge: ``ensure_user`` makes the forge user of the call's subject (as
    ``source_control`` does)."""

    def __init__(self) -> None:
        self.users: set[str] = set()
        self.calls: list[dict[str, str | None]] = []
        self.granted: list[tuple[str, str, str, str | None]] = []

    def add_collaborator(self, *, repo_id: str, username: str, permission: str = "write") -> None:
        # Who grants: an admin action, as ``api``.
        self.granted.append((repo_id, username, permission, current_call_context().principal.name))

    def ensure_user(self, *, email: str, username: str, external_id: str | None = None) -> str:
        self.calls.append({"email": email, "username": username, "external_id": external_id})
        subject = call_subject()
        assert subject is not None
        self.users.add(subject)
        return subject


class _CloningSandboxes(SessionSandboxes):
    """A sandbox that clones the session's repository with its owner's git token,
    which needs the owner's forge user (as ``coding_environment`` does)."""

    def __init__(self, forge: _Forge, workdir: str) -> None:
        self.forge, self.workdir = forge, workdir
        self.cloned: list[tuple[str, str | None]] = []

    def ensure(self, session) -> SessionSandbox:
        if session.repository is not None:
            if session.owner not in self.forge.users:
                raise RuntimeError("Cloning a repository needs the caller's forge user")
            self.cloned.append((session.repository, session.branch))
        return SessionSandbox(environment_id=f"env-{session.id}", workdir=self.workdir)

    def delete(self, session) -> None:
        return None

    def sweep(self, keep) -> list[str]:
        return []


def _place_repository(nexus: Any, repo_id: str, workspace: str) -> None:
    """``repo_id`` placed in ``workspace``: its members' roles reach it."""
    with as_service_account("engine"):
        container = nexus.iam.container("nexus", "workspace", workspace)
        key = canonical_repo_id(repo_id)
        nexus.iam.put_placement("source_control", key, container)
        nexus.iam.put_placement("source_control", f"{key}/*", container)


def test_a_start_with_a_repository_ensures_the_forge_user_of_a_user_who_has_none(tmp_path):
    forge = _Forge()
    sandboxes = _CloningSandboxes(forge, str(tmp_path))
    with sessions_iam() as nexus, document_root(tmp_path) as documents:
        _place_repository(nexus, "acme/app", "ws-1")
        service = build_service(tmp_path, nexus, documents, sandboxes=sandboxes)
        service.start_runner("engine-1")
        try:
            client = TestClient(build_app(nexus, service, source_control=forge))
            body = {"workspace_id": "ws-1", "profile_id": "fake", "repository": "acme/app"}
            assert forge.users == set()  # alice has no forge user yet
            started = _send(client, "alice", "POST", PREFIX, {**body, "branch": "feat/x"})
            assert started.status_code == 201, started.text
            sid = started.json()["id"]
            wait_for(lambda: _state(client, sid) == "idle", what="idle")
            assert sandboxes.cloned == [("acme/app", "feat/x")]
            # With the user's email and a forge name made from the user's name.
            assert forge.calls == [
                {"email": "alice@example.com", "username": "alice", "external_id": "alice"}
            ]
            # Its access to the repository, as IAM lets her (a member writes), granted as api.
            assert forge.granted == [("acme/app", "alice", "write", "api")]
            # A start with no repository makes no forge user.
            plain = _send(
                client, "bob", "POST", PREFIX, {"workspace_id": "ws-1", "profile_id": "fake"}
            )
            assert plain.status_code == 201, plain.text
            assert len(forge.calls) == 1
            # No source control: a repository is refused at once, with no session.
            before = len(service.store.list_sessions(workspace_id="ws-1").items)
            bare = TestClient(build_app(nexus, service))
            refused = _send(bare, "alice", "POST", PREFIX, body)
            assert refused.status_code == 422, refused.text
            assert refused.json()["detail"]["code"] == "SOURCE_CONTROL_UNAVAILABLE"
            assert len(service.store.list_sessions(workspace_id="ws-1").items) == before
        finally:
            service.stop_runner()


# -- files ------------------------------------------------------------------------------


def _path(link: dict) -> Path:
    return Path(unquote(urlparse(link["uri"]).path))


def test_a_file_is_added_and_a_prompt_links_to_it(world):
    nexus, service, _ = world
    client = TestClient(build_app(nexus, service))
    sid = _started(client)
    wait_for(lambda: service.get(sid).state.value == "idle", what="idle")
    data = bytes(range(256)) * 1000
    added = _send(
        client, "alice", "POST", f"{PREFIX}/{sid}/files", ("My notes.pdf", data, "application/pdf")
    )
    assert added.status_code == 201, added.text
    link = added.json()
    assert link["type"] == "resource_link" and link["name"] == "My-notes.pdf"
    assert link["mimeType"] == "application/pdf" and link["size"] == len(data)
    assert _path(link).read_bytes() == data
    # Links only are a prompt; with text, the fake agent reads each file.
    prompted = _send(
        client,
        "alice",
        "POST",
        f"{PREFIX}/{sid}/prompt",
        {"content": [{"type": "text", "text": "files"}, link]},
    )
    assert prompted.status_code == 202, prompted.text
    turn = prompted.json()["turn_id"]
    wait_for(
        lambda: any(
            e.kind.value == "turn_end" and e.data["turn_id"] == turn
            for e in service.events(sid, limit=1000)
        ),
        what="the turn's end",
    )
    said = [e.data["text"] for e in service.events(sid, limit=1000) if e.kind.value == "text"]
    assert said[-1] == f"My-notes.pdf {len(data)} {hashlib.sha256(data).hexdigest()}"
    events = _send(client, "alice", "GET", f"{PREFIX}/{sid}/events?limit=500", None).json()
    message = [e for e in events["items"] if e["kind"] == "user_message"][-1]
    assert message["data"]["content"][1] == link
    only_links = _send(client, "alice", "POST", f"{PREFIX}/{sid}/prompt", {"content": [link]})
    assert only_links.status_code == 202, only_links.text
    # A link outside the session's files is the service's INVALID_REQUEST.
    wait_for(lambda: service.get(sid).state.value == "idle", what="idle")
    elsewhere = {**link, "uri": "file:///etc/passwd", "name": "passwd"}
    refused = _send(client, "alice", "POST", f"{PREFIX}/{sid}/prompt", {"content": [elsewhere]})
    assert refused.status_code == 422 and refused.json()["detail"]["code"] == "INVALID_REQUEST"
    # Another block shape is FastAPI's 422.
    image = {"type": "image", "data": "", "mimeType": "image/png"}
    assert (
        _send(client, "alice", "POST", f"{PREFIX}/{sid}/prompt", {"content": [image]}).status_code
        == 422
    )


def test_a_file_over_the_limit_is_a_413_and_a_closed_session_a_409(tmp_path):
    with sessions_iam() as nexus, document_root(tmp_path, "sqlite") as documents:
        settings = RunnerSettings(idle_check_seconds=0, max_file_bytes=1024)
        service = build_service(tmp_path, nexus, documents, settings=settings)
        service.start_runner("engine-1")
        try:
            client = TestClient(build_app(nexus, service))
            sid = _started(client)
            url = f"{PREFIX}/{sid}/files"
            big = _send(client, "alice", "POST", url, ("big.bin", b"x" * 1025, None))
            assert big.status_code == 413, big.text
            assert big.json()["detail"]["code"] == "FILE_TOO_BIG"
            assert (
                _send(client, "alice", "POST", url, ("ok.bin", b"x" * 1024, None)).status_code
                == 201
            )
            assert _send(client, "alice", "POST", f"{PREFIX}/{sid}/close", None).status_code == 200
            closed = _send(client, "alice", "POST", url, FILE)
            assert closed.status_code == 409 and closed.json()["detail"]["code"] == "SESSION_CLOSED"
        finally:
            service.stop_runner()


def test_a_body_over_the_limit_is_a_413_before_it_is_read(tmp_path, monkeypatch):
    from starlette.requests import Request

    with sessions_iam() as nexus, document_root(tmp_path, "sqlite") as documents:
        settings = RunnerSettings(idle_check_seconds=0, max_file_bytes=1024)
        service = build_service(tmp_path, nexus, documents, settings=settings)
        service.start_runner("engine-1")
        try:
            client = TestClient(build_app(nexus, service))
            sid = _started(client)
            url = f"{PREFIX}/{sid}/files"

            async def never_read(self, **kwargs):
                raise AssertionError("the body was read")

            with monkeypatch.context() as patched:
                patched.setattr(Request, "form", never_read)
                big = _send(client, "alice", "POST", url, ("big.bin", b"x" * 70_000, None))
            assert big.status_code == 413, big.text
            assert big.json()["detail"]["code"] == "FILE_TOO_BIG"
            # Not one file part: refused, and nothing written.
            for body in ({"file": "a"}, None):
                bad = _send(client, "alice", "POST", url, body)
                assert bad.status_code == 422, bad.text
            assert _send(client, "alice", "POST", url, FILE).status_code == 201
        finally:
            service.stop_runner()


def test_the_sessions_of_a_repository_are_the_caller_s_own_in_that_workspace(tmp_path):
    """The tab of a repository: ``repository`` (and ``branch``) narrow the caller's
    own list. A colleague of the workspace, and a person of another one, get none of
    the caller's sessions."""
    forge = _Forge()
    sandboxes = _CloningSandboxes(forge, str(tmp_path))
    with sessions_iam() as nexus, document_root(tmp_path) as documents:
        _place_repository(nexus, "acme/app", "ws-1")
        _place_repository(nexus, "acme/api", "ws-1")
        service = build_service(tmp_path, nexus, documents, sandboxes=sandboxes)
        service.start_runner("engine-1")
        try:
            client = TestClient(build_app(nexus, service, source_control=forge))

            def start(user: str, **clone: Any) -> dict:
                body = {"workspace_id": "ws-1", "profile_id": "fake", **clone}
                started = _send(client, user, "POST", PREFIX, body)
                assert started.status_code == 201, started.text
                return started.json()

            def listed(user: str, query: str) -> list[str]:
                answer = _send(client, user, "GET", f"{PREFIX}?workspace_id=ws-1{query}", None)
                assert answer.status_code == 200, answer.text
                return [s["id"] for s in answer.json()["items"]]

            on_main = start("alice", repository="acme/app", branch="main")
            assert (on_main["repository"], on_main["branch"]) == ("acme/app", "main")
            assert on_main["cut_from"] == []
            cut = start("alice", repository="acme/app", branch="agent/x", cut_from=["main"])
            assert (cut["branch"], cut["cut_from"]) == ("agent/x", ["main"])
            assert service.store.get_session(cut["id"]).cut_from == ("main",)
            other = start("alice", repository="acme/api")
            plain = start("alice")
            bobs = start("bob", repository="acme/app", branch="main")

            app = "&repository=acme/app"
            assert listed("alice", app) == [cut["id"], on_main["id"]]
            assert listed("alice", f"{app}&branch=main") == [on_main["id"]]
            assert listed("alice", "&repository=acme/api") == [other["id"]]
            assert listed("alice", "&repository=acme/none") == []
            assert len(listed("alice", "")) == 4 and plain["id"] in listed("alice", "")
            assert listed("bob", app) == [bobs["id"]]
            # Carol is in the other workspace: not this list, and none in her own.
            theirs = _send(client, "carol", "GET", f"{PREFIX}?workspace_id=ws-1{app}", None)
            assert theirs.status_code == 404, theirs.text
            own = _send(client, "carol", "GET", f"{PREFIX}?workspace_id=ws-2{app}", None)
            assert own.status_code == 200 and own.json()["items"] == []
            for bad in ("&repository=", f"&repository={'a' * 202}", f"{app}&branch="):
                answer = _send(client, "alice", "GET", f"{PREFIX}?workspace_id=ws-1{bad}", None)
                assert answer.status_code == 422, (bad, answer.text)
            # Where a branch is cut from needs the branch, and a branch's name.
            for wrong in ({"cut_from": ["main"]}, {"branch": "b", "cut_from": ["-x"]}):
                body = {
                    "workspace_id": "ws-1",
                    "profile_id": "fake",
                    "repository": "acme/app",
                    **wrong,
                }
                refused = _send(client, "alice", "POST", PREFIX, body)
                assert refused.status_code == 422, refused.text
                assert refused.json()["detail"]["code"] == "INVALID_REQUEST"
        finally:
            service.stop_runner()


def test_a_start_with_a_repository_the_caller_may_not_read_is_refused_with_no_access(tmp_path):
    """The forge user gets no access to a repository IAM lets the caller not even
    read: 404, as for one that does not exist, and no session."""
    forge = _Forge()
    sandboxes = _CloningSandboxes(forge, str(tmp_path))
    with sessions_iam() as nexus, document_root(tmp_path) as documents:
        service = build_service(tmp_path, nexus, documents, sandboxes=sandboxes)
        service.start_runner("engine-1")
        try:
            client = TestClient(build_app(nexus, service, source_control=forge))
            body = {"workspace_id": "ws-1", "profile_id": "fake", "repository": "other/private"}
            refused = _send(client, "alice", "POST", PREFIX, body)
            assert refused.status_code == 404, refused.text
            assert refused.json()["detail"]["code"] == "REPOSITORY_NOT_FOUND"
            assert forge.granted == []
            assert service.store.list_sessions(workspace_id="ws-1").items == []
        finally:
            service.stop_runner()


def test_a_coordinator_s_session_title_names_its_workspace_by_its_name(tmp_path):
    """The work service titles a coordinator's session with its workspace's id
    ("Coordinator · ws-1/web"): the Agents page shows the workspace's name, as
    the coordinators panel does. Other titles stay as they are, and a title names
    no workspace but the session's own: its owner chooses it."""
    with sessions_iam() as nexus, document_root(tmp_path) as documents:
        service = build_service(tmp_path, nexus, documents)
        service.start_runner("engine-1")
        try:
            app = build_app(
                nexus,
                service,
                workspace_names={"ws-1": "Design Team", "ws-2": "Secret Team"},
            )
            client = TestClient(app)
            body = {"workspace_id": "ws-1", "profile_id": "fake"}
            coordinator = _send(
                client, "alice", "POST", PREFIX, {**body, "title": "Coordinator · ws-1/web"}
            )
            assert coordinator.status_code == 201, coordinator.text
            plain = _send(client, "alice", "POST", PREFIX, {**body, "title": "ws-1 notes"})
            assert plain.status_code == 201, plain.text
            other = _send(
                client, "alice", "POST", PREFIX, {**body, "title": "Coordinator · ws-2/web"}
            )
            assert other.status_code == 201, other.text

            listed = _send(client, "alice", "GET", f"{PREFIX}?workspace_id=ws-1", None)
            titles = {item["id"]: item["title"] for item in listed.json()["items"]}
            assert titles[coordinator.json()["id"]] == "Coordinator · Design Team/web"
            assert titles[plain.json()["id"]] == "ws-1 notes"
            assert titles[other.json()["id"]] == "Coordinator · ws-2/web"
            one_other = _send(client, "alice", "GET", f"{PREFIX}/{other.json()['id']}", None)
            assert one_other.json()["title"] == "Coordinator · ws-2/web"
            one = _send(client, "alice", "GET", f"{PREFIX}/{coordinator.json()['id']}", None)
            assert one.json()["title"] == "Coordinator · Design Team/web"
        finally:
            service.stop_runner()


def test_a_start_takes_an_effort_and_a_session_says_what_its_agent_works_with(world, served):
    alice = served.client("alice")
    body = {"workspace_id": "ws-1", "profile_id": "fake"}
    started = alice.post(PREFIX, json={**body, "effort": "high"})
    assert started.status_code == 201, started.text
    # At once: what was asked for.
    asked = started.json()["settings"]
    assert asked["effort"] == {
        "asked": "high",
        "value": None,
        "source": "asked",
        "refused": False,
    }
    assert asked["program"] and asked["model"]["source"] == "asked"
    sid = started.json()["id"]
    wait_for(lambda: _state(alice, sid) == "idle", what="idle")
    # The fake agent has no effort to set: it refused, and the session works.
    session = alice.get(f"{PREFIX}/{sid}").json()
    assert session["settings"]["effort"]["refused"] is True
    events = alice.get(f"{PREFIX}/{sid}/events").json()
    items = events["items"] if isinstance(events, dict) else events
    told = [e["data"] for e in items if e["kind"] == "agent_settings"]
    assert told == [session["settings"]]
    for effort in ("default", "Very High"):
        refused = alice.post(PREFIX, json={**body, "effort": effort})
        assert refused.status_code == 422, refused.text


def test_a_session_and_the_list_say_how_the_last_turn_ended_and_what_it_cost(world, served):
    nexus, service, _ = world
    alice = served.client("alice")
    sid = alice.post(PREFIX, json={"workspace_id": "ws-1", "profile_id": "fake"}).json()["id"]
    wait_for(lambda: _state(alice, sid) == "idle", what="idle")
    new = alice.get(f"{PREFIX}/{sid}").json()
    assert (new["usage"], new["last_stop_reason"], new["started_for"]) == (None, None, None)

    def ended(text: str, reason: str) -> dict:
        assert alice.post(f"{PREFIX}/{sid}/prompt", json={"content": text}).status_code == 202
        wait_for(
            lambda: (
                _state(alice, sid) == "idle"
                and alice.get(f"{PREFIX}/{sid}").json()["last_stop_reason"] == reason
            ),
            what=f"a turn that ends with {reason}",
        )
        session = alice.get(f"{PREFIX}/{sid}").json()
        (listed,) = alice.get(PREFIX, params={"workspace_id": "ws-1"}).json()["items"]
        assert listed == session
        return session

    used = {"context_used": 1200, "context_size": 200000, "cost": 0.01, "currency": "USD"}
    assert ended("usage", "end_turn")["usage"] == used
    # A turn that failed leaves the session idle: only this says that it failed.
    assert ended("error", "error")["usage"] == used
    # Another person reads neither the session nor its cost.
    assert served.client("bob").get(f"{PREFIX}/{sid}").status_code == 404

    stored = service.store.get_session(sid)
    service.store.put_session(
        stored.but(started_for=StartedFor(7, stage="In progress", agent="Build"))
    )
    assert alice.get(f"{PREFIX}/{sid}").json()["started_for"] == {
        "task_id": 7,
        "stage": "In progress",
        "agent": "Build",
    }


def test_a_start_from_the_browser_names_no_task(world):
    nexus, service, _ = world
    client = TestClient(build_app(nexus, service))
    body = {"workspace_id": "ws-1", "profile_id": "fake", "started_for": {"task_id": 7}}
    assert _send(client, "alice", "POST", PREFIX, body).status_code == 422
