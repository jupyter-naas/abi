from __future__ import annotations

from typing import Any

import pytest
from naas_abi_core.services.coding_environment.adapters.secondary.CoderAdapter import (
    CoderAdapter,
)
from naas_abi_core.services.coding_environment.CodingEnvironmentPorts import (
    PHASE_ERROR,
    PHASE_RUNNING,
    AccessDeniedError,
    WorkspaceNameConflictError,
    WorkspaceNotFoundError,
)
from naas_abi_core.services.coding_environment.tests.coding_environment__secondary_adapter__generic_test import (
    GenericCodingEnvironmentSecondaryAdapterTest,
)


class FakeResponse:
    def __init__(self, status_code: int = 200, payload: Any = None, text: str = ""):
        self.status_code = status_code
        self._payload = payload
        self.text = text
        self.content = b"{}" if payload is not None else b""

    def json(self) -> Any:
        return self._payload


class FakeSession:
    """Routes (method, url-substring) -> FakeResponse; records all calls."""

    def __init__(self, routes: list[tuple[str, str, FakeResponse]]):
        self.routes = list(routes)
        self.calls: list[dict] = []

    def request(self, method, url, headers=None, json=None, timeout=None):
        self.calls.append(
            {"method": method, "url": url, "headers": headers, "json": json}
        )
        for m, substring, response in self.routes:
            if m == method and substring in url:
                return response
        return FakeResponse(404, {"message": "not found"}, "not found")

    def find(self, method: str, substring: str) -> dict | None:
        for call in self.calls:
            if call["method"] == method and substring in call["url"]:
                return call
        return None


def _adapter(session: FakeSession) -> CoderAdapter:
    return CoderAdapter(
        access_url="https://coder.example.com",
        wildcard_access_url="*.coder.example.com",
        admin_token="admin-token",
        session=session,
    )


_RUNNING_WORKSPACE = {
    "id": "ws-1",
    "name": "dev",
    "owner_name": "alice",
    "latest_build": {
        "status": "running",
        "job": {"status": "succeeded"},
        "resources": [{"agents": [{"name": "main", "status": "connected"}]}],
    },
}


class TestCoderAdapter(GenericCodingEnvironmentSecondaryAdapterTest):
    @pytest.fixture
    def adapter_class(self):
        return CoderAdapter


def test_provision_posts_expected_body_and_normalizes_status() -> None:
    session = FakeSession(
        [
            ("GET", "/organizations/default", FakeResponse(200, {"id": "org-1"})),
            (
                "POST",
                "/members/user-1/workspaces",
                FakeResponse(201, _RUNNING_WORKSPACE),
            ),
        ]
    )
    adapter = _adapter(session)

    status = adapter.provision(
        user_id="user-1", template_id="tmpl-1", name="dev", params={"size": "L"}
    )

    assert status.id == "ws-1"
    assert status.phase == PHASE_RUNNING
    assert status.agent_ready is True

    call = session.find("POST", "/workspaces")
    assert call is not None
    body = call["json"]
    assert body["template_id"] == "tmpl-1"
    assert body["name"] == "dev"
    assert body["automatic_updates"] == "never"
    assert body["ttl_ms"] == 3_600_000
    assert body["rich_parameter_values"] == [{"name": "size", "value": "L"}]
    # admin token must be used on the control-plane call
    assert call["headers"]["Coder-Session-Token"] == "admin-token"


def test_name_conflict_maps_to_typed_error() -> None:
    session = FakeSession(
        [
            ("GET", "/organizations/default", FakeResponse(200, {"id": "org-1"})),
            (
                "POST",
                "/members/user-1/workspaces",
                FakeResponse(409, {"message": "exists"}, "exists"),
            ),
        ]
    )
    adapter = _adapter(session)
    with pytest.raises(WorkspaceNameConflictError):
        adapter.provision(user_id="user-1", template_id="t", name="dev")


