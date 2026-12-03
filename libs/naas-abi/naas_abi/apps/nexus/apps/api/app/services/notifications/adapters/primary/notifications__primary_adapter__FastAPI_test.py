"""``/api/notifications``: 404 while not offered, the caller's own inbox, switches and
devices, decided by a real IAM (``api`` for the signed-in user, the service's own check)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import User, get_current_user_required
from naas_abi.apps.nexus.apps.api.app.core.database import get_db
from naas_abi.apps.nexus.apps.api.app.services.notifications import runtime
from naas_abi.apps.nexus.apps.api.app.services.notifications.adapters.primary import (
    notifications__primary_adapter__FastAPI as notifications,
)
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam.tests.authorization_contract import wire
from naas_abi_core.services.notification.adapters.secondary.NotificationEngineAdapters import (
    MemoryVapidKeyStore,
)
from naas_abi_core.services.notification.adapters.secondary.NotificationMemoryStore import (
    NotificationMemoryStore,
)
from naas_abi_core.services.notification.NotificationPorts import (
    MENTIONS,
    NEEDS_YOU,
    OpenGate,
    PushResult,
)
from naas_abi_core.services.notification.NotificationService import (
    TEST_LINK,
    NotificationService,
)
from naas_abi_core.services.notification.webpush import b64url_encode, generate_vapid_keys

ENDPOINT = "https://fcm.googleapis.com/fcm/send/abc"


class FakePush:
    def __init__(self) -> None:
        self.sent: list[str] = []

    def send(self, device, message, vapid, subject):
        self.sent.append(device.id)
        return PushResult("sent", 201)


class FakeDb:
    """``get_db``'s session, for the workspace names of the items' containers."""

    def __init__(self, names: dict[str, str]) -> None:
        self.names = names

    async def execute(self, statement):
        ids = statement.whereclause.right.value
        return SimpleNamespace(all=lambda: [(i, self.names[i]) for i in ids if i in self.names])


@pytest.fixture
def push() -> FakePush:
    return FakePush()


@pytest.fixture
def service(team, push) -> NotificationService:
    return wire(
        NotificationService(
            NotificationMemoryStore(),
            push_sender=push,
            gate=OpenGate(),
            vapid_store=MemoryVapidKeyStore(),
            push_runner=lambda work: work(),
        ),
        team.iam,
    )


@pytest.fixture
def offer(monkeypatch) -> dict[str, bool]:
    """Whether the platform offers notifications: on unless a test turns it off."""
    state = {"on": True}
    monkeypatch.setattr(runtime, "offered", lambda: state["on"])
    return state


@pytest.fixture
def signed_in() -> dict[str, str]:
    return {"user": "member"}


@pytest.fixture
def client(service, offer, signed_in) -> Iterator[TestClient]:
    app = FastAPI()
    app.include_router(notifications.router, prefix="/api/notifications")
    app.state.notification = service
    app.dependency_overrides[get_current_user_required] = lambda: User.model_construct(
        id=signed_in["user"], email=f"{signed_in['user']}@example.com", name=signed_in["user"]
    )
    app.dependency_overrides[get_db] = lambda: FakeDb({"ws-1": "Research"})
    with TestClient(app) as test_client:
        yield test_client


def wait_for(service, recipients=("member",), key="approve-1", **values) -> list[str]:
    """A wait from a producer (the engine, as core services call)."""
    with as_service_account("engine"):
        return service.notify(
            list(recipients),
            values.pop("category", NEEDS_YOU),
            key,
            values.pop("title", "Approve the plan"),
            values.pop("body", "The agent waits for your answer."),
            values.pop("link", "/workspace/ws-1/chat"),
            **values,
        )


def browser_keys() -> dict[str, str]:
    return {"p256dh": generate_vapid_keys().public_key, "auth": b64url_encode(b"0123456789abcdef")}


# -- the feature ------------------------------------------------------------------------------

ROUTES = [
    ("GET", "/api/notifications/counts", None),
    ("GET", "/api/notifications?list=recent", None),
    ("POST", "/api/notifications/read", {"all": True}),
    ("POST", "/api/notifications/abc/close", None),
    ("POST", "/api/notifications/test", None),
    ("GET", "/api/notifications/preferences", None),
    ("PUT", "/api/notifications/preferences", {"categories": {}}),
    ("GET", "/api/notifications/vapid-public-key", None),
    ("GET", "/api/notifications/devices", None),
    ("POST", "/api/notifications/devices", {"endpoint": ENDPOINT, "keys": browser_keys()}),
    ("DELETE", "/api/notifications/devices/abc", None),
]


@pytest.mark.parametrize(("method", "path", "body"), ROUTES)
def test_no_route_answers_while_the_platform_does_not_offer_notifications(
    client, offer, method, path, body
) -> None:
    offer["on"] = False
    assert client.request(method, path, json=body).status_code == 404


def test_a_bad_body_still_answers_404_while_not_offered(client, offer) -> None:
    offer["on"] = False
    response = client.put("/api/notifications/preferences", json={"categories": "nope"})
    assert response.status_code == 404


def test_every_route_declares_a_notification_action() -> None:
    from fastapi.routing import APIRoute
    from naas_abi.apps.nexus.apps.api.app.services.iam.guards import Declared

    for route in notifications.router.routes:
        assert isinstance(route, APIRoute)
        declared = [
            d.dependency
            for d in route.dependencies
            if isinstance(getattr(d, "dependency", None), Declared)
        ]
        assert [d.action.split(":")[0] for d in declared] == ["notification"], route.path


# -- the inbox --------------------------------------------------------------------------------


def test_the_inbox_lists_the_callers_waits_first_with_the_workspace_name(client, service) -> None:
    wait_for(service, container="abi:nexus:organization/org-1/nexus:workspace/ws-1")
    wait_for(service, key="mention-1", category=MENTIONS, title="Ana mentioned you")

    counts = client.get("/api/notifications/counts").json()
    assert counts == {"open_waits": 1, "unread": 2}

    needs_you = client.get("/api/notifications").json()
    assert [i["title"] for i in needs_you["items"]] == ["Approve the plan"]
    item = needs_you["items"][0]
    assert item["workspace_id"] == "ws-1"
    assert item["workspace_name"] == "Research"
    assert item["open"] and item["unread"] and not item["closable"]
    assert needs_you["cursor"] is None

    recent = client.get("/api/notifications", params={"list": "recent"}).json()
    assert [i["title"] for i in recent["items"]] == ["Ana mentioned you"]
    assert recent["items"][0]["workspace_id"] is None


def test_mark_read_by_id_and_all(client, service) -> None:
    first = wait_for(service)[0]
    wait_for(service, key="mention-1", category=MENTIONS)

    answer = client.post("/api/notifications/read", json={"ids": [first]}).json()
    assert answer == {"changed": 1, "counts": {"open_waits": 1, "unread": 1}}
    answer = client.post("/api/notifications/read", json={"all": True}).json()
    assert answer == {"changed": 1, "counts": {"open_waits": 1, "unread": 0}}
    assert client.post("/api/notifications/read", json={}).status_code == 400


def test_the_test_wait_is_closable_and_close_removes_it(client) -> None:
    item = client.post("/api/notifications/test").json()
    assert item["category"] == "needs_you"
    assert item["closable"] and item["open"]
    assert item["link"] == TEST_LINK
    assert client.get("/api/notifications/counts").json()["open_waits"] == 1

    closed = client.post(f"/api/notifications/{item['id']}/close").json()
    assert not closed["open"] and not closed["closable"]
    assert client.get("/api/notifications/counts").json()["open_waits"] == 0
    assert client.get("/api/notifications").json()["items"] == []
    # Closed: not closable again.
    assert client.post(f"/api/notifications/{item['id']}/close").status_code == 409


def test_a_wait_its_producer_did_not_mark_closable_cannot_be_closed(client, service) -> None:
    item = wait_for(service)[0]
    assert client.post(f"/api/notifications/{item}/close").status_code == 409


# -- one user, not another --------------------------------------------------------------------


def test_one_user_cannot_read_or_change_another_users_items(client, service, signed_in) -> None:
    theirs = wait_for(service, recipients=("member",), closable_by_recipient=True)[0]

    signed_in["user"] = "stranger"
    assert client.get("/api/notifications/counts").json() == {"open_waits": 0, "unread": 0}
    assert client.get("/api/notifications").json()["items"] == []
    assert client.post(f"/api/notifications/{theirs}/close").status_code == 404
    assert client.post("/api/notifications/read", json={"ids": [theirs]}).json()["changed"] == 0

    signed_in["user"] = "member"
    item = client.get("/api/notifications").json()["items"][0]
    assert item["id"] == theirs and item["open"] and item["unread"]


def test_one_user_cannot_see_or_remove_another_users_devices(client, signed_in) -> None:
    added = client.post(
        "/api/notifications/devices",
        json={"endpoint": ENDPOINT, "keys": browser_keys(), "label": "Laptop"},
    ).json()

    signed_in["user"] = "stranger"
    assert client.get("/api/notifications/devices").json() == {"devices": []}
    assert client.delete(f"/api/notifications/devices/{added['id']}").status_code == 404

    signed_in["user"] = "member"
    assert [d["id"] for d in client.get("/api/notifications/devices").json()["devices"]] == [
        added["id"]
    ]


def test_a_user_cannot_notify_through_the_service(client, service, team) -> None:
    """The routes have no notify; the service itself refuses a user who tries."""
    from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
    from naas_abi_core.engine.call_context import use_call_context
    from naas_abi_core.services.iam.IAMPorts import IAMNotFoundError, PermissionDeniedError

    refused = (PermissionDeniedError, IAMNotFoundError)
    with use_call_context(NexusIam.context("member")), pytest.raises(refused):
        service.notify(["stranger"], NEEDS_YOU, "k", "t", "", "/x")


# -- switches ---------------------------------------------------------------------------------


def test_a_new_user_has_the_default_switches(client) -> None:
    categories = client.get("/api/notifications/preferences").json()["categories"]
    assert [(c["id"], c["label"], c["wait"], c["email"], c["push"]) for c in categories] == [
        ("needs_you", "Needs you", True, True, True),
        ("agent_finished", "Agent finished", False, False, True),
        ("mentions", "Mentions", False, True, True),
        ("security", "Security alerts", False, True, True),
    ]


def test_the_switches_round_trip_and_stay_the_users_own(client, signed_in) -> None:
    saved = client.put(
        "/api/notifications/preferences",
        json={"categories": {"mentions": {"email": False, "push": False}}},
    ).json()["categories"]
    mentions = next(c for c in saved if c["id"] == "mentions")
    assert (mentions["email"], mentions["push"]) == (False, False)
    again = client.get("/api/notifications/preferences").json()["categories"]
    assert again == saved

    signed_in["user"] = "stranger"
    theirs = client.get("/api/notifications/preferences").json()["categories"]
    assert next(c for c in theirs if c["id"] == "mentions")["email"] is True


def test_an_unknown_category_is_refused(client) -> None:
    response = client.put(
        "/api/notifications/preferences",
        json={"categories": {"weekly_digest": {"email": True, "push": True}}},
    )
    assert response.status_code == 400


# -- push devices -----------------------------------------------------------------------------


def test_add_list_and_remove_a_device(client, service, push) -> None:
    key = client.get("/api/notifications/vapid-public-key").json()["key"]
    assert key

    added = client.post(
        "/api/notifications/devices",
        json={"endpoint": ENDPOINT, "keys": browser_keys(), "label": "Chrome on macOS"},
    ).json()
    assert added["label"] == "Chrome on macOS"
    assert added["current"] and not added["stale"]
    assert added["last_success_at"] is None

    listed = client.get("/api/notifications/devices", params={"endpoint": ENDPOINT}).json()
    assert [(d["id"], d["current"]) for d in listed["devices"]] == [(added["id"], True)]
    other = client.get("/api/notifications/devices").json()["devices"]
    assert other[0]["current"] is False
    assert "endpoint" not in other[0] and "p256dh" not in other[0]

    # The test wait is pushed to it.
    client.post("/api/notifications/test")
    assert push.sent == [added["id"]]
    assert client.get("/api/notifications/devices").json()["devices"][0]["last_success_at"]

    assert client.delete(f"/api/notifications/devices/{added['id']}").status_code == 204
    assert client.get("/api/notifications/devices").json() == {"devices": []}
    assert client.delete(f"/api/notifications/devices/{added['id']}").status_code == 404


def test_a_device_of_an_unknown_push_host_is_refused(client) -> None:
    response = client.post(
        "/api/notifications/devices",
        json={"endpoint": "https://push.example.org/x", "keys": browser_keys()},
    )
    assert response.status_code == 400


def test_a_device_subscribed_with_an_older_key_is_stale(client, service) -> None:
    added = client.post(
        "/api/notifications/devices", json={"endpoint": ENDPOINT, "keys": browser_keys()}
    ).json()
    assert added["stale"] is False
    # A new VAPID key (another engine's first start, or a key made again).
    service._vapid_store.set(generate_vapid_keys().private_key)
    service._vapid_keys = None
    assert client.get("/api/notifications/devices").json()["devices"][0]["stale"] is True


def test_dates_are_iso(client) -> None:
    item = client.post("/api/notifications/test").json()
    assert datetime.fromisoformat(item["created_at"]).tzinfo is not None
    assert datetime.fromisoformat(item["created_at"]) <= datetime.now(UTC)


def test_a_device_with_no_known_key_is_stale_and_gets_no_push(client, service, push) -> None:
    """One rule in the device list and in the service: a device it does not push to
    shows as stale."""
    from dataclasses import replace

    added = client.post(
        "/api/notifications/devices", json={"endpoint": ENDPOINT, "keys": browser_keys()}
    ).json()
    store = service.adapter
    [device] = store.list_devices("member")
    store.update_device(replace(device, application_server_key=""))
    assert client.get("/api/notifications/devices").json()["devices"][0]["stale"] is True
    client.post("/api/notifications/test")
    assert push.sent == []
    assert added["id"] == device.id


def test_a_conflict_after_each_try_is_409_with_retry_after(client, service, monkeypatch) -> None:
    from naas_abi_core.services.notification.NotificationPorts import StoreConflict

    def conflict() -> None:
        raise StoreConflict("item")

    monkeypatch.setattr(service, "send_test", conflict)
    response = client.post("/api/notifications/test")
    assert response.status_code == 409
    assert response.headers["retry-after"] == "1"


# -- sign-out ---------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_sign_out_removes_only_the_signing_out_users_device(
    client, service, signed_in, offer
) -> None:
    """The logout request names this browser's push endpoint; the server forgets the
    device of the person signing out, not another person's device on that endpoint."""
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(notification=service)))
    client.post("/api/notifications/devices", json={"endpoint": ENDPOINT, "keys": browser_keys()})
    signed_in["user"] = "other"
    client.post("/api/notifications/devices", json={"endpoint": ENDPOINT, "keys": browser_keys()})

    assert await runtime.release_device_at_sign_out(request, "member", ENDPOINT) is True
    assert service.adapter.list_devices("member") == []
    assert len(service.adapter.list_devices("other")) == 1
    # Again, a bad endpoint, or the feature off: nothing, and no error.
    assert await runtime.release_device_at_sign_out(request, "member", ENDPOINT) is False
    assert await runtime.release_device_at_sign_out(request, "other", 42) is False
    offer["on"] = False
    assert await runtime.release_device_at_sign_out(request, "other", ENDPOINT) is False
    assert len(service.adapter.list_devices("other")) == 1
