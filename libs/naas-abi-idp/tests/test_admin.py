import pytest
from starlette.testclient import TestClient

from naas_abi_idp.admin import AdminAPI


class AsCaller:
    """The scope the app host builds: the user and the actor are the ones
    discovery verified."""

    def __init__(self, app, user_id="", name="api", kind="service_account"):
        self.app, self.user_id, self.name, self.kind = app, user_id, name, kind

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            scope["abi"] = {
                "user_id": self.user_id,
                "principal": {"id": self.name, "kind": self.kind, "name": self.name},
            }
        await self.app(scope, receive, send)


@pytest.fixture
def admin(service):
    return TestClient(AsCaller(AdminAPI(service).app()))


@pytest.mark.parametrize("name", ["api", "engine"])
def test_the_engines_own_accounts_may_administer(service, name):
    caller = TestClient(AsCaller(AdminAPI(service).app(), name=name))
    assert caller.get("/users").status_code == 200


@pytest.mark.parametrize(
    "who",
    [
        # A module's account that holds a workspace role (so discovery's OpenApp
        # allows it), a CI account, a user, and a request that names no one.
        {"name": "module/acme/people"},
        {"name": "ci/nightly"},
        {"name": "usr_01", "kind": "user"},
        {"name": "api", "kind": "user"},
        {"name": "", "kind": "anonymous"},
    ],
)
def test_no_other_caller_administers_whatever_discovery_allowed(service, who):
    caller = TestClient(AsCaller(AdminAPI(service).app(), **who))
    for method, path in (
        ("get", "/users"),
        ("post", "/users"),
        ("patch", "/users/u_x"),
        ("get", "/groups"),
        ("post", "/keys/rotate"),
    ):
        assert getattr(caller, method)(path).status_code == 403, (who, path)


def test_a_call_without_a_verified_principal_is_refused(service):
    class Bare:
        def __init__(self, app):
            self.app = app

        async def __call__(self, scope, receive, send):
            if scope["type"] == "http":
                scope["abi"] = {"user_id": ""}
            await self.app(scope, receive, send)

    assert TestClient(Bare(AdminAPI(service).app())).get("/users").status_code == 403


def test_users_are_created_listed_and_disabled(admin, service):
    created = admin.post("/users", json={"email": "Bob@Example.com", "name": "Bob B"})
    assert created.status_code == 201
    user = created.json()
    assert user["email"] == "bob@example.com" and user["disabled"] is False
    assert "password_hash" not in user
    assert admin.post("/users", json={"email": "bob@example.com"}).status_code == 409
    assert admin.post("/users", json={"email": "nope"}).status_code == 400
    assert admin.post("/users", json={}).status_code == 400

    listed = admin.get("/users").json()
    assert [u["email"] for u in listed["users"]] == ["bob@example.com"]
    assert (
        admin.get("/users/by-email", params={"email": "BOB@example.com"}).json()["id"]
        == user["id"]
    )
    assert (
        admin.get("/users/by-email", params={"email": "x@example.com"}).status_code
        == 404
    )
    assert admin.get(f"/users/{user['id']}").json()["name"] == "Bob B"

    off = admin.post(f"/users/{user['id']}/disable").json()
    assert off["disabled"] is True
    assert service.request_code("bob@example.com", None) is False
    assert admin.post(f"/users/{user['id']}/enable").json()["disabled"] is False
    assert admin.get("/users/u_missing").status_code == 404


def test_a_user_is_deleted(admin, service):
    user = admin.post("/users", json={"email": "bob@example.com"}).json()
    cookie, _ = service.create_session(service.get_user(user["id"]), ["otp"])
    assert admin.delete(f"/users/{user['id']}").status_code == 204
    assert service.get_session(cookie) is None
    assert admin.get(f"/users/{user['id']}").status_code == 404
    assert admin.delete(f"/users/{user['id']}").status_code == 404


def test_users_page(admin):
    for i in range(5):
        admin.post("/users", json={"email": f"u{i}@example.com"})
    first = admin.get("/users", params={"limit": 2}).json()
    assert len(first["users"]) == 2 and first["next"]
    second = admin.get("/users", params={"limit": 10, "after": first["next"]}).json()
    assert len(second["users"]) == 3 and second["next"] is None
    assert admin.get("/users", params={"limit": "x"}).status_code == 400


def test_groups_and_members(admin):
    group = admin.post(
        "/groups", json={"name": "Data readers", "description": "d"}
    ).json()
    assert admin.post("/groups", json={"name": "Data readers"}).status_code == 409
    assert admin.post("/groups", json={"name": "!!"}).status_code == 400
    user = admin.post(
        "/users", json={"email": "bob@example.com", "groups": ["Data readers"]}
    ).json()
    assert user["groups"] == [group["id"]]
    assert [g["name"] for g in admin.get("/groups").json()["groups"]] == [
        "Data readers"
    ]
    user = admin.delete(f"/groups/{group['id']}/members/{user['id']}").json()
    assert user["groups"] == []
    user = admin.put(f"/groups/Data readers/members/{user['id']}").json()
    assert user["groups"] == [group["id"]]
    assert admin.delete(f"/groups/{group['id']}").json() == {"deleted": True}
    assert admin.get(f"/users/{user['id']}").json()["groups"] == []
    assert admin.delete("/groups/nope").status_code == 404


