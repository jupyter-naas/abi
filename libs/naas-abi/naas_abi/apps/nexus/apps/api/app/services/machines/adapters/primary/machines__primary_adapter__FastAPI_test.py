"""The machine routes, through the real router, a real IAM and the core service; the
machines and codes are in the document store (SQLite, and PostgreSQL with
``DOCUMENT_TEST_POSTGRES_DSN``).

The header ``X-Test-User`` names who signs in; ``-`` is no one (the enrol route's
caller, a node with its code).
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import User, get_current_user_required
from naas_abi.apps.nexus.apps.api.app.core.config import settings
from naas_abi.apps.nexus.apps.api.app.core.workspace_catalog_seed import live_settings
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.adapters.primary.agent_sessions__primary_adapter__FastAPI import (  # noqa: E501
    get_agent_session_service,
)
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.testing import (
    document_root,
    fake_profiles,
    flags,
    sessions_iam,
)
from naas_abi.apps.nexus.apps.api.app.services.auth.credentials import (
    API_KEY,
    SESSION,
    accepted_kinds,
)
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.testing import principal_of
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.machines.adapters.primary import (
    machines__primary_adapter__FastAPI as routes,
)
from naas_abi_core.engine.call_context import (
    ANONYMOUS,
    CallContext,
    service_account,
    use_call_context,
    user,
)
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.services.agent_session.adapters.secondary.AgentTransportInMemoryAdapter import (  # noqa: E501
    AgentTransportInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.LivePublisherAdapters import (
    LivePublisherInMemoryAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.MachineStoreDocumentAdapter import (  # noqa: E501
    MachineStoreDocumentAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.SessionStoreDocumentAdapter import (  # noqa: E501
    SessionStoreDocumentAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.StaticAdapters import (
    FakeClock,
    OfferCheckStaticAdapter,
    WaitNotifierNoopAdapter,
)
from naas_abi_core.services.agent_session.AgentSessionRunner import RunnerSettings
from naas_abi_core.services.agent_session.AgentSessionService import AgentSessionService
from naas_abi_core.services.agent_session.MachinePorts import CODE_SECONDS, EnrolRefusedError
from naas_abi_core.services.document.DocumentService import DocumentService
from naas_abi_core.services.iam.IAMPorts import KeyRefusedError

pytestmark = pytest.mark.usefixtures("engine_iam")

PREFIX = "/api/machines"
NOBODY = "-"
FACTS = {"name": "Ada's laptop", "os": "linux", "arch": "x86_64", "node_version": "1.0.0"}
CODE = re.compile(r"^[ACDEFGHJKMNPQRTUVWXY34679]{4}-[ACDEFGHJKMNPQRTUVWXY34679]{4}$")


class AsHeaderCaller:
    """ASGI middleware: each request runs as ``api`` on behalf of the user its
    ``X-Test-User`` header names, or as no one for ``-`` (as Nexus's identity
    middleware does for a request with no credential)."""

    def __init__(self, app: object, nexus: NexusIam) -> None:
        self.app, self.nexus = app, nexus

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        name = dict(scope.get("headers") or []).get(b"x-test-user", b"alice").decode()
        if name == NOBODY:
            context = ANONYMOUS
        else:
            context = CallContext(
                principal=service_account("api"),
                on_behalf_of=user(principal_of(self.nexus, name)),
            )
        with use_call_context(context):
            await self.app(scope, receive, send)


def build_app(nexus: NexusIam, service: AgentSessionService | None) -> FastAPI:
    app = FastAPI()
    app.include_router(routes.router, prefix=PREFIX)
    app.add_middleware(AsHeaderCaller, nexus=nexus)

    def signed_in(request: Request) -> User:
        name = request.headers.get("x-test-user", "alice")
        if name == NOBODY:
            raise HTTPException(status_code=401, detail="Not authenticated")
        return User.model_construct(id=name, email=f"{name}@example.com", name=name.title())

    app.dependency_overrides[get_current_user_required] = signed_in
    app.dependency_overrides[get_agent_session_service] = lambda: service
    return app


def build_service(
    tmp_path: Path, nexus: NexusIam, root: DocumentService, clock: FakeClock
) -> AgentSessionService:
    service = AgentSessionService(
        store=SessionStoreDocumentAdapter(),
        machine_store=MachineStoreDocumentAdapter(),
        transport=AgentTransportInMemoryAdapter(state_root=str(tmp_path / "agents")),
        publisher=LivePublisherInMemoryAdapter(),
        waits=WaitNotifierNoopAdapter(),
        profiles=fake_profiles(),
        settings=RunnerSettings(idle_check_seconds=0),
        clock=clock,
        offers=OfferCheckStaticAdapter(),
    )
    service.set_services(IEngine.Services(iam=nexus.iam, document=root))
    return service


@pytest.fixture
def attempts(monkeypatch) -> list[tuple[str, str]]:
    """The rate limit's database, in memory: failed enrolments per caller."""
    seen: list[tuple[str, str]] = []

    async def ensure(identifier: str, endpoint: str, limit: int) -> None:
        if sum(1 for entry in seen if entry == (identifier, endpoint)) >= limit:
            raise HTTPException(status_code=429, detail="Too many attempts.")

    async def record(identifier: str, endpoint: str) -> None:
        seen.append((identifier, endpoint))

    monkeypatch.setattr(routes, "ensure_under_limit", ensure)
    monkeypatch.setattr(routes, "record_attempt", record)
    return seen