def test_name_conflict_400_validation_maps_to_typed_error() -> None:
    detail = (
        '{"message":"Workspace \\"slides-q3-br\\" already exists.",'
        '"validations":[{"field":"name","detail":"This value is already in use '
        'and should be unique."}]}'
    )
    session = FakeSession(
        [
            ("GET", "/organizations/default", FakeResponse(200, {"id": "org-1"})),
            (
                "POST",
                "/members/user-1/workspaces",
                FakeResponse(400, {"message": "already exists"}, detail),
            ),
        ]
    )
    adapter = _adapter(session)
    with pytest.raises(WorkspaceNameConflictError):
        adapter.provision(user_id="user-1", template_id="t", name="slides-q3-br")


def test_get_parameters_reads_latest_build() -> None:
    session = FakeSession(
        [
            (
                "GET",
                "/workspaces/ws-1",
                FakeResponse(200, {"id": "ws-1", "latest_build": {"id": "b-9"}}),
            ),
            (
                "GET",
                "/workspacebuilds/b-9/parameters",
                FakeResponse(
                    200,
                    [
                        {"name": "sidecar_secret", "value": "abc123"},
                        {"name": "branch", "value": "slides/q3-br"},
                    ],
                ),
            ),
        ]
    )
    params = _adapter(session).get_parameters(workspace_id="ws-1")
    assert params["sidecar_secret"] == "abc123"
    assert params["branch"] == "slides/q3-br"


def test_access_denied_maps_to_typed_error() -> None:
    session = FakeSession(
        [("GET", "/organizations/default", FakeResponse(403, {}, "forbidden"))]
    )
    adapter = _adapter(session)
    with pytest.raises(AccessDeniedError):
        adapter.list_templates()


def test_ensure_user_creates_when_missing() -> None:
    session = FakeSession(
        [
            ("GET", "/users/alice", FakeResponse(404, {"message": "nf"}, "nf")),
            ("GET", "/organizations/default", FakeResponse(200, {"id": "org-1"})),
            ("POST", "/users", FakeResponse(201, {"id": "user-9"})),
        ]
    )
    adapter = _adapter(session)

    user_id = adapter.ensure_user(
        external_id="ext", email="alice@example.com", username="alice"
    )
    assert user_id == "user-9"

    call = session.find("POST", "/users")
    assert call is not None
    assert call["json"]["login_type"] == "none"
    assert call["json"]["organization_ids"] == ["org-1"]


def test_ensure_user_sanitizes_username() -> None:
    session = FakeSession(
        [
            ("GET", "/users/local-admin", FakeResponse(404, {}, "nf")),
            ("GET", "/organizations/default", FakeResponse(200, {"id": "org-1"})),
            ("POST", "/users", FakeResponse(201, {"id": "user-7"})),
        ]
    )
    adapter = _adapter(session)
    uid = adapter.ensure_user(
        external_id="ext", email="admin@example.com", username="Local Admin"
    )
    assert uid == "user-7"
    call = session.find("POST", "/users")
    assert call is not None
    assert call["json"]["username"] == "local-admin"


def test_list_environments_resolves_username_and_filters_by_owner() -> None:
    session = FakeSession(
        [
            (
                "GET",
                "/users/user-1",
                FakeResponse(200, {"id": "user-1", "username": "alice"}),
            ),
            (
                "GET",
                "/workspaces?q=owner:alice",
                FakeResponse(200, {"workspaces": [_RUNNING_WORKSPACE], "count": 1}),
            ),
        ]
    )
    adapter = _adapter(session)
    envs = adapter.list_environments(user_id="user-1")
    assert [e.id for e in envs] == ["ws-1"]
    assert envs[0].phase == PHASE_RUNNING
    # resolved the username from the id, then filtered by owner:<username>
    assert session.find("GET", "/users/user-1") is not None
    filter_call = session.find("GET", "/workspaces?q=owner:")
    assert filter_call is not None and "owner:alice" in filter_call["url"]