def test_a_client_secret_is_shown_once(admin, service):
    created = admin.post(
        "/clients",
        json={"name": "ci", "scopes": ["jobs"], "grant_types": ["client_credentials"]},
    )
    assert created.status_code == 201
    body = created.json()
    assert body["client_secret"] and body["confidential"] is True
    listed = admin.get("/clients").json()["clients"]
    assert all("client_secret" not in c and "secret_hash" not in c for c in listed)
    assert (
        admin.post(f"/clients/{body['client_id']}/disable").json()["disabled"] is True
    )
    assert (
        admin.post("/clients", json={"name": "x", "grant_types": ["bogus"]}).status_code
        == 400
    )


def test_the_signing_key_rotates(admin, service):
    before = service.keys.active().kid
    rotated = admin.post("/keys/rotate").json()["kid"]
    assert rotated != before and service.keys.active().kid == rotated


def test_a_call_for_a_signed_in_user_is_refused(service):
    for_user = TestClient(AsCaller(AdminAPI(service).app(), user_id="usr_someone"))
    assert for_user.get("/users").status_code == 403
    assert for_user.post("/users", json={"email": "a@example.com"}).status_code == 403
    assert service.find_user("a@example.com") is None


def test_bad_bodies(admin):
    assert admin.post("/users", content="not json").status_code == 400
    assert admin.post("/users", content="[1]").status_code == 400
    assert admin.post("/users", content=b"x" * 70000).status_code == 400


@pytest.mark.parametrize(
    "method, path, body",
    [
        ("post", "/users", {"email": 5}),
        ("post", "/users", {"email": ["a@example.com"]}),
        ("post", "/users", {"email": "a@example.com", "name": 5}),
        ("post", "/users", {"email": "a@example.com", "name": {"x": 1}}),
        ("post", "/users", {"email": "a@example.com", "password": 12345678901}),
        ("post", "/users", {"email": "a@example.com", "groups": "admins"}),
        ("post", "/users", {"email": "a@example.com", "groups": [1]}),
        ("post", "/groups", {"name": 5}),
        ("post", "/groups", {"name": "ok", "description": 5}),
        ("post", "/clients", {"name": 5}),
        ("post", "/clients", {"name": "ci", "confidential": "yes"}),
        ("post", "/clients", {"name": "ci", "grant_types": "client_credentials"}),
        ("post", "/clients", {"name": "ci", "scopes": [1]}),
        (
            "post",
            "/clients",
            {
                "name": "ci",
                "redirect_uris": [None],
                "grant_types": ["authorization_code"],
            },
        ),
    ],
)
def test_a_field_of_the_wrong_type_is_a_400_never_a_500(admin, method, path, body):
    response = getattr(admin, method)(path, json=body)
    assert response.status_code == 400, response.text
    assert response.json()["error"] == "invalid_argument"


@pytest.mark.parametrize("field", ["name", "email", "password"])
@pytest.mark.parametrize("value", [5, True, ["x"], {"x": 1}])
def test_updating_a_user_with_a_wrong_type_is_a_400(admin, field, value):
    user = admin.post("/users", json={"email": "bob@example.com"}).json()
    response = admin.patch(f"/users/{user['id']}", json={field: value})
    assert response.status_code == 400, response.text
    assert response.json()["error"] == "invalid_argument"


def test_a_password_change_through_the_admin_api_ends_the_users_sessions(
    admin, service
):
    user = admin.post("/users", json={"email": "bob@example.com"}).json()
    cookie, _ = service.create_session(service.get_user(user["id"]), ["otp"])
    assert admin.patch(f"/users/{user['id']}", json={"name": "Bob"}).status_code == 200
    assert service.get_session(cookie) is not None
    assert (
        admin.patch(
            f"/users/{user['id']}", json={"password": "a long new password"}
        ).status_code
        == 200
    )
    assert service.get_session(cookie) is None


def test_an_admin_lists_and_ends_a_users_sessions(admin, service):
    user = service.create_user("alice@example.com")
    first, _ = service.create_session(user, ["otp"])
    second, _ = service.create_session(user, ["otp"])
    listed = admin.get(f"/users/{user.id}/sessions")
    assert listed.status_code == 200
    sessions = listed.json()["sessions"]
    assert len(sessions) == 2 and "user_id" not in sessions[0]
    one = sessions[0]["id"]
    assert admin.delete(f"/users/{user.id}/sessions/{one}").status_code == 204
    assert len(admin.get(f"/users/{user.id}/sessions").json()["sessions"]) == 1
    assert admin.delete(f"/users/{user.id}/sessions").status_code == 204
    assert service.get_session(first) is None and service.get_session(second) is None
    assert admin.get("/users/u_missing/sessions").status_code == 404


def test_a_client_is_created_with_post_logout_uris(admin):
    created = admin.post(
        "/clients",
        json={
            "name": "app",
            "redirect_uris": ["https://app.example/cb"],
            "post_logout_redirect_uris": ["https://app.example/bye"],
            "grant_types": ["authorization_code"],
            "confidential": False,
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["post_logout_redirect_uris"] == ["https://app.example/bye"]