@pytest.fixture
def world(request, tmp_path, attempts) -> Iterator[tuple]:
    kind = getattr(request, "param", "sqlite")
    clock = FakeClock()
    with sessions_iam() as nexus, document_root(tmp_path, kind) as documents:
        service = build_service(tmp_path, nexus, documents, clock)
        yield nexus, service, clock, TestClient(build_app(nexus, service))


def _send(client: TestClient, who: str, method: str, url: str, body: dict | None = None):
    return client.request(method, url, json=body, headers={"X-Test-User": who})


def _code(client: TestClient, who: str = "alice") -> str:
    made = _send(client, who, "POST", f"{PREFIX}/codes")
    assert made.status_code == 201, made.text
    return made.json()["code"]


def _enrol(client: TestClient, code: str, **facts: str):
    return _send(client, NOBODY, "POST", f"{PREFIX}/enrol", {"code": code, **FACTS, **facts})


def _enrolled(client: TestClient, who: str = "alice") -> dict:
    enrolled = _enrol(client, _code(client, who))
    assert enrolled.status_code == 201, enrolled.text
    return enrolled.json()


@pytest.mark.parametrize("world", ["sqlite", "postgresql"], indirect=True)
def test_a_code_an_enrolment_the_list_and_a_removal(world):
    nexus, _, _, client = world
    made = _send(client, "alice", "POST", f"{PREFIX}/codes")
    assert made.status_code == 201, made.text
    code = made.json()
    assert CODE.match(code["code"])
    assert code["api_url"] == settings.api_url and code["expires_at"]

    enrolled = _enrol(client, code["code"])
    assert enrolled.status_code == 201, enrolled.text
    answer = enrolled.json()
    machine = answer["machine"]
    assert answer["key"].startswith("abi_sk_") and answer["key_id"]
    assert answer["machine_id"] == machine["id"]
    assert answer["account_name"] == machine["account_name"]
    assert answer["account_name"].startswith("machine/ada-s-laptop-")
    assert answer["subject_prefix"] == machine["subject_prefix"]
    assert answer["subject_prefix"].startswith("abi.node.")
    assert answer["nats_url"] == routes.nats_url()
    assert machine["owner"] == principal_of(nexus, "alice")
    assert (machine["name"], machine["os"], machine["state"]) == ("Ada's laptop", "linux", "active")
    principal, _ = nexus.iam.authenticate_key(answer["key"])
    assert principal.name == answer["account_name"]
    assert principal.owner_id == machine["owner"]

    listed = _send(client, "alice", "GET", PREFIX)
    assert listed.status_code == 200
    assert [m["id"] for m in listed.json()["items"]] == [machine["id"]]
    got = _send(client, "alice", "GET", f"{PREFIX}/{machine['id']}")
    assert got.status_code == 200 and got.json()["online"] is False

    removed = _send(client, "alice", "DELETE", f"{PREFIX}/{machine['id']}")
    assert removed.status_code == 200, removed.text
    assert removed.json()["state"] == "removed" and removed.json()["removed_at"]
    with pytest.raises(KeyRefusedError):
        nexus.iam.authenticate_key(answer["key"])
    assert _send(client, "alice", "GET", PREFIX).json()["items"] == []
    with_removed = _send(client, "alice", "GET", f"{PREFIX}?include_removed=true")
    assert [m["state"] for m in with_removed.json()["items"]] == ["removed"]
    again = _send(client, "alice", "DELETE", f"{PREFIX}/{machine['id']}")
    assert again.status_code == 200  # a removal can be done again