def test_delete_orphans_a_stuck_failed_delete() -> None:
    failed = {
        "id": "ws-9",
        "name": "dev",
        "latest_build": {"transition": "delete", "status": "failed"},
    }
    session = FakeSession(
        [
            ("GET", "/workspaces/ws-9", FakeResponse(200, failed)),
            ("POST", "/workspaces/ws-9/builds", FakeResponse(201, {})),
        ]
    )
    _adapter(session).delete(workspace_id="ws-9")
    call = session.find("POST", "/workspaces/ws-9/builds")
    assert call is not None
    assert call["json"] == {"transition": "delete", "orphan": True}


def test_delete_normal_when_not_stuck() -> None:
    session = FakeSession(
        [
            ("GET", "/workspaces/ws-1", FakeResponse(200, _RUNNING_WORKSPACE)),
            ("POST", "/workspaces/ws-1/builds", FakeResponse(201, {})),
        ]
    )
    _adapter(session).delete(workspace_id="ws-1")
    call = session.find("POST", "/workspaces/ws-1/builds")
    assert call is not None
    assert call["json"] == {"transition": "delete"}


def test_list_environments_shows_failed_delete() -> None:
    # A stuck (failed) delete must remain visible — otherwise it is invisible in
    # the UI yet still blocks its workspace name in Coder.
    failed = {
        "id": "ws-x",
        "name": "dev",
        "latest_build": {
            "transition": "delete",
            "status": "failed",
            "job": {"status": "failed"},
        },
    }
    session = FakeSession(
        [
            ("GET", "/users/u1", FakeResponse(200, {"id": "u1", "username": "alice"})),
            ("GET", "/workspaces?q=owner:alice", FakeResponse(200, {"workspaces": [failed]})),
        ]
    )
    envs = _adapter(session).list_environments(user_id="u1")
    assert [e.id for e in envs] == ["ws-x"]
    assert envs[0].phase == PHASE_ERROR


def test_list_environments_excludes_deleting() -> None:
    deleting = {
        "id": "ws-del",
        "name": "old",
        "latest_build": {"status": "deleting", "transition": "delete"},
    }
    session = FakeSession(
        [
            ("GET", "/users/user-1", FakeResponse(200, {"id": "user-1", "username": "alice"})),
            (
                "GET",
                "/workspaces?q=owner:alice",
                FakeResponse(200, {"workspaces": [_RUNNING_WORKSPACE, deleting]}),
            ),
        ]
    )
    envs = _adapter(session).list_environments(user_id="user-1")
    assert [e.id for e in envs] == ["ws-1"]  # the deleting workspace is filtered out


def test_list_environments_empty() -> None:
    session = FakeSession(
        [
            ("GET", "/users/u9", FakeResponse(200, {"id": "u9", "username": "bob"})),
            ("GET", "/workspaces?q=owner:bob", FakeResponse(200, {"workspaces": []})),
        ]
    )
    assert _adapter(session).list_environments(user_id="u9") == []


def test_get_logs_merges_build_and_agent_logs() -> None:
    workspace = {
        "id": "ws-1",
        "name": "dev",
        "latest_build": {
            "id": "b1",
            "resources": [{"agents": [{"id": "a1", "name": "main"}]}],
        },
    }
    session = FakeSession(
        [
            ("GET", "/workspaces/ws-1", FakeResponse(200, workspace)),
            (
                "GET",
                "/workspacebuilds/b1/logs",
                FakeResponse(200, [{"output": "Creating container..."}, {"output": ""}]),
            ),
            (
                "GET",
                "/workspaceagents/a1/logs",
                FakeResponse(200, [{"output": "Installing code-server..."}]),
            ),
        ]
    )
    logs = _adapter(session).get_logs(workspace_id="ws-1")
    assert logs == ["Creating container...", "Installing code-server..."]


