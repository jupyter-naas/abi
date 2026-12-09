"""The agent profile routes, and the workspace offer at a start, a prompt and a
resume: the real routers, a real IAM and the core service with the fake ACP agent;
the profiles and events are in the document store (SQLite, and PostgreSQL with
``DOCUMENT_TEST_POSTGRES_DSN``).

The first test is the job's "done when": a start with a model the workspace does
not offer is refused (a 403 with the model's name, and no session), and a member
lists the workspace's profiles.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.core.workspace_catalog_seed import live_settings
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.testing import (
    FAKE_MODEL,
    FAKE_PROGRAM,
    FAKE_SPEC,
    OTHER_MODEL,
    WITHOUT_FEATURE,
    build_app,
    build_service,
    document_root,
    flags,
    sessions_iam,
    wait_for,
)
from naas_abi_core.services.agent_session.adapters.secondary.ProfileStoreDocumentAdapter import (  # noqa: E501
    ProfileStoreDocumentAdapter,
)
from naas_abi_core.services.agent_session.adapters.secondary.StaticAdapters import (
    OfferCheckStaticAdapter,
)
from naas_abi_core.services.agent_session.ProfilePorts import ProfileSpec
from naas_abi_core.services.agent_session.ProfileService import ProfileCatalog

pytestmark = pytest.mark.usefixtures("engine_iam")

PREFIX = "/api/agent-sessions"
PROFILES = f"{PREFIX}/profiles"
WS = "?workspace_id=ws-1"


@pytest.fixture
def world(request, tmp_path) -> Iterator[tuple]:
    kind = getattr(request, "param", "sqlite")
    offers = OfferCheckStaticAdapter()
    with sessions_iam() as nexus, document_root(tmp_path, kind) as documents:
        service = build_service(tmp_path, nexus, documents, offers=offers)
        service.start_runner("engine-1")
        try:
            yield nexus, service, offers
        finally:
            service.stop_runner()


def _send(client: TestClient, user: str, method: str, url: str, body: Any = None):
    return client.request(method, url, json=body, headers={"X-Test-User": user})


def _mine(**changes: Any) -> dict[str, Any]:
    return {"name": "Mine", "program": "fake", "model": FAKE_MODEL, **changes}


@pytest.mark.parametrize("world", ["sqlite", "postgresql"], indirect=True)
def test_a_model_not_offered_refuses_the_start_and_a_member_lists_the_profiles(world):
    nexus, service, offers = world
    client = TestClient(build_app(nexus, service))
    created = _send(client, "ada", "POST", f"{PROFILES}/mine{WS}", _mine(model=OTHER_MODEL))
    assert created.status_code == 201, created.text
    offers.models = frozenset({FAKE_MODEL})

    listed = _send(client, "alice", "GET", f"{PROFILES}{WS}")
    assert listed.status_code == 200, listed.text
    rows = {p["id"]: p for p in listed.json()["items"]}
    assert set(rows) == {"fake", "fake-tui", "mine"}
    assert (rows["fake"]["terminal"], rows["fake-tui"]["terminal"]) == (False, True)
    assert (rows["fake"]["builtin"], rows["fake"]["usable"], rows["fake"]["model_offered"]) == (
        True,
        True,
        True,
    )
    assert (rows["mine"]["usable"], rows["mine"]["model_offered"]) == (True, False)
    assert rows["mine"]["workspace_id"] == "ws-1" and rows["mine"]["version"] == 1

    refused = _send(client, "alice", "POST", PREFIX, {"workspace_id": "ws-1", "profile_id": "mine"})
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"]["code"] == "MODEL_NOT_OFFERED"
    assert OTHER_MODEL in refused.json()["detail"]["message"]
    # No session, and no agent.
    assert service.store.list_sessions().items == []
    assert service.runner.transport.opened == []

    offers.feature = False
    refused = _send(client, "alice", "POST", PREFIX, {"workspace_id": "ws-1", "profile_id": "fake"})
    assert refused.status_code == 403
    assert refused.json()["detail"]["code"] == "FEATURE_NOT_OFFERED"
    assert service.store.list_sessions().items == []


def test_an_admin_creates_updates_and_deletes_a_profile(world):
    nexus, service, _offers = world
    client = TestClient(build_app(nexus, service))
    created = _send(
        client,
        "ada",
        "POST",
        f"{PROFILES}/mine{WS}",
        _mine(prompt="Be brief.", tools=["ask"], secrets={}),
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert (body["id"], body["version"], body["builtin"]) == ("mine", 1, False)
    assert body["created_by"] and body["tools"] == ["ask"]

    again = _send(client, "ada", "POST", f"{PROFILES}/mine{WS}", _mine())
    assert again.status_code == 409 and again.json()["detail"]["code"] == "PROFILE_EXISTS"

    patched = _send(client, "ada", "PATCH", f"{PROFILES}/mine{WS}", {"prompt": "Be kind."})
    assert patched.status_code == 200, patched.text
    assert patched.json()["prompt"] == "Be kind." and patched.json()["tools"] == ["ask"]
    assert patched.json()["version"] == 2

    stale = _send(client, "ada", "PATCH", f"{PROFILES}/mine{WS}", {"prompt": "x", "version": 1})
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "PROFILE_CONFLICT"

    builtin = _send(client, "ada", "PATCH", f"{PROFILES}/fake{WS}", {"prompt": "x"})
    assert builtin.status_code == 409
    assert builtin.json()["detail"]["code"] == "PROFILE_READ_ONLY"
    assert _send(client, "ada", "DELETE", f"{PROFILES}/fake{WS}").status_code == 409

    got = _send(client, "alice", "GET", f"{PROFILES}/mine{WS}")
    assert got.status_code == 200 and got.json()["prompt"] == "Be kind."

    deleted = _send(client, "ada", "DELETE", f"{PROFILES}/mine{WS}&version=2")
    assert deleted.status_code == 204, deleted.text
    gone = _send(client, "alice", "GET", f"{PROFILES}/mine{WS}")
    assert gone.status_code == 404
    assert gone.json()["detail"]["code"] == "PROFILE_NOT_FOUND"


def test_a_patch_changes_the_stored_profile_that_a_built_in_profile_hides(tmp_path):
    """A built-in profile added later with a workspace profile's id hides it:
    a start uses the built-in one, and a PATCH still changes the stored one,
    from its own fields and version (never the built-in's)."""
    with sessions_iam() as nexus, document_root(tmp_path) as documents:
        before = build_service(tmp_path, nexus, documents)
        created = _send(
            TestClient(build_app(nexus, before)),
            "ada",
            "POST",
            f"{PROFILES}/mine{WS}",
            _mine(prompt="Be brief.", tools=["ask"]),
        )
        assert created.status_code == 201, created.text
        hiding = ProfileSpec(name="Built in", program="fake", model=OTHER_MODEL, mode="default")
        after = build_service(
            tmp_path,
            nexus,
            documents,
            profiles=ProfileCatalog(
                programs=[FAKE_PROGRAM],
                builtins=[("fake", FAKE_SPEC), ("mine", hiding)],
                store=ProfileStoreDocumentAdapter(),
            ),
        )
        client = TestClient(build_app(nexus, after))
        got = _send(client, "alice", "GET", f"{PROFILES}/mine{WS}").json()
        assert (got["builtin"], got["name"]) == (True, "Built in")

        # No version: the stored one's; the stored fields stay.
        patched = _send(client, "ada", "PATCH", f"{PROFILES}/mine{WS}", {"prompt": "Be kind."})
        assert patched.status_code == 200, patched.text
        body = patched.json()
        assert (body["builtin"], body["version"], body["name"]) == (False, 2, "Mine")
        assert (body["model"], body["tools"], body["prompt"]) == (FAKE_MODEL, ["ask"], "Be kind.")
        # The stored one's version, not the built-in's.
        again = _send(
            client, "ada", "PATCH", f"{PROFILES}/mine{WS}", {"prompt": "Be calm.", "version": 2}
        )
        assert again.status_code == 200, again.text
        assert again.json()["version"] == 3
        deleted = _send(client, "ada", "DELETE", f"{PROFILES}/mine{WS}&version=3")
        assert deleted.status_code == 204, deleted.text
        # The built-in one alone is read-only.
        alone = _send(client, "ada", "PATCH", f"{PROFILES}/mine{WS}", {"prompt": "x"})
        assert alone.status_code == 409
        assert alone.json()["detail"]["code"] == "PROFILE_READ_ONLY"


def test_a_member_may_not_change_profiles(world):
    nexus, service, _offers = world
    client = TestClient(build_app(nexus, service))
    assert _send(client, "ada", "POST", f"{PROFILES}/mine{WS}", _mine()).status_code == 201
    for method, url, body in (
        ("POST", f"{PROFILES}/other{WS}", _mine()),
        ("PATCH", f"{PROFILES}/mine{WS}", {"prompt": "x"}),
        ("DELETE", f"{PROFILES}/mine{WS}", None),
    ):
        answer = _send(client, "alice", method, url, body)
        assert answer.status_code == 403, (method, url, answer.text)


@pytest.mark.parametrize(
    "field", ["command", "args", "image", "endpoint", "base_url", "model_id", "provider"]
)
def test_a_body_cannot_set_what_a_program_sets(world, field):
    nexus, service, _offers = world
    client = TestClient(build_app(nexus, service))
    created = _send(client, "ada", "POST", f"{PROFILES}/mine{WS}", _mine(**{field: "x"}))
    assert created.status_code == 422, created.text
    assert created.json()["detail"]["code"] == "INVALID_PROFILE"
    assert field in created.json()["detail"]["message"]
    assert _send(client, "ada", "POST", f"{PROFILES}/mine{WS}", _mine()).status_code == 201
    patched = _send(client, "ada", "PATCH", f"{PROFILES}/mine{WS}", {field: "x"})
    assert patched.status_code == 422, patched.text


def test_invalid_profiles_are_a_422(world):
    nexus, service, _offers = world
    client = TestClient(build_app(nexus, service))
    for body in (
        _mine(model="a-model-the-program-does-not-run"),
        _mine(program="unknown"),
        _mine(tools=["shell"]),
        _mine(runs="anywhere"),
        _mine(secrets={"model_key": "a value, not a name"}),
        _mine(env={"PATH": "/opt/agent/bin"}),
        _mine(unknown_field=1),
    ):
        answer = _send(client, "ada", "POST", f"{PROFILES}/mine{WS}", body)
        assert answer.status_code == 422, (body, answer.text)


def _joined(*parts: str) -> str:
    return "".join(parts)


def _a_token() -> str:
    """A key-like value, built here: no key is written in the source."""
    return _joined("sk", "-", "ant", "-", "api03", "-", "Ab3" * 16)


def test_a_secret_value_is_refused_and_never_repeated(world):
    nexus, service, _offers = world
    client = TestClient(build_app(nexus, service))
    token = _a_token()
    for slots in ({"model_key": token}, {token: "MODEL_KEY"}):
        answer = _send(client, "ada", "POST", f"{PROFILES}/mine{WS}", _mine(secrets=slots))
        assert answer.status_code == 422, answer.text
        assert token not in answer.text
    assert _send(client, "ada", "GET", f"{PROFILES}/mine{WS}").status_code == 404


def test_runs_local_is_refused_outside_single_user_development(world):
    nexus, service, _offers = world
    client = TestClient(build_app(nexus, service))
    answer = _send(client, "ada", "POST", f"{PROFILES}/mine{WS}", _mine(runs="local"))
    assert answer.status_code == 422, answer.text
    assert "single-user development" in answer.json()["detail"]["message"]


def test_the_profile_routes_are_a_404_without_the_feature(world, monkeypatch):
    nexus, service, _offers = world
    client = TestClient(build_app(nexus, service))
    routes = (
        ("GET", f"{PROFILES}{WS}", None),
        ("GET", f"{PROFILES}/fake{WS}", None),
        ("POST", f"{PROFILES}/mine{WS}", {"command": "checked later"}),
        ("PATCH", f"{PROFILES}/fake{WS}", {"command": "checked later"}),
        ("DELETE", f"{PROFILES}/fake{WS}", None),
    )
    for method, url, body in routes:
        answer = _send(client, WITHOUT_FEATURE, method, url, body)
        assert answer.status_code == 404, (method, url, answer.text)
    monkeypatch.setattr(live_settings(), "feature_flags", flags(offered=False))
    for method, url, body in routes:
        answer = _send(client, "ada", method, url, body)
        assert answer.status_code == 404, (method, url, answer.text)
    # Not a session id: no session route reads /profiles.
    client_without = TestClient(build_app(nexus, None))
    assert _send(client_without, "alice", "GET", f"{PROFILES}{WS}").status_code == 404


def test_another_workspaces_profiles_are_not_seen(world):
    nexus, service, _offers = world
    client = TestClient(build_app(nexus, service))
    assert _send(client, "ada", "POST", f"{PROFILES}/mine{WS}", _mine()).status_code == 201
    # carol is in ws-2: ws-1 is a 404, and ws-2 has only the built-in profiles.
    assert _send(client, "carol", "GET", f"{PROFILES}{WS}").status_code == 404
    listed = _send(client, "carol", "GET", f"{PROFILES}?workspace_id=ws-2")
    assert [p["id"] for p in listed.json()["items"]] == ["fake", "fake-tui"]
    assert _send(client, "carol", "GET", f"{PROFILES}/mine?workspace_id=ws-2").status_code == 404


def _offer_refusals(service, session_id: str) -> list[dict[str, Any]]:
    return [
        e.data
        for e in service.store.read_events(session_id, limit=1000)
        if e.kind.value == "error" and e.data.get("code") == "offer_refused"
    ]


def test_an_offer_removed_after_the_start_refuses_the_prompt_and_the_resume(world):
    nexus, service, offers = world
    client = TestClient(build_app(nexus, service))

    def start(prompt: str | None = None) -> str:
        body = {"workspace_id": "ws-1", "profile_id": "fake", "prompt": prompt}
        started = _send(client, "alice", "POST", PREFIX, {k: v for k, v in body.items() if v})
        assert started.status_code == 201, started.text
        return started.json()["id"]

    def state(sid: str) -> str:
        return service.store.get_session(sid).state.value

    stopped = start("exit")  # its agent stops
    wait_for(lambda: state(stopped) == "stopped", what="stopped")
    live = start()
    wait_for(lambda: state(live) == "idle", what="idle")
    opened = len(service.runner.transport.opened)

    offers.models = frozenset({OTHER_MODEL})
    prompted = _send(client, "alice", "POST", f"{PREFIX}/{live}/prompt", {"content": "text"})
    assert prompted.status_code == 202, prompted.text
    refusal = wait_for(lambda: _offer_refusals(service, live), what="the refusal")[0]
    assert refusal["reason"] == "MODEL_NOT_OFFERED" and FAKE_MODEL in refusal["message"]
    kinds = [e.kind.value for e in service.store.read_events(live, limit=1000)]
    assert "turn_start" not in kinds and "text" not in kinds

    resumed = _send(client, "alice", "POST", f"{PREFIX}/{stopped}/resume")
    assert resumed.status_code == 200, resumed.text
    refusal = wait_for(lambda: _offer_refusals(service, stopped), what="the resume refusal")[0]
    assert refusal["reason"] == "MODEL_NOT_OFFERED"
    wait_for(lambda: state(stopped) == "stopped", what="still stopped")
    # No agent started for either.
    assert len(service.runner.transport.opened) == opened