@pytest.mark.parametrize("case", ["wrong", "used", "expired", "malformed"])
def test_every_failed_code_gets_the_same_answer_and_counts(world, attempts, case):
    _, _, clock, client = world
    code = _code(client)
    if case == "wrong":
        code = "ACDE-ACDE"
    elif case == "used":
        assert _enrol(client, code).status_code == 201
    elif case == "expired":
        clock.advance(CODE_SECONDS + 1)
    else:
        code = "not a code"
    refused = _enrol(client, code)
    assert refused.status_code == 400, refused.text
    assert refused.json() == {
        "detail": {"code": "ENROL_REFUSED", "message": EnrolRefusedError.MESSAGE}
    }
    assert attempts == [("ip:testclient", routes.ENROL_ENDPOINT)]


def test_failed_enrolments_are_rate_limited_and_good_ones_are_not_counted(world, attempts):
    _, _, _, client = world
    assert _enrol(client, _code(client)).status_code == 201
    assert attempts == []
    for _ in range(settings.rate_limit_ip_attempts):
        assert _enrol(client, "ACDE-ACDE").status_code == 400
    # Over the limit, even a good code waits.
    assert _enrol(client, _code(client)).status_code == 429


def test_an_enrolment_with_a_session_still_makes_the_machine_of_the_codes_owner(world):
    # The route acts as ``api`` for no one: the code, not the caller, names the owner.
    nexus, _, _, client = world
    code = _code(client, "alice")
    enrolled = _send(client, "bob", "POST", f"{PREFIX}/enrol", {"code": code, **FACTS})
    assert enrolled.status_code == 201, enrolled.text
    assert enrolled.json()["machine"]["owner"] == principal_of(nexus, "alice")


def test_the_signed_in_routes_need_a_signed_in_caller(world):
    _, _, _, client = world
    machine = _enrolled(client)
    for method, url in (
        ("POST", f"{PREFIX}/codes"),
        ("GET", PREFIX),
        ("GET", f"{PREFIX}/{machine['machine_id']}"),
        ("DELETE", f"{PREFIX}/{machine['machine_id']}"),
    ):
        assert _send(client, NOBODY, method, url).status_code == 401, (method, url)


def test_only_a_session_makes_a_code():
    assert accepted_kinds(f"{PREFIX}/codes") == frozenset({SESSION})
    assert API_KEY in accepted_kinds(PREFIX)
    assert API_KEY in accepted_kinds(f"{PREFIX}/m-1")


def test_five_open_codes_at_most(world):
    _, _, clock, client = world
    for _ in range(5):
        _code(client)
    refused = _send(client, "alice", "POST", f"{PREFIX}/codes")
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "ENROL_CODE_LIMIT"
    _code(client, "bob")  # bob's own five
    clock.advance(CODE_SECONDS + 1)
    _code(client)


def test_another_user_gets_a_404_and_the_admin_lists_all(world):
    _, _, _, client = world
    machine_id = _enrolled(client, "alice")["machine_id"]
    for method in ("GET", "DELETE"):
        answer = _send(client, "bob", method, f"{PREFIX}/{machine_id}")
        assert answer.status_code == 404, (method, answer.text)
        assert answer.json() == {"detail": "Not found"}
    assert _send(client, "bob", "GET", PREFIX).json()["items"] == []
    assert _send(client, "bob", "GET", f"{PREFIX}?all=true").json()["items"] == []
    # The platform admin lists everyone's, and its own list is its own.
    everyone = _send(client, "root", "GET", f"{PREFIX}?all=true").json()["items"]
    assert [m["id"] for m in everyone] == [machine_id]
    assert _send(client, "root", "GET", PREFIX).json()["items"] == []
    assert _send(client, "alice", "GET", f"{PREFIX}/{machine_id}").json()["state"] == "active"