def test_get_status_maps_404_and_invalid_uuid_to_not_found() -> None:
    s404 = FakeSession([("GET", "/workspaces/abc", FakeResponse(404, {}, "nope"))])
    with pytest.raises(WorkspaceNotFoundError):
        _adapter(s404).get_status(workspace_id="abc")

    s400 = FakeSession(
        [("GET", "/workspaces/code-server", FakeResponse(400, {}, 'Invalid UUID "code-server"'))]
    )
    with pytest.raises(WorkspaceNotFoundError):
        _adapter(s400).get_status(workspace_id="code-server")


def test_ensure_user_returns_existing() -> None:
    session = FakeSession(
        [("GET", "/users/alice", FakeResponse(200, {"id": "user-1", "email": "a@b.c"}))]
    )
    adapter = _adapter(session)
    assert (
        adapter.ensure_user(
            external_id="x", email="a@b.c", username="alice", vouched_email=True
        )
        == "user-1"
    )


def test_ensure_user_activates_dormant_on_create() -> None:
    session = FakeSession(
        [
            ("GET", "/users/alice", FakeResponse(404, {}, "nf")),
            ("GET", "/organizations/default", FakeResponse(200, {"id": "org-1"})),
            ("POST", "/users", FakeResponse(201, {"id": "user-9", "status": "dormant"})),
            (
                "PUT",
                "/users/user-9/status/activate",
                FakeResponse(200, {"id": "user-9", "status": "active"}),
            ),
        ]
    )
    adapter = _adapter(session)
    uid = adapter.ensure_user(external_id="x", email="a@b.c", username="alice")
    assert uid == "user-9"
    assert session.find("PUT", "/users/user-9/status/activate") is not None


def test_ensure_user_activates_existing_dormant() -> None:
    session = FakeSession(
        [
            (
                "GET",
                "/users/alice",
                FakeResponse(200, {"id": "user-1", "status": "dormant", "email": "a@b.c"}),
            ),
            ("PUT", "/users/user-1/status/activate", FakeResponse(200, {})),
        ]
    )
    adapter = _adapter(session)
    assert (
        adapter.ensure_user(
            external_id="x", email="a@b.c", username="alice", vouched_email=True
        )
        == "user-1"
    )
    assert session.find("PUT", "/status/activate") is not None


def test_ensure_user_skips_activate_when_active() -> None:
    session = FakeSession(
        [
            (
                "GET",
                "/users/alice",
                FakeResponse(200, {"id": "user-1", "status": "active", "email": "a@b.c"}),
            )
        ]
    )
    adapter = _adapter(session)
    assert (
        adapter.ensure_user(
            external_id="x", email="a@b.c", username="alice", vouched_email=True
        )
        == "user-1"
    )
    assert session.find("PUT", "/status/activate") is None


@pytest.mark.parametrize(
    "user, email, vouched",
    [
        ({"email": "a@b.c"}, "a@b.c", False),  # nobody vouches for the email
        ({"email": "bob@b.c"}, "a@b.c", True),  # someone else's user
        ({"email": "a@b.c", "roles": [{"name": "owner"}]}, "a@b.c", True),
        ({"email": "a@b.c", "roles": ["user-admin"]}, "a@b.c", True),
    ],
)
def test_an_existing_user_is_never_handed_to_whoever_asks_first(
    user, email, vouched
) -> None:
    """Regression: a display name chosen to match someone else's Coder username
    (or an administrator's) must not make their environments the caller's."""
    session = FakeSession(
        [("GET", "/users/alice", FakeResponse(200, {"id": "user-1", **user}))]
    )
    adapter = _adapter(session)
    with pytest.raises(AccessDeniedError):
        adapter.ensure_user(
            external_id="usr-m", email=email, username="alice", vouched_email=vouched
        )
    assert adapter.find_user(external_id="usr-m") is None


