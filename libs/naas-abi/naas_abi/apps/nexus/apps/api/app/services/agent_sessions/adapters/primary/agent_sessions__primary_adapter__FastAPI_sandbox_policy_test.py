"""The sandbox policy and access request routes, through the real router, a real
IAM and the core service (its sandbox policies and access requests in the document
store; the sandboxes in the in-memory writer).

``olga`` is an admin of ``org-1``; ``ada`` an admin of ``ws-1``; ``alice`` and
``bob`` members of ``ws-1``; ``carol`` a member of ``ws-2``; ``dave`` a member of
``ws-1`` whose level does not use the feature.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import pytest
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.core.workspace_catalog_seed import live_settings
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.adapters.primary import (
    agent_sessions__primary_adapter__FastAPI_sandbox_policy as routes,
)
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.testing import (
    WITHOUT_FEATURE,
    ask_access,
    build_app,
    build_service,
    document_root,
    flags,
    place_session,
    sessions_iam,
)
from naas_abi.apps.nexus.apps.api.app.services.iam import authz
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import Offer
from naas_abi_core.services.agent_session.adapters.secondary.SandboxPolicyWriterInMemoryAdapter import (  # noqa: E501
    SandboxPolicyWriterInMemoryAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import Session
from naas_abi_core.services.agent_session.AgentSessionService import AgentSessionService
from naas_abi_core.services.agent_session.sandbox_policy.SandboxPolicyPorts import Placement

pytestmark = pytest.mark.usefixtures("engine_iam")

PREFIX = "/api/agent-sessions"
ORG = f"{PREFIX}/sandbox-policy/organizations/org-1"
WS1 = f"{PREFIX}/sandbox-policy/workspaces/ws-1"
WS2 = f"{PREFIX}/sandbox-policy/workspaces/ws-2"


@dataclass
class World:
    nexus: NexusIam
    service: AgentSessionService
    writer: SandboxPolicyWriterInMemoryAdapter
    client: TestClient

    def as_(self, name: str) -> Any:
        return _As(self.client, name)

    def session(self, sandbox_id: str, owner: str = "alice", workspace: str = "ws-1") -> Session:
        return place_session(self.nexus, self.service, sandbox_id, owner=owner, workspace=workspace)

    def ask(self, session: Session, host: str, **options: Any) -> str:
        return ask_access(self.service, session, host, **options)


class _As:
    def __init__(self, client: TestClient, name: str) -> None:
        self.client, self.headers = client, {"X-Test-User": name}

    def get(self, url: str, **kw: Any) -> Any:
        return self.client.get(url, headers=self.headers, **kw)

    def put(self, url: str, body: Any) -> Any:
        return self.client.put(url, json=body, headers=self.headers)

    def post(self, url: str, body: Any) -> Any:
        return self.client.post(url, json=body, headers=self.headers)


@pytest.fixture
def world(tmp_path) -> Iterator[World]:
    with sessions_iam() as nexus, document_root(tmp_path) as documents:
        nexus.grant("olga", "admin", nexus.org("org-1"))
        writer = SandboxPolicyWriterInMemoryAdapter()
        service = build_service(
            tmp_path,
            nexus,
            documents,
            sandbox_policy_writer=writer,
            access_request_watchers=False,
        )
        service.start_runner("engine-1")
        try:
            yield World(nexus, service, writer, TestClient(build_app(nexus, service)))
        finally:
            service.stop_runner()


def _hosts(entries: list[dict[str, Any]]) -> list[str]:
    return [e["host"] for e in entries]


# -- the done-when of the pages -------------------------------------------------------------


def test_an_org_admin_sets_the_floor_and_a_workspace_admin_adds_a_host(world):
    olga, ada = world.as_("olga"), world.as_("ada")
    sandbox = world.writer.add("w1.a", Placement(organization="org-1", workspace="ws-1"))

    read = olga.get(ORG)
    assert read.status_code == 200, read.text
    assert read.json()["policy"]["version"] == 0
    assert read.json()["policy"]["level"] == "organization"
    assert read.json()["rights"] == {"update": True, "approve": True}

    saved = olga.put(
        ORG,
        {
            "blocked": [{"host": "*.blocked.example"}],
            "may_allow": [{"host": "*.example.com"}, {"host": "pypi.org", "port": 443}],
            "access_requests": True,
            "if_version": 0,
        },
    )
    assert saved.status_code == 200, saved.text
    floor = saved.json()["policy"]
    assert floor["version"] == 1
    assert _hosts(floor["blocked"]) == ["*.blocked.example"]
    assert _hosts(floor["may_allow"]) == ["*.example.com", "pypi.org"]
    assert floor["container"] == world.nexus.org("org-1")

    # The workspace admin reads the workspace's document, not the floor: IAM shows
    # them nothing of the organisation (a 404, as the kernel decides).
    page = ada.get(WS1)
    assert page.status_code == 200, page.text
    assert page.json()["policy"]["level"] == "workspace"
    assert page.json()["rights"] == {"update": True, "approve": True}
    assert ada.get(ORG).status_code == 404
    assert ada.put(ORG, {"blocked": [], "if_version": 1}).status_code == 404

    # Inside the boundary: saved, and the live sandbox gets it.
    added = ada.put(
        WS1, {"allowed": [{"host": "api.example.com", "note": "The build"}], "if_version": 0}
    )
    assert added.status_code == 200, added.text
    assert _hosts(added.json()["policy"]["allowed"]) == ["api.example.com"]
    assert added.json()["sandboxes"]["failed"] == 0
    written = world.writer.policies[sandbox.id]
    assert "api.example.com" in {r.host for r in written.rules}

    # Outside the boundary: refused with a clear message.
    outside = ada.put(WS1, {"allowed": [{"host": "evil.test"}], "if_version": 1})
    assert outside.status_code == 422, outside.text
    detail = outside.json()["detail"]
    assert detail["code"] == "INVALID_REQUEST"
    assert "outside the organization's boundary" in detail["message"]
    # Blocked by the organization: refused too.
    blocked = ada.put(WS1, {"allowed": [{"host": "a.blocked.example"}], "if_version": 1})
    assert blocked.status_code == 422
    assert "blocked by the organization" in blocked.json()["detail"]["message"]

    # The effective policy: the workspace's rule, and an entry the floor makes inactive.
    olga.put(
        ORG,
        {
            "blocked": [{"host": "*.blocked.example"}, {"host": "api.example.com"}],
            "may_allow": [{"host": "*.example.com"}],
            "if_version": 1,
        },
    )
    effective = ada.get(f"{WS1}/effective")
    assert effective.status_code == 200, effective.text
    inactive = effective.json()["inactive"]
    assert [(i["rule"]["host"], i["reason"]) for i in inactive] == [("api.example.com", "blocked")]
    assert "Blocked by the organization" in inactive[0]["detail"]
    assert "api.example.com" not in {r["host"] for r in effective.json()["rules"]}


def test_a_save_at_another_version_is_a_conflict(world):
    ada = world.as_("ada")
    assert (
        ada.put(WS1, {"allowed": [{"host": "a.example.com"}], "if_version": 0}).status_code == 200
    )
    stale = ada.put(WS1, {"allowed": [{"host": "b.example.com"}], "if_version": 0})
    assert stale.status_code == 409, stale.text
    assert stale.json()["detail"]["code"] == "SANDBOX_POLICY_CONFLICT"
    assert _hosts(ada.get(WS1).json()["policy"]["allowed"]) == ["a.example.com"]


def test_the_container_comes_from_the_route_never_from_the_body(world):
    ada = world.as_("ada")
    for body in (
        {"container": world.nexus.org("org-1"), "allowed": []},
        {"may_allow": [{"host": "*.example.com"}]},
        {"access_requests": False},
    ):
        answer = ada.put(WS1, body)
        assert answer.status_code == 422, (body, answer.text)
    # The workspace admin of ws-1 changes nothing in ws-2.
    assert ada.put(WS2, {"allowed": [{"host": "a.example.com"}]}).status_code in (403, 404)


def test_a_member_reads_and_does_not_change(world):
    alice = world.as_("alice")
    read = alice.get(WS1)
    assert read.status_code == 200, read.text
    assert read.json()["rights"] == {"update": False, "approve": False}
    refused = alice.put(WS1, {"allowed": [{"host": "a.example.com"}], "if_version": 0})
    assert refused.status_code == 403
    assert alice.get(f"{PREFIX}/access-requests?workspace_id=ws-1").status_code == 403
    assert alice.get(ORG).status_code == 404


# -- access requests ------------------------------------------------------------------------


def test_a_workspace_admin_answers_from_the_workspace_page(world):
    ada, alice = world.as_("ada"), world.as_("alice")
    olga = world.as_("olga")
    session = world.session("w1.a")
    first = world.ask(session, "api.example.com")
    second = world.ask(session, "files.example.com")

    listed = ada.get(f"{PREFIX}/access-requests?workspace_id=ws-1&state=pending")
    assert listed.status_code == 200, listed.text
    items = listed.json()["items"]
    assert {i["host"] for i in items} == {"api.example.com", "files.example.com"}
    assert all(i["session_id"] == session.id and i["workspace"] == "ws-1" for i in items)
    assert items[0]["rule"]["host"] in {"api.example.com", "files.example.com"}

    url = f"{PREFIX}/access-requests/{first}/answer?workspace_id=ws-1"
    approved = ada.post(
        url, {"session_id": session.id, "decision": "approve", "scope": "workspace"}
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["state"] == "approved" and approved.json()["scope"] == "workspace"
    assert "api.example.com" in _hosts(ada.get(WS1).json()["policy"]["allowed"])
    # Answered already: a conflict.
    again = ada.post(url, {"session_id": session.id, "decision": "reject"})
    assert again.status_code == 409
    assert again.json()["detail"]["code"] == "ACCESS_REQUEST_NOT_OPEN"

    # The owner may reject, not approve.
    url = f"{PREFIX}/access-requests/{second}/answer?workspace_id=ws-1"
    assert alice.post(url, {"session_id": session.id, "decision": "approve"}).status_code == 403
    rejected = alice.post(url, {"session_id": session.id, "decision": "reject"})
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["state"] == "rejected"

    recent = ada.get(f"{PREFIX}/access-requests?workspace_id=ws-1").json()["items"]
    assert {i["state"] for i in recent} == {"approved", "rejected"}
    assert ada.get(f"{PREFIX}/access-requests?workspace_id=ws-1&state=pending").json() == {
        "items": [],
        "cursor": None,
    }
    # An org admin answers there too (the org's admins hold the role below it).
    assert olga.get(f"{PREFIX}/access-requests?workspace_id=ws-1").status_code == 200


def test_an_answer_names_a_request_of_its_workspace(world):
    """The feature is checked in the workspace the route names: a request of a sandbox
    of another workspace is not found there."""
    world.nexus.grant("ada", "admin", world.nexus.workspace("org-1", "ws-2"))
    ada = world.as_("ada")
    session = world.session("w1.a")
    request = world.ask(session, "api.example.com")
    url = f"{PREFIX}/access-requests/{request}/answer?workspace_id=ws-2"
    answer = ada.post(url, {"session_id": session.id, "decision": "reject"})
    assert answer.status_code == 404, answer.text
    pending = world.service.access_ops.store.get(request)
    assert pending is not None and pending.state == "pending"


def test_the_session_card_reads_what_the_caller_may_answer(world, monkeypatch):
    alice, bob = world.as_("alice"), world.as_("bob")
    session = world.session("w1.a")
    rights = alice.get(f"{PREFIX}/{session.id}/access-rights")
    assert rights.status_code == 200, rights.text
    assert rights.json() == {"approve": False, "allow_in_workspace": False, "reject": True}
    # Another member does not see the session.
    assert bob.get(f"{PREFIX}/{session.id}/access-rights").status_code == 404
    # A platform admin reads the session and holds ApproveAccess: it answers as an approver.
    root = world.as_("root").get(f"{PREFIX}/{session.id}/access-rights")
    assert root.json() == {"approve": True, "allow_in_workspace": True, "reject": True}
    # A workspace admin who owns a session approves in it.
    mine = world.session("w1.b", owner="ada")
    rights = world.as_("ada").get(f"{PREFIX}/{mine.id}/access-rights")
    assert rights.json() == {"approve": True, "allow_in_workspace": True, "reject": True}

    # Without ApproveAccess, only the owner rejects.
    async def no_rights(_container: str, **actions: str) -> dict[str, bool]:
        return dict.fromkeys(actions, False)

    monkeypatch.setattr(routes, "_rights", no_rights)
    root = world.as_("root").get(f"{PREFIX}/{session.id}/access-rights")
    assert root.json() == {"approve": False, "allow_in_workspace": False, "reject": False}
    owner = alice.get(f"{PREFIX}/{session.id}/access-rights")
    assert owner.json()["reject"] is True


# -- off ------------------------------------------------------------------------------------


def _every_route(session_id: str) -> list[tuple[str, str, Any]]:
    return [
        ("GET", ORG, None),
        ("PUT", ORG, {"blocked": []}),
        ("GET", WS1, None),
        ("PUT", WS1, {"allowed": []}),
        ("GET", f"{WS1}/effective", None),
        ("GET", f"{PREFIX}/access-requests?workspace_id=ws-1", None),
        (
            "POST",
            f"{PREFIX}/access-requests/ar_x/answer?workspace_id=ws-1",
            {"session_id": session_id, "decision": "reject"},
        ),
        ("GET", f"{PREFIX}/{session_id}/access-rights", None),
        ("GET", f"{PREFIX}/direct-mode?workspace_id=ws-1", None),
    ]


def _send(world: World, name: str, method: str, url: str, body: Any) -> Any:
    return world.client.request(method, url, json=body, headers={"X-Test-User": name})


def test_every_route_is_a_404_when_the_feature_is_not_offered(world, monkeypatch):
    session = world.session("w1.a")
    monkeypatch.setattr(live_settings(), "feature_flags", flags(offered=False))
    for method, url, body in _every_route(session.id):
        for name in ("olga", "ada", "alice"):
            answer = _send(world, name, method, url, body)
            assert answer.status_code == 404, (name, method, url, answer.text)
            assert answer.json() == {"detail": "Not found"}


def test_the_org_routes_are_a_404_when_its_offer_leaves_the_feature_out(world, monkeypatch):
    async def offer_of(container: str) -> Offer:
        return Offer(features=frozenset({"chat"}))

    monkeypatch.setattr(authz.AUTHZ, "offer_of", offer_of)
    olga = world.as_("olga")
    assert olga.get(ORG).status_code == 404
    assert olga.put(ORG, {"blocked": []}).status_code == 404


def test_the_workspace_routes_are_a_404_for_a_level_without_the_feature(world):
    session = world.session("w1.a")
    for method, url, body in _every_route(session.id)[2:]:
        answer = _send(world, WITHOUT_FEATURE, method, url, body)
        assert answer.status_code == 404, (method, url, answer.text)


def test_every_route_is_a_404_when_the_service_is_off(world):
    app = build_app(world.nexus, None)
    client = TestClient(app)
    for method, url, body in _every_route("s-x"):
        answer = client.request(method, url, json=body, headers={"X-Test-User": "olga"})
        assert answer.status_code == 404, (method, url, answer.text)


def test_an_unknown_organisation_is_a_404_as_a_hidden_one(world):
    olga = world.as_("olga")
    for org_id in ("nowhere", "org-1x"):
        url = f"{PREFIX}/sandbox-policy/organizations/{org_id}"
        assert olga.get(url).status_code == 404
        assert olga.put(url, {"blocked": [], "if_version": 0}).status_code == 404


def test_an_unknown_workspace_is_a_404(world):
    ada = world.as_("ada")
    assert ada.get(f"{PREFIX}/sandbox-policy/workspaces/nowhere").status_code == 404
    assert ada.get(f"{PREFIX}/access-requests?workspace_id=nowhere").status_code == 404


# -- direct mode on enrolled machines ---------------------------------------------------------


def test_the_org_admin_turns_direct_mode_on_and_a_member_reads_it(world):
    olga, alice, ada = world.as_("olga"), world.as_("alice"), world.as_("ada")
    url = f"{PREFIX}/direct-mode?workspace_id=ws-1"
    assert alice.get(url).json() == {"organisation_allows": False}
    assert olga.get(ORG).json()["policy"]["direct_on_machines"] is False

    saved = olga.put(ORG, {"direct_on_machines": True, "if_version": 0})
    assert saved.status_code == 200, saved.text
    assert saved.json()["policy"]["direct_on_machines"] is True
    assert olga.get(ORG).json()["policy"]["direct_on_machines"] is True
    answer = alice.get(url)
    assert answer.status_code == 200, answer.text
    assert answer.json() == {"organisation_allows": True}
    # A workspace's document has no such field: the body is refused.
    refused = ada.put(WS1, {"allowed": [], "direct_on_machines": True})
    assert refused.status_code == 422, refused.text
    # A save without it turns it off.
    assert olga.put(ORG, {"blocked": [], "if_version": 1}).status_code == 200
    assert alice.get(url).json() == {"organisation_allows": False}


def test_direct_mode_is_a_404_for_another_workspace(world):
    # carol is a member of ws-2 only.
    assert world.as_("carol").get(f"{PREFIX}/direct-mode?workspace_id=ws-1").status_code in (
        403,
        404,
    )
