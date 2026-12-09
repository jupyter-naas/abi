"""The agent session routes in NATS mode: the routes of a client engine reach the
serving engine's sessions over a local ``nats-server``.

The serving engine runs the core service (its runner, the fake ACP agent, the events
in the SQLite document store) behind its NATS primary. The client engine gets the
service as ``EngineNATSDependencies.build_clients`` gives it, a
``AgentSessionSecondaryAdapterNATSClient``, and the routes use it: each call goes
over NATS, and the SSE stream reads the client's ``FollowStream``.
"""

from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.testing import (
    Served,
    SseReader,
    ask_access,
    build_app,
    build_service,
    document_root,
    place_session,
    sessions_iam,
    wait_for,
)
from naas_abi_core.engine.engine_configuration.EngineConfiguration import NATSConfiguration
from naas_abi_core.engine.engine_loaders.EngineNATSDependencies import EngineNATSDependencies
from naas_abi_core.engine.nats_test_tokens import TEST_TOKENS
from naas_abi_core.services.agent_session.adapters.secondary.AgentSessionSecondaryAdapterNATSClient import (  # noqa: E501
    AgentSessionSecondaryAdapterNATSClient,
)
from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import (
    SandboxPolicyDocument,
)
from naas_abi_core.services.agent_session.tests.nats_support import Served as ServedOverNats
from naas_abi_core.services.iam.names import container_name
from naas_abi_core.services.iam.tests.authorization_contract import nats_server

pytestmark = pytest.mark.usefixtures("engine_iam")

PREFIX = "/api/agent-sessions"


@pytest.fixture
def over_nats(tmp_path) -> Iterator[tuple]:
    """(nexus, the serving engine's service, the routes served by a client engine)."""
    with (
        nats_server() as url,
        sessions_iam() as nexus,
        document_root(tmp_path) as documents,
    ):
        service = build_service(tmp_path, nexus, documents)
        service.start_runner("engine-1")
        primary = ServedOverNats(service, url)
        client_engine = EngineNATSDependencies(
            NATSConfiguration(nats_url=url), TEST_TOKENS.source("engine")
        )
        try:
            facades = client_engine.build_clients(
                MagicMock(), cache_tiers=[], emit_message_events=False, agent_session=True
            )
            sessions = facades.agent_session
            assert isinstance(sessions, AgentSessionSecondaryAdapterNATSClient)
            # A short reconnect: the stream comes back quickly after a lost message.
            sessions.reconnect_seconds = 5.0
            with Served(build_app(nexus, sessions)) as server:
                yield nexus, service, server
        finally:
            client_engine.close()
            primary.stop()
            service.stop_runner()


def _state(client, session_id: str) -> str:
    return client.get(f"{PREFIX}/{session_id}").json()["state"]


def _turn_end(reader: SseReader, turn_id: str):
    return reader.wait(
        lambda e: e.event == "turn_end" and e.data["data"]["turn_id"] == turn_id,
        f"the end of turn {turn_id}",
    )


def test_the_routes_of_a_client_engine_run_a_session_over_nats(over_nats):
    nexus, service, served = over_nats
    alice, bob = served.client("alice"), served.client("bob")

    # Start: the session is placed in the workspace that the body names, over NATS.
    started = alice.post(
        f"{PREFIX}?workspace_id=ws-2", json={"workspace_id": "ws-1", "profile_id": "fake"}
    )
    assert started.status_code == 201, started.text
    sid = started.json()["id"]
    stored = service.store.get_session(sid)
    assert stored.owner == nexus.principal("alice")
    assert stored.workspace_id == "ws-1"
    assert stored.container == nexus.workspace("org-1", "ws-1")
    wait_for(lambda: _state(alice, sid) == "idle", what="idle")

    # A prompt with a permission request; the SSE client goes away when it sees it.
    stream_url = f"{served.url}{PREFIX}/{sid}/stream"
    first = SseReader(stream_url, stop_when=lambda e: e.event == "permission").start()
    prompted = alice.post(f"{PREFIX}/{sid}/prompt", json={"content": "text permission"})
    assert prompted.status_code == 202, prompted.text
    turn = prompted.json()["turn_id"]
    first.join()
    assert first.stopped and first.status == 200
    assert [e.id for e in first.events] == list(range(1, len(first.events) + 1))
    request = first.events[-1].data["data"]

    # Another user: a 404 for each route of the session, and an empty list.
    for method, url, body in (
        ("GET", f"{PREFIX}/{sid}", None),
        ("POST", f"{PREFIX}/{sid}/prompt", {"content": "text"}),
        ("POST", f"{PREFIX}/{sid}/answers/{request['request_id']}", {"option_id": "allow"}),
        ("POST", f"{PREFIX}/{sid}/cancel", None),
        ("POST", f"{PREFIX}/{sid}/resume", None),
        ("POST", f"{PREFIX}/{sid}/close", None),
        ("GET", f"{PREFIX}/{sid}/events", None),
        ("GET", f"{PREFIX}/{sid}/stream", None),
    ):
        answer = bob.request(method, url, json=body)
        assert answer.status_code == 404, (method, url, answer.text)
        assert answer.json() == {"detail": "Not found"}
    assert bob.get(f"{PREFIX}?workspace_id=ws-1").json()["items"] == []

    # The answer through the route, while no client reads: the turn ends.
    answered = alice.post(
        f"{PREFIX}/{sid}/answers/{request['request_id']}", json={"option_id": "allow"}
    )
    assert answered.status_code == 204, answered.text
    again = alice.post(
        f"{PREFIX}/{sid}/answers/{request['request_id']}", json={"option_id": "allow"}
    )
    assert again.status_code == 409 and again.json()["detail"]["code"] == "REQUEST_NOT_OPEN"

    # The client comes back with Last-Event-ID: every later event, once, in order.
    last_seen = first.events[-1].id
    second = SseReader(stream_url, headers={"Last-Event-ID": str(last_seen)}).start()
    assert _turn_end(second, turn).data["data"]["stop_reason"] == "end_turn"
    ids = [e.id for e in second.events]
    assert ids == list(range(last_seen + 1, last_seen + 1 + len(ids)))
    assert "permission_answer" in {e.event for e in second.events}

    # Live events reach the open stream too; then the close ends it.
    turn = alice.post(f"{PREFIX}/{sid}/prompt", json={"content": "text"}).json()["turn_id"]
    assert _turn_end(second, turn).data["data"]["stop_reason"] == "end_turn"
    wait_for(lambda: _state(alice, sid) == "idle", what="idle")
    assert alice.post(f"{PREFIX}/{sid}/close").json()["state"] == "closed"
    second.join()
    assert second.ended
    total = alice.get(f"{PREFIX}/{sid}").json()["last_seq"]
    assert [e.id for e in second.events] == list(range(last_seen + 1, total + 1))
    page = alice.get(f"{PREFIX}/{sid}/events?limit=500").json()["items"]
    assert [e["seq"] for e in page] == list(range(1, total + 1))
    assert [s["id"] for s in alice.get(f"{PREFIX}?workspace_id=ws-1").json()["items"]] == [sid]