def test_a_user_bound_to_one_principal_is_never_bound_to_another() -> None:
    session = FakeSession(
        [("GET", "/users/alice", FakeResponse(200, {"id": "user-1", "email": "a@b.c"}))]
    )
    adapter = _adapter(session)
    adapter.ensure_user(
        external_id="usr-a", email="a@b.c", username="alice", vouched_email=True
    )
    assert adapter.ensure_user(external_id="usr-a", email="x", username="alice") == (
        "user-1"
    )
    with pytest.raises(AccessDeniedError):
        adapter.ensure_user(
            external_id="usr-m", email="a@b.c", username="alice", vouched_email=True
        )


def test_get_access_builds_redemption_url() -> None:
    session = FakeSession(
        [
            (
                "POST",
                "/users/user-1/keys/tokens",
                FakeResponse(201, {"key": "tok-abc"}),
            ),
            ("GET", "/workspaces/ws-1", FakeResponse(200, _RUNNING_WORKSPACE)),
            (
                "GET",
                "/applications/host",
                FakeResponse(200, {"host": "*.coder.example.com"}),
            ),
        ]
    )
    adapter = _adapter(session)

    access = adapter.get_access(
        workspace_id="ws-1", user_id="user-1", app_slug="code-server"
    )

    assert access.token == "tok-abc"
    assert access.url == (
        "https://code-server--main--dev--alice.coder.example.com/"
        "?coder_session_token=tok-abc"
    )
    # token minting requests the application_connect scope, lifetime in ns
    mint = session.find("POST", "/keys/tokens")
    assert mint is not None
    assert mint["json"]["scope"] == "application_connect"
    assert mint["json"]["lifetime"] == 3600 * 1_000_000_000


def test_get_access_strips_internal_app_host_port() -> None:
    # Coder echoes the wildcard with the internal access-URL port appended; the
    # browser-facing app URL must drop it and ride the TLS edge on 443.
    session = FakeSession(
        [
            ("POST", "/users/user-1/keys/tokens", FakeResponse(201, {"key": "tok"})),
            ("GET", "/workspaces/ws-1", FakeResponse(200, _RUNNING_WORKSPACE)),
            (
                "GET",
                "/applications/host",
                FakeResponse(200, {"host": "*.coder.nexus.localhost:7080"}),
            ),
        ]
    )
    access = _adapter(session).get_access(
        workspace_id="ws-1", user_id="user-1", app_slug="code-server"
    )
    assert ":7080" not in access.url
    assert access.url.startswith(
        "https://code-server--main--dev--alice.coder.nexus.localhost/"
    )


def test_agent_ready_false_while_app_initializing() -> None:
    # Agent connected but code-server still installing -> not ready (avoids the
    # transient 502 when the iframe embeds too early).
    workspace: dict[str, Any] = {
        "id": "ws-2",
        "name": "dev",
        "latest_build": {
            "status": "running",
            "job": {"status": "succeeded"},
            "resources": [
                {
                    "agents": [
                        {
                            "name": "main",
                            "status": "connected",
                            "apps": [{"slug": "code-server", "health": "initializing"}],
                        }
                    ]
                }
            ],
        },
    }
    status = CoderAdapter._to_status(workspace)
    assert status.phase == PHASE_RUNNING
    assert status.agent_ready is False

    workspace["latest_build"]["resources"][0]["agents"][0]["apps"][0]["health"] = "healthy"
    assert CoderAdapter._to_status(workspace).agent_ready is True


def test_get_workspace_ui_url_uses_access_url_owner_and_name() -> None:
    session = FakeSession(
        [("GET", "/workspaces/ws-1", FakeResponse(200, _RUNNING_WORKSPACE))]
    )
    url = _adapter(session).get_workspace_ui_url(workspace_id="ws-1")
    assert url == "https://coder.example.com/@alice/dev"


def test_build_workspace_ui_url() -> None:
    assert (
        CoderAdapter.build_workspace_ui_url(
            access_url="https://coder.example.com/",
            owner="jeremy",
            name="slides-quest",
        )
        == "https://coder.example.com/@jeremy/slides-quest"
    )