def test_the_platform_admin_removes_a_machine(world):
    nexus, _, _, client = world
    enrolled = _enrolled(client, "alice")
    removed = _send(client, "root", "DELETE", f"{PREFIX}/{enrolled['machine_id']}")
    assert removed.status_code == 200, removed.text
    assert removed.json()["state"] == "removed"
    with pytest.raises(KeyRefusedError):
        nexus.iam.authenticate_key(enrolled["key"])


def test_the_platform_admin_enrols_only_its_own_machine(world):
    nexus, _, _, client = world
    enrolled = _enrolled(client, "root")
    assert enrolled["machine"]["owner"] == principal_of(nexus, "root")
    assert _send(client, "alice", "GET", PREFIX).json()["items"] == []


def _routes(machine_id: str, code: str) -> list[tuple[str, str, str, dict | None]]:
    return [
        ("alice", "POST", f"{PREFIX}/codes", None),
        (NOBODY, "POST", f"{PREFIX}/enrol", {"code": code, **FACTS}),
        ("alice", "GET", PREFIX, None),
        ("root", "GET", f"{PREFIX}?all=true", None),
        ("alice", "GET", f"{PREFIX}/{machine_id}", None),
        ("alice", "DELETE", f"{PREFIX}/{machine_id}", None),
    ]


def test_every_route_is_a_404_when_the_feature_is_not_offered(world, monkeypatch):
    _, _, _, client = world
    machine_id = _enrolled(client)["machine_id"]
    code = _code(client)  # a code of the time the feature was offered
    monkeypatch.setattr(live_settings(), "feature_flags", flags(offered=False))
    for who, method, url, body in _routes(machine_id, code):
        answer = _send(client, who, method, url, body)
        assert answer.status_code == 404, (method, url, answer.text)
        assert answer.json() == {"detail": "Not found"}


def test_every_route_is_a_404_when_the_service_is_not_configured(world):
    nexus, _, _, client = world
    machine_id = _enrolled(client)["machine_id"]
    code = _code(client)
    off = TestClient(build_app(nexus, None))
    for who, method, url, body in _routes(machine_id, code):
        answer = _send(off, who, method, url, body)
        assert answer.status_code == 404, (method, url, answer.text)
        assert answer.json() == {"detail": "Not found"}


def test_in_a_view_the_machines_are_private(world, monkeypatch):
    _, _, _, client = world
    machine_id = _enrolled(client)["machine_id"]
    monkeypatch.setattr(routes, "viewing", lambda: True)
    listed = _send(client, "alice", "GET", PREFIX)
    assert listed.status_code == 200 and listed.json() == {"items": [], "cursor": None}
    assert _send(client, "alice", "GET", f"{PREFIX}/{machine_id}").status_code == 404
    assert _send(client, "alice", "DELETE", f"{PREFIX}/{machine_id}").status_code == 404
    assert _send(client, "alice", "POST", f"{PREFIX}/codes").status_code == 404


def test_invalid_input_is_a_422(world):
    _, _, _, client = world
    code = _code(client)
    assert _enrol(client, code, name="").status_code == 422
    assert _enrol(client, code, name="x" * 101).status_code == 422
    assert _enrol(client, code, os="x" * 65).status_code == 422
    assert _enrol(client, code).status_code == 201  # the code was not used up


@pytest.mark.parametrize(
    ("api_url", "expected"),
    [
        ("https://api.example.com", "wss://api.example.com/nats"),
        ("https://api.example.com/", "wss://api.example.com/nats"),
        ("http://localhost:9879", "ws://localhost:9879/nats"),
    ],
)
def test_the_nats_url_is_the_api_host_at_nats(api_url, expected):
    assert routes.nats_url(api_url) == expected


def test_the_list_takes_a_cursor_and_a_limit(world):
    _, _, clock, client = world
    ids = []
    for _ in range(3):
        ids.append(_enrolled(client)["machine_id"])
        clock.advance(1)
    first = _send(client, "alice", "GET", f"{PREFIX}?limit=2").json()
    assert [m["id"] for m in first["items"]] == ids[::-1][:2] and first["cursor"]
    rest = client.get(PREFIX, params={"limit": 2, "cursor": first["cursor"]}).json()
    assert [m["id"] for m in rest["items"]] == ids[:1] and rest["cursor"] is None
    assert _send(client, "alice", "GET", f"{PREFIX}?limit=0").status_code == 422
    assert _send(client, "alice", "GET", f"{PREFIX}?cursor=nonsense").status_code == 422