def test_a_workspace_profile_is_made_and_patched_over_nats(over_nats):
    """The PATCH reads the stored profile (``get_profile`` with ``stored``) over
    NATS, and changes only the fields given."""
    _nexus, _service, served = over_nats
    ada = served.client("ada")  # a Workspace Admin of ws-1
    url = f"{PREFIX}/profiles/mine?workspace_id=ws-1"
    created = ada.post(
        url, json={"name": "Mine", "program": "fake", "model": "fake-model", "tools": ["ask"]}
    )
    assert created.status_code == 201, created.text
    patched = ada.patch(url, json={"prompt": "Be brief."})
    assert patched.status_code == 200, patched.text
    body = patched.json()
    assert (body["version"], body["tools"], body["prompt"]) == (2, ["ask"], "Be brief.")


def test_the_organisations_direct_mode_switch_goes_over_nats(over_nats):
    """``direct_mode`` reaches the serving engine's service in the workspace's
    container, and reads the organisation's stored switch."""
    _nexus, service, served = over_nats
    alice = served.client("alice")  # a member of ws-1
    url = f"{PREFIX}/direct-mode?workspace_id=ws-1"
    answer = alice.get(url)
    assert answer.status_code == 200, answer.text
    assert answer.json() == {"organisation_allows": False}
    org_container = container_name("nexus", "organization", "org-1")
    store = service.policy_ops.store
    store.put(SandboxPolicyDocument(container=org_container, direct_on_machines=True))
    assert alice.get(url).json() == {"organisation_allows": True}


def test_sandbox_policies_and_access_requests_go_over_nats(over_nats):
    """The policy and access request routes of a client engine reach the serving
    engine's service over NATS, in the container of the route's workspace."""
    nexus, service, served = over_nats
    ada, alice = served.client("ada"), served.client("alice")  # ada: a Workspace Admin of ws-1
    url = f"{PREFIX}/sandbox-policy/workspaces/ws-1"

    read = ada.get(url)
    assert read.status_code == 200, read.text
    assert read.json()["policy"]["version"] == 0
    saved = ada.put(url, json={"allowed": [{"host": "api.example.com"}], "if_version": 0})
    assert saved.status_code == 200, saved.text
    assert saved.json()["policy"]["container"] == nexus.workspace("org-1", "ws-1")
    stale = ada.put(url, json={"allowed": [], "if_version": 0})
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "SANDBOX_POLICY_CONFLICT"
    refused = alice.put(url, json={"allowed": [], "if_version": 1})
    assert refused.status_code == 403, refused.text
    effective = ada.get(f"{url}/effective")
    assert "api.example.com" in {r["host"] for r in effective.json()["rules"]}

    session = place_session(nexus, service, "w1.nats")
    request = ask_access(service, session, "files.example.com")
    listed = ada.get(f"{PREFIX}/access-requests?workspace_id=ws-1&state=pending")
    assert listed.status_code == 200, listed.text
    assert [i["id"] for i in listed.json()["items"]] == [request]
    assert alice.get(f"{PREFIX}/access-requests?workspace_id=ws-1").status_code == 403

    # Made in another workspace (where ada is an admin too): not found there.
    nexus.grant("ada", "admin", nexus.workspace("org-1", "ws-2"))
    elsewhere = ada.post(
        f"{PREFIX}/access-requests/{request}/answer?workspace_id=ws-2",
        json={"session_id": session.id, "decision": "reject"},
    )
    assert elsewhere.status_code == 404, elsewhere.text

    answer = f"{PREFIX}/access-requests/{request}/answer?workspace_id=ws-1"
    approved = ada.post(answer, json={"session_id": session.id, "decision": "approve"})
    assert approved.status_code == 200, approved.text
    assert approved.json()["state"] == "approved" and approved.json()["scope"] == "sandbox"
    again = ada.post(answer, json={"session_id": session.id, "decision": "reject"})
    assert again.status_code == 409, again.text
    rights = alice.get(f"{PREFIX}/{session.id}/access-rights")
    assert rights.json() == {"approve": False, "allow_in_workspace": False, "reject": True}