def test_build_app_url_lowercases_and_uses_delimiters() -> None:
    url = CoderAdapter.build_app_url(
        slug="code-server",
        agent="main",
        workspace="Dev",
        owner="Alice",
        wildcard_host="*.coder.example.com",
    )
    assert url == "https://code-server--main--dev--alice.coder.example.com/"


def _workspace(n: int, **extra: Any) -> dict:
    return {
        **_RUNNING_WORKSPACE,
        "id": f"ws-{n}",
        "name": f"dev-{n}",
        "owner_name": f"user-{n}",
        "template_name": "docker",
        "created_at": "2026-10-02T10:00:00Z",
        **extra,
    }


def test_list_all_environments_pages_through_every_owner() -> None:
    first = [_workspace(n) for n in range(100)]
    second = [
        _workspace(100),
        _workspace(101, latest_build={"transition": "delete", "status": "running"}),
    ]
    session = FakeSession(
        [
            ("GET", "/workspaces?limit=100&offset=0", FakeResponse(200, {"workspaces": first, "count": 102})),
            ("GET", "/workspaces?limit=100&offset=100", FakeResponse(200, {"workspaces": second, "count": 102})),
        ]
    )

    environments = _adapter(session).list_all_environments()

    # Mid-deletion workspaces are skipped, as in list_environments.
    assert len(environments) == 101
    assert environments[0].owner == "user-0"
    assert environments[0].template == "docker"
    assert environments[0].created_at == "2026-10-02T10:00:00Z"
    assert session.find("GET", "q=owner") is None


def test_status_carries_owner_and_template_when_known() -> None:
    session = FakeSession([("GET", "/workspaces/ws-7", FakeResponse(200, _workspace(7)))])

    status = _adapter(session).get_status(workspace_id="ws-7")

    assert (status.owner, status.template) == ("user-7", "docker")


# -- C14: the access token is never unscoped ------------------------------------------


def test_get_access_never_falls_back_to_an_unscoped_token() -> None:
    """A Coder that refuses the ``application_connect`` scope gets no token at
    all: a token in a URL must not open the Coder API as the user."""
    session = FakeSession(
        [
            (
                "POST",
                "/users/user-1/keys/tokens",
                FakeResponse(400, {"message": "bad scope"}, "bad scope"),
            ),
            ("GET", "/workspaces/ws-1", FakeResponse(200, _RUNNING_WORKSPACE)),
        ]
    )
    with pytest.raises(Exception):
        _adapter(session).get_access(
            workspace_id="ws-1", user_id="user-1", app_slug="code-server"
        )
    mints = [c for c in session.calls if c["method"] == "POST"]
    assert len(mints) == 1
    assert mints[0]["json"]["scope"] == "application_connect"


# -- Cn5: a principal's older account follows it to its new username -------------------


def test_a_principal_takes_its_older_account_under_its_new_username() -> None:
    """Usernames come from stable ids now: the account a principal made under a
    display name is renamed, not duplicated (Coder keys users by email)."""
    old = {"id": "user-1", "username": "alice", "email": "a@b.c", "roles": []}
    session = FakeSession(
        [
            ("GET", "/users/u-0123456789abcdef", FakeResponse(404, {}, "nf")),
            ("GET", "/organizations/default", FakeResponse(200, {"id": "org-1"})),
            (
                "POST",
                "/users",
                FakeResponse(400, {"message": "email already in use"}, "email already in use"),
            ),
            ("GET", "/users?q=", FakeResponse(200, {"users": [old]})),
            ("PUT", "/users/user-1/profile", FakeResponse(200, {**old, "username": "u-0123456789abcdef"})),
        ]
    )
    adapter = _adapter(session)
    assert (
        adapter.ensure_user(
            external_id="usr-a",
            email="a@b.c",
            username="u-0123456789abcdef",
            vouched_email=True,
        )
        == "user-1"
    )
    rename = session.find("PUT", "/users/user-1/profile")
    assert rename is not None and rename["json"]["username"] == "u-0123456789abcdef"
    assert adapter.find_user(external_id="usr-a") == "user-1"


@pytest.mark.parametrize(
    "found, vouched",
    [
        ({"id": "user-1", "email": "a@b.c", "roles": []}, False),
        ({"id": "user-1", "email": "a@b.c", "roles": [{"name": "owner"}]}, True),
    ],
)
def test_an_older_account_is_never_renamed_for_an_unvouched_caller_or_an_admin(
    found, vouched
) -> None:
    session = FakeSession(
        [
            ("GET", "/users/u-0123456789abcdef", FakeResponse(404, {}, "nf")),
            ("GET", "/organizations/default", FakeResponse(200, {"id": "org-1"})),
            ("POST", "/users", FakeResponse(409, {"message": "exists"}, "exists")),
            ("GET", "/users?q=", FakeResponse(200, {"users": [found]})),
        ]
    )
    with pytest.raises(AccessDeniedError):
        _adapter(session).ensure_user(
            external_id="usr-a",
            email="a@b.c",
            username="u-0123456789abcdef",
            vouched_email=vouched,
        )
    assert session.find("PUT", "/profile") is None


# -- Hn10: the admin token is renewed before it ends ----------------------------------


def test_the_admin_token_is_renewed_before_it_ends(monkeypatch) -> None:
    import datetime as dt

    now = dt.datetime(2026, 12, 1, tzinfo=dt.UTC)
    soon = (now + dt.timedelta(days=3)).isoformat()
    session = FakeSession(
        [
            ("GET", "/users/me/keys/abcdef1234", FakeResponse(200, {"expires_at": soon})),
            ("POST", "/users/me/keys/tokens", FakeResponse(201, {"key": "fresh-token"})),
            ("GET", "/workspaces/ws-1", FakeResponse(200, _RUNNING_WORKSPACE)),
        ]
    )
    adapter = CoderAdapter(
        access_url="https://coder.example.com",
        wildcard_access_url="*.coder.example.com",
        admin_token="abcdef1234-secret",
        session=session,
        admin_token_lifetime_seconds=30 * 86400,
        admin_token_renew_before_seconds=10 * 86400,
    )
    monkeypatch.setattr(adapter, "_utcnow", lambda: now)
    adapter.get_status(workspace_id="ws-1")
    mint = session.find("POST", "/users/me/keys/tokens")
    assert mint is not None
    assert mint["headers"]["Coder-Session-Token"] == "abcdef1234-secret"
    assert mint["json"]["lifetime"] == 30 * 86400 * 1_000_000_000
    assert "scope" not in mint["json"] or mint["json"]["scope"] == "all"
    # From then on, the new token.
    assert session.calls[-1]["headers"]["Coder-Session-Token"] == "fresh-token"


def test_an_admin_token_far_from_its_end_is_kept(monkeypatch) -> None:
    import datetime as dt

    now = dt.datetime(2026, 12, 1, tzinfo=dt.UTC)
    later = (now + dt.timedelta(days=25)).isoformat()
    session = FakeSession(
        [
            ("GET", "/users/me/keys/abcdef1234", FakeResponse(200, {"expires_at": later})),
            ("GET", "/workspaces/ws-1", FakeResponse(200, _RUNNING_WORKSPACE)),
        ]
    )
    adapter = CoderAdapter(
        access_url="https://coder.example.com",
        wildcard_access_url="*.coder.example.com",
        admin_token="abcdef1234-secret",
        session=session,
    )
    monkeypatch.setattr(adapter, "_utcnow", lambda: now)
    adapter.get_status(workspace_id="ws-1")
    adapter.get_status(workspace_id="ws-1")
    assert session.find("POST", "/keys/tokens") is None
    # Checked once, not on every request.
    assert len([c for c in session.calls if "/keys/abcdef1234" in c["url"]]) == 1
