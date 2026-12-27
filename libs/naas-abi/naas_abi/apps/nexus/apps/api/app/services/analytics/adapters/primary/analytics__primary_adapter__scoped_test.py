"""Platform, organization and workspace analytics: who reads them, and what their scope holds.

A real IAM (``team``: ``ws-1`` of ``org-1`` with an owner, an admin, a member and a
viewer, and ``stranger``) decides; the figures are read from SQLite rollups.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.core.database import get_db
from naas_abi.apps.nexus.apps.api.app.models import (
    ConversationModel,
    MessageModel,
    OrganizationModel,
    UserModel,
    WorkspaceModel,
)
from naas_abi.apps.nexus.apps.api.app.services.analytics.adapters.primary import (
    analytics__primary_adapter__scoped as scoped,
)
from naas_abi.apps.nexus.apps.api.app.services.analytics.adapters.secondary.analytics__secondary_adapter__activity import (  # noqa: E501
    ActivitySecondaryAdapterPostgres,
)
from naas_abi.apps.nexus.apps.api.app.services.analytics.adapters.secondary.analytics__secondary_adapter__postgres import (  # noqa: E501
    AnalyticsSecondaryAdapterPostgresEvents,
)
from naas_abi.apps.nexus.apps.api.app.services.analytics.port import RecordedEvent
from naas_abi.apps.nexus.apps.api.app.services.analytics.scoped_service import (
    ScopedAnalyticsService,
)
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.chat.adapters.secondary.postgres import (
    ChatSecondaryAdapterPostgres,
)
from naas_abi.apps.nexus.apps.api.app.services.event_log.normalize import (
    TRACKER_TYPE,
    NormalizedEvent,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.names import nexus_resource
from naas_abi.apps.nexus.apps.api.app.services.registry import get_service_registry

NOW = datetime(2026, 11, 19, 10, 30, tzinfo=UTC)
T0 = datetime(2026, 11, 19, 9, 0)
USERS = ("owner", "admin", "member", "viewer", "stranger", "outsider")
PLATFORM = "/api/admin/analytics"
ORG = "/api/organizations/org-1/analytics"
WS = "/api/workspaces/ws-1/analytics"


@pytest.fixture(autouse=True)
def fresh_members():
    """Each test's IAM is its own: forget the members another test's resolved."""
    scoped._members_cache.clear()
    yield
    scoped._members_cache.clear()


@pytest_asyncio.fixture
async def world(team, nexus_db):
    """``org-1`` (Europe/Paris) holds ``ws-1`` and ``ws-2``; ``outsider`` is a member of
    ``ws-9`` in ``org-2`` only. Everyone was active this morning."""
    team.workspace("org-1", "ws-2")
    team.grant("member", "member", team.workspace("org-1", "ws-2"))
    team.grant("outsider", "member", team.workspace("org-2", "ws-9"))
    team.grant("outsider", "member", team.org("org-2"))
    async with nexus_db() as db:
        for uid in USERS:
            db.add(UserModel(id=uid, email=f"{uid}@example.com", name=uid))
        db.add(
            OrganizationModel(
                id="org-1", name="One", slug="one", owner_id="owner", timezone="Europe/Paris"
            )
        )
        db.add(OrganizationModel(id="org-2", name="Two", slug="two", owner_id="outsider"))
        for wid, org in (("ws-1", "org-1"), ("ws-2", "org-1"), ("ws-9", "org-2")):
            db.add(
                WorkspaceModel(
                    id=wid, name=f"Space {wid}", slug=wid, owner_id="owner", organization_id=org
                )
            )
        await db.flush()
        events = [
            ("e-member", "member", "ws-1", "s-m", "/workspace/ws-1/home"),
            ("e-member-2", "member", "ws-2", "s-m", "/workspace/ws-2/home"),
            ("e-viewer", "viewer", "ws-1", "s-v", "/workspace/ws-1/chat/conv-1"),
            # In ws-1 but no member of org-1: a platform admin passing through.
            ("e-stranger", "stranger", "ws-1", "s-s", "/workspace/ws-1/home"),
            ("e-outsider", "outsider", "ws-9", "s-o", "/workspace/ws-9/home"),
        ]
        await AnalyticsSecondaryAdapterPostgresEvents(db).apply_events(
            [
                RecordedEvent(
                    event_id=eid,
                    timestamp=T0,
                    session_id=sid,
                    event_name="page_viewed",
                    user_id=uid,
                    workspace_id=ws,
                    page_path=path,
                    page_title="Home",
                    payload={
                        "event_id": eid,
                        "timestamp": T0.isoformat() + "Z",
                        "session_id": sid,
                        "event_name": "page_viewed",
                        "user_id": uid,
                        "workspace_id": ws,
                        "page_path": path,
                    },
                )
                for eid, uid, ws, sid, path in events
            ],
            not_before=datetime(2026, 1, 1),
        )
        db.add(
            ConversationModel(
                id="conv-1",
                workspace_id="ws-1",
                user_id="viewer",
                title="Plans",
                agent="aia",
                created_at=T0,
                updated_at=T0,
            )
        )
        db.add(
            ConversationModel(
                id="conv-9",
                workspace_id="ws-9",
                user_id="outsider",
                title="Secret",
                agent="aia",
                created_at=T0,
                updated_at=T0,
            )
        )
        await db.flush()
        db.add(
            MessageModel(
                id="m-1", conversation_id="conv-1", role="user", content="hello", created_at=T0
            )
        )
        db.add(
            MessageModel(
                id="m-2",
                conversation_id="conv-1",
                role="assistant",
                content="hi",
                feedback="like",
                created_at=T0,
            )
        )
        db.add(
            MessageModel(
                id="m-9", conversation_id="conv-9", role="user", content="secret", created_at=T0
            )
        )
        await db.commit()
    return team


def _client(nexus_db, user: str) -> TestClient:
    app = FastAPI()
    app.include_router(scoped.platform_router, prefix="/api/admin")
    app.include_router(scoped.organization_router, prefix="/api/organizations")
    app.include_router(scoped.workspace_router, prefix="/api/workspaces")

    async def db() -> AsyncIterator:
        async with nexus_db() as session:
            yield session

    def service(queries=scoped.Depends(scoped.get_analytics_queries)) -> ScopedAnalyticsService:
        return ScopedAnalyticsService(queries, now=lambda: NOW)

    async def registry(session=scoped.Depends(get_db)):
        return SimpleNamespace(chat=SimpleNamespace(adapter=ChatSecondaryAdapterPostgres(session)))

    app.dependency_overrides[get_db] = db
    app.dependency_overrides[get_current_user_required] = lambda: SimpleNamespace(
        id=user, email=f"{user}@example.com"
    )
    app.dependency_overrides[scoped.get_scoped_analytics] = service
    app.dependency_overrides[get_service_registry] = registry
    return TestClient(app)


READS = (
    "overview",
    "users",
    "users/member",
    "sessions",
    "pages",
    "events",
    "chats",
    "chat-analytics",
)


@pytest.mark.parametrize("user", ["member", "viewer", "stranger", "outsider"])
def test_only_admins_read_an_organization_s_analytics(world, nexus_db, user: str) -> None:
    client = _client(nexus_db, user)
    for path in (*READS, "workspaces"):
        assert client.get(f"{ORG}/{path}").status_code == 403, path
    for path in READS:
        assert client.get(f"{WS}/{path}").status_code == 403, path
    access = client.get(f"{ORG}/access")
    assert access.status_code == 200
    assert access.json() == {
        "can_read": False,
        "can_read_conversations": False,
        "can_include_admins": False,
        "timezone": "UTC",
    }


@pytest.mark.parametrize("user", ["owner", "admin"])
def test_owners_and_admins_read_both_scopes(world, nexus_db, user: str) -> None:
    client = _client(nexus_db, user)
    for path in (*READS, "workspaces"):
        assert client.get(f"{ORG}/{path}").status_code == 200, path
    for path in READS:
        assert client.get(f"{WS}/{path}").status_code == 200, path
    assert client.get(f"{ORG}/access").json() == {
        "can_read": True,
        "can_read_conversations": False,
        "can_include_admins": False,
        "timezone": "Europe/Paris",
    }
    assert client.get(f"{WS}/access").json()["can_read"] is True


def test_the_organization_counts_its_members_in_its_workspaces_only(world, nexus_db) -> None:
    client = _client(nexus_db, "admin")
    overview = client.get(f"{ORG}/overview", params={"period": "today"}).json()
    assert overview["kpi"]["active_users"] == 2  # member, viewer: not stranger nor outsider
    assert overview["kpi"]["workspaces_used"] == 2
    assert overview["period"]["timezone"] == "Europe/Paris"
    assert overview["period"]["granularity"] == "hour"
    assert overview["period"]["date_start"] == "2026-11-19T00:00:00+01:00"
    assert overview["active_users_over_time"][10] == {"date": "2026-11-19T10", "value": 2}

    users = client.get(f"{ORG}/users").json()
    assert {u["user_id"] for u in users["users"]} == {"member", "viewer"}
    directory = {d["user_id"]: d for d in users["directory"]}
    assert set(directory) == {"owner", "admin", "member", "viewer"}
    assert directory["member"]["user_email"] == "member@example.com"
    assert sorted(directory["member"]["workspace_ids"]) == ["ws-1", "ws-2"]
    assert sorted(directory["owner"]["workspace_ids"]) == ["ws-1", "ws-2"]

    workspaces = client.get(f"{ORG}/workspaces").json()
    assert {w["workspace_id"] for w in workspaces["directory"]} == {"ws-1", "ws-2"}
    assert {w["workspace_id"] for w in workspaces["workspaces"]} == {"ws-1", "ws-2"}

    events = client.get(f"{ORG}/events").json()["events"]
    assert {e["user_id"] for e in events} == {"member", "viewer"}
    assert {e["user_email"] for e in events} == {"member@example.com", "viewer@example.com"}


@pytest.mark.asyncio
async def test_someone_with_a_workspace_role_only_counts_in_the_organization(
    team, world, nexus_db
) -> None:
    """Added to a workspace, a person gets no organization role (epic #1566), and is
    still one of the organization's people: its directory, and so its analytics."""
    team.grant("guest", "member", team.workspace("org-1", "ws-2"))
    async with nexus_db() as db:
        db.add(UserModel(id="guest", email="guest@example.com", name="guest"))
        await db.flush()
        await AnalyticsSecondaryAdapterPostgresEvents(db).apply_events(
            [
                RecordedEvent(
                    event_id="e-guest",
                    timestamp=T0,
                    session_id="s-g",
                    event_name="page_viewed",
                    user_id="guest",
                    workspace_id="ws-2",
                    page_path="/workspace/ws-2/home",
                    page_title="Home",
                    payload={"event_id": "e-guest", "user_id": "guest", "workspace_id": "ws-2"},
                )
            ],
            not_before=datetime(2026, 1, 1),
        )
        await db.commit()

    client = _client(nexus_db, "admin")
    users = client.get(f"{ORG}/users").json()
    assert {u["user_id"] for u in users["users"]} == {"member", "viewer", "guest"}
    directory = {d["user_id"]: d for d in users["directory"]}
    assert directory["guest"]["workspace_ids"] == ["ws-2"]
    overview = client.get(f"{ORG}/overview", params={"period": "today"}).json()
    assert overview["kpi"]["active_users"] == 3
    # Their figures are read in the workspace they hold a role in, and nowhere else.
    assert client.get(f"{ORG}/users/guest").status_code == 200
    assert client.get(f"{WS}/users/guest").status_code == 404


def test_the_workspace_counts_that_workspace_only(world, nexus_db) -> None:
    client = _client(nexus_db, "admin")
    overview = client.get(f"{WS}/overview").json()
    assert overview["kpi"]["active_users"] == 2
    assert overview["kpi"]["workspaces_used"] == 1
    pages = client.get(f"{WS}/pages").json()["pages"]
    assert "/workspace/ws-2/home" not in {p["page_path"] for p in pages}
    sessions = client.get(f"{WS}/sessions").json()["sessions"]
    assert {s["user_id"] for s in sessions} == {"member", "viewer"}
    assert client.get(f"{WS}/workspaces").status_code in (404, 405)


def test_filters_outside_the_scope_are_not_found(world, nexus_db) -> None:
    client = _client(nexus_db, "admin")
    assert client.get(f"{ORG}/overview", params={"workspace_id": "ws-9"}).status_code == 404
    assert client.get(f"{ORG}/overview", params={"user_id": "outsider"}).status_code == 404
    assert client.get(f"{ORG}/users/stranger").status_code == 404
    assert client.get(f"{WS}/users/outsider").status_code == 404
    assert client.get(f"{ORG}/chats/conv-9").status_code == 404
    assert client.get(f"{ORG}/chats/conv-9/export").status_code == 404
    assert client.get(f"{ORG}/overview", params={"period": "last_7_days"}).status_code == 422

    narrowed = client.get(f"{ORG}/overview", params={"workspace_id": "ws-2"}).json()
    assert narrowed["kpi"]["active_users"] == 1
    member = client.get(f"{ORG}/users/member").json()
    assert member["user_email"] == "member@example.com"
    assert member["total_page_views"] == 2
    assert {w["id"] for w in member["workspaces_used"]} == {"ws-1", "ws-2"}


def test_the_not_found_detail_names_what_is_out_of_scope(world, nexus_db) -> None:
    client = _client(nexus_db, "admin")
    response = client.get(f"{ORG}/overview", params={"user_id": "user-of-workspace-9"})
    assert (response.status_code, response.json()["detail"]) == (404, "User not found")
    response = client.get(f"{ORG}/overview", params={"workspace_id": "ws-9"})
    assert (response.status_code, response.json()["detail"]) == (404, "Workspace not found")


@pytest.mark.asyncio
async def test_concurrent_cold_requests_resolve_the_members_once(monkeypatch) -> None:
    """A settings page asks for several figures at once: one IAM pass serves them."""
    import asyncio

    passes: list[list[str]] = []

    async def members_of(scopes: list[str]) -> dict:
        passes.append(scopes)
        await asyncio.sleep(0.05)
        return {scope: [SimpleNamespace(user_id="u-1")] for scope in scopes}

    monkeypatch.setattr(scoped.MEMBERSHIPS, "members_of", members_of)
    found = await asyncio.gather(*(scoped._members_of(["b", "a"]) for _ in range(8)))
    assert len(passes) == 1
    assert all(f == {"a": {"u-1"}, "b": {"u-1"}} for f in found)
    assert scoped._members_loading == {}
    await scoped._members_of(["a", "b"])  # cached
    assert len(passes) == 1


@pytest.mark.asyncio
async def test_a_failed_members_pass_is_not_kept(monkeypatch) -> None:
    import asyncio

    calls = {"n": 0}

    async def members_of(scopes: list[str]) -> dict:
        calls["n"] += 1
        await asyncio.sleep(0.01)
        if calls["n"] == 1:
            raise RuntimeError("IAM unavailable")
        return {}

    monkeypatch.setattr(scoped.MEMBERSHIPS, "members_of", members_of)
    results = await asyncio.gather(
        *(scoped._members_of(["a"]) for _ in range(3)), return_exceptions=True
    )
    assert all(isinstance(r, RuntimeError) for r in results)
    assert await scoped._members_of(["a"]) == {"a": set()}
    assert calls["n"] == 2


def test_an_unknown_scope_is_refused(world, nexus_db) -> None:
    client = _client(nexus_db, "admin")
    assert client.get("/api/organizations/org-2/analytics/overview").status_code == 403
    assert client.get("/api/workspaces/ws-9/analytics/overview").status_code == 403


def test_conversations_show_metadata_and_need_the_policy_for_messages(world, nexus_db) -> None:
    client = _client(nexus_db, "admin")
    chats = client.get(f"{ORG}/chats").json()
    assert chats["can_read_messages"] is False
    assert [
        (c["conversation_id"], c["message_count"], c["user_id"], c["page_views"])
        for c in chats["chats"]
    ] == [("conv-1", 2, "viewer", 1)]
    analytics = client.get(f"{ORG}/chat-analytics").json()
    assert analytics["kpi"]["num_chats"] == 1
    assert analytics["kpi"]["messages_liked"] == 1

    assert client.get(f"{ORG}/chats/conv-1").status_code == 403
    assert client.get(f"{ORG}/chats/conv-1/export").status_code == 403
    assert client.get(f"{WS}/chats/conv-1").status_code == 403

    # A policy grants it in ws-1 (no role does).
    container = world.workspace("org-1", "ws-1")
    world.allow(
        "admin",
        ["nexus:ReadAnalyticsConversation"],
        ["${scope}/nexus:analytics_conversation/*"],
        container,
    )
    detail = client.get(f"{ORG}/chats/conv-1")
    assert detail.status_code == 200
    assert [m["content"] for m in detail.json()["messages"]] == ["hello", "hi"]
    assert client.get(f"{WS}/chats/conv-1/export", params={"format": "md"}).status_code == 200
    assert client.get(f"{ORG}/chats").json()["can_read_messages"] is True
    assert client.get(f"{ORG}/access").json()["can_read_conversations"] is True


def test_yesterday_is_empty_and_daily_periods_have_days(world, nexus_db) -> None:
    client = _client(nexus_db, "owner")
    assert (
        client.get(f"{ORG}/overview", params={"period": "yesterday"}).json()["kpi"]["active_users"]
        == 0
    )
    week = client.get(f"{ORG}/overview", params={"period": "this_week"}).json()
    assert week["period"]["granularity"] == "day"
    assert [p["date"] for p in week["sessions_over_time"]] == [
        "2026-11-16",
        "2026-11-17",
        "2026-11-18",
        "2026-11-19",
    ]
    assert sum(p["value"] for p in week["sessions_over_time"]) == 2


async def _record(nexus_db, *events: tuple[str, str, str | None, str | None, str]) -> None:
    """More page views this morning: (event id, user, workspace, organization, path)."""
    async with nexus_db() as db:
        await AnalyticsSecondaryAdapterPostgresEvents(db).apply_events(
            [
                RecordedEvent(
                    event_id=eid,
                    timestamp=T0,
                    session_id=f"s-{eid}",
                    event_name="page_viewed",
                    user_id=uid,
                    workspace_id=ws,
                    organization_id=org,
                    page_path=path,
                    page_title="Settings",
                    payload={
                        "event_id": eid,
                        "timestamp": T0.isoformat() + "Z",
                        "session_id": f"s-{eid}",
                        "event_name": "page_viewed",
                        "user_id": uid,
                        "workspace_id": ws,
                        "organization_id": org,
                        "page_path": path,
                    },
                )
                for eid, uid, ws, org, path in events
            ],
            not_before=datetime(2026, 1, 1),
        )
        await db.commit()


ORG_PAGE = "/organizations/org-1/settings/general"


@pytest.mark.asyncio
async def test_the_organization_counts_its_own_pages(world, nexus_db) -> None:
    """An organization's page has no workspace: it counts in the organization's
    analytics, not in a workspace's, nor under a workspace filter (#1658)."""
    await _record(
        nexus_db,
        ("e-org-page", "admin", None, "org-1", ORG_PAGE),
        ("e-other-org", "outsider", None, "org-2", "/organizations/org-2/settings/general"),
    )
    client = _client(nexus_db, "admin")
    overview = client.get(f"{ORG}/overview").json()
    assert overview["kpi"]["active_users"] == 3  # member, viewer, and admin on its page
    assert overview["kpi"]["workspaces_used"] == 2
    assert {w["workspace_id"] for w in overview["workspace_activity"]} == {"ws-1", "ws-2"}
    assert ORG_PAGE in {p["page_path"] for p in client.get(f"{ORG}/pages").json()["pages"]}
    assert {w["workspace_id"] for w in client.get(f"{ORG}/workspaces").json()["workspaces"]} == {
        "ws-1",
        "ws-2",
    }
    assert "e-org-page" in {e["event_id"] for e in client.get(f"{ORG}/events").json()["events"]}

    narrowed = client.get(f"{ORG}/pages", params={"workspace_id": "ws-1"}).json()["pages"]
    assert ORG_PAGE not in {p["page_path"] for p in narrowed}
    in_workspace = client.get(f"{WS}/pages").json()["pages"]
    assert ORG_PAGE not in {p["page_path"] for p in in_workspace}
    assert client.get(f"{WS}/overview").json()["kpi"]["active_users"] == 2


def test_only_a_platform_admin_may_include_the_admins(world, nexus_db) -> None:
    client = _client(nexus_db, "admin")
    assert client.get(f"{ORG}/access").json()["can_include_admins"] is False
    for base in (ORG, WS):
        response = client.get(f"{base}/overview", params={"include_admins": "true"})
        assert response.status_code == 403, base
        # Unchecked, nothing changes.
        assert client.get(f"{base}/overview", params={"include_admins": "false"}).status_code == 200


@pytest.mark.asyncio
async def test_included_admins_count_in_every_figure_and_are_marked(world, nexus_db) -> None:
    """``stranger``, a platform admin, holds no role in org-1: not counted, unless a
    platform admin includes the admins (#1659)."""
    world.platform_admin("stranger")
    await _record(nexus_db, ("e-admin-org-page", "stranger", None, "org-1", ORG_PAGE))
    client = _client(nexus_db, "stranger")
    assert client.get(f"{ORG}/access").json()["can_include_admins"] is True
    assert client.get(f"{WS}/access").json()["can_include_admins"] is True

    assert client.get(f"{ORG}/overview").json()["kpi"]["active_users"] == 2
    with_admins = {"include_admins": "true"}
    overview = client.get(f"{ORG}/overview", params=with_admins).json()
    assert overview["kpi"]["active_users"] == 3
    marked = {u["user_id"]: u["platform_admin"] for u in overview["top_users"]}
    assert marked == {"member": False, "viewer": False, "stranger": True}

    users = client.get(f"{ORG}/users", params=with_admins).json()
    assert {u["user_id"]: u["platform_admin"] for u in users["users"]}["stranger"] is True
    assert ORG_PAGE in {
        p["page_path"] for p in client.get(f"{ORG}/pages", params=with_admins).json()["pages"]
    }
    # The user filter takes an included admin too.
    assert client.get(f"{ORG}/users/stranger", params=with_admins).status_code == 200
    assert client.get(f"{ORG}/users/stranger").status_code == 404

    assert client.get(f"{WS}/overview").json()["kpi"]["active_users"] == 2
    assert client.get(f"{WS}/overview", params=with_admins).json()["kpi"]["active_users"] == 3


# -- the platform (#2192) ------------------------------------------------------------


@pytest.mark.parametrize("user", ["owner", "admin", "member", "stranger", "outsider"])
def test_only_who_reads_the_system_reads_the_platform_s_analytics(
    world, nexus_db, user: str
) -> None:
    """An organization's owner reads theirs, never the platform's."""
    client = _client(nexus_db, user)
    for path in (*READS, "activity", "workspaces", "chats/conv-1", "chats/conv-1/export"):
        assert client.get(f"{PLATFORM}/{path}").status_code == 403, path
        filtered = client.get(f"{PLATFORM}/{path}", params={"organization_id": "org-1"})
        assert filtered.status_code == 403, path
    access = client.get(f"{PLATFORM}/access")
    assert (access.status_code, access.json()["can_read"]) == (200, False)


def test_the_platform_sums_its_organizations(world, nexus_db) -> None:
    world.platform_admin("stranger")
    client = _client(nexus_db, "stranger")
    for path in (*READS, "activity", "workspaces"):
        assert client.get(f"{PLATFORM}/{path}").status_code == 200, path
    assert client.get(f"{PLATFORM}/access").json() == {
        "can_read": True,
        "can_read_conversations": True,  # the platform admin's, as in each organization
        "can_include_admins": True,
        # org-1 is in Paris, org-2 in UTC: no shared time zone.
        "timezone": "UTC",
    }

    def kpi(base: str) -> dict:
        return client.get(f"{base}/overview").json()["kpi"]

    platform, one, two = kpi(PLATFORM), kpi(ORG), kpi("/api/organizations/org-2/analytics")
    assert (one["active_users"], two["active_users"]) == (2, 1)
    # Nobody is in both: people add up too. ``stranger``, no one's member, is not counted.
    for figure in ("active_users", "total_sessions", "total_page_views", "workspaces_used"):
        assert platform[figure] == one[figure] + two[figure], figure

    assert {u["user_id"] for u in client.get(f"{PLATFORM}/users").json()["users"]} == {
        "member",
        "viewer",
        "outsider",
    }
    chats = client.get(f"{PLATFORM}/chats").json()
    assert {c["conversation_id"] for c in chats["chats"]} == {"conv-1", "conv-9"}
    assert client.get(f"{PLATFORM}/chat-analytics").json()["kpi"]["num_chats"] == 2
    pages = {
        p["page_path"]: p["page_title"] for p in client.get(f"{PLATFORM}/pages").json()["pages"]
    }
    assert pages["/workspace/ws-1/home"] == pages["/workspace/ws-9/home"] == "Home"


@pytest.mark.asyncio
async def test_a_member_of_one_organization_does_not_count_in_another(world, nexus_db) -> None:
    """``member`` (org-1) passes through ws-9 (org-2): org-2 does not count them there,
    so neither does the platform. Each organization's own pages count."""
    await _record(
        nexus_db,
        ("e-passing", "member", "ws-9", None, "/workspace/ws-9/files"),
        ("e-org-1", "admin", None, "org-1", ORG_PAGE),
        ("e-org-2", "outsider", None, "org-2", "/organizations/org-2/settings/general"),
        ("e-org-2-passing", "member", None, "org-2", "/organizations/org-2/settings/users"),
        # Neither an organization's nor a workspace's.
        ("e-account", "member", None, None, "/account/profile"),
    )
    world.platform_admin("stranger")
    client = _client(nexus_db, "stranger")
    paths = {p["page_path"] for p in client.get(f"{PLATFORM}/pages").json()["pages"]}
    assert paths == {
        "/workspace/ws-1/home",
        "/workspace/ws-2/home",
        "/workspace/ws-1/chat/conv-1",
        "/workspace/ws-9/home",
        ORG_PAGE,
        "/organizations/org-2/settings/general",
    }


def test_cut_to_an_organization_the_platform_reads_as_that_organization(world, nexus_db) -> None:
    world.platform_admin("stranger")
    client = _client(nexus_db, "stranger")
    one = {"organization_id": "org-1"}
    for path in ("overview", "users/member", "sessions", "pages", "events", "chats"):
        platform, own = client.get(f"{PLATFORM}/{path}", params=one), client.get(f"{ORG}/{path}")
        assert platform.json() == own.json(), path
    # Its time zone included.
    assert client.get(f"{PLATFORM}/overview", params=one).json()["period"]["timezone"] == (
        "Europe/Paris"
    )
    # Cut to a workspace, it is that organization's too.
    in_ws2 = {"workspace_id": "ws-2"}
    narrowed = client.get(f"{PLATFORM}/overview", params=in_ws2).json()
    assert narrowed == client.get(f"{ORG}/overview", params=in_ws2).json()
    # Cut to a user, only the organizations they are in count.
    outsider = client.get(f"{PLATFORM}/overview", params={"user_id": "outsider"}).json()
    assert (outsider["kpi"]["active_users"], outsider["kpi"]["workspaces_used"]) == (1, 1)


def test_filters_the_platform_does_not_hold_are_not_found(world, nexus_db) -> None:
    world.platform_admin("stranger")
    client = _client(nexus_db, "stranger")
    for params, detail in (
        ({"organization_id": "org-9"}, "Organization not found"),
        ({"workspace_id": "ws-404"}, "Workspace not found"),
        ({"organization_id": "org-1", "workspace_id": "ws-9"}, "Workspace not found"),
        ({"user_id": "stranger"}, "User not found"),
        ({"organization_id": "org-1", "user_id": "outsider"}, "User not found"),
    ):
        response = client.get(f"{PLATFORM}/overview", params=params)
        assert (response.status_code, response.json()["detail"]) == (404, detail), params


def test_the_platform_s_directories_place_people_and_workspaces(world, nexus_db) -> None:
    """The filters' choices: read whole, whatever is picked."""
    world.platform_admin("stranger")
    client = _client(nexus_db, "stranger")
    found = client.get(f"{PLATFORM}/workspaces", params={"organization_id": "org-2"}).json()
    assert found["organizations"] == [
        {"organization_id": "org-1", "organization_name": "One", "timezone": "Europe/Paris"},
        {"organization_id": "org-2", "organization_name": "Two", "timezone": "UTC"},
    ]
    assert {w["workspace_id"]: w["organization_id"] for w in found["directory"]} == {
        "ws-1": "org-1",
        "ws-2": "org-1",
        "ws-9": "org-2",
    }
    assert [w["workspace_id"] for w in found["workspaces"]] == ["ws-9"]
    # A row names its workspace's organization, unless cut to that organization.
    assert found["workspaces"][0]["organization_name"] is None
    overview = client.get(f"{PLATFORM}/overview").json()
    assert {w["workspace_id"]: w["organization_name"] for w in overview["workspace_activity"]} == {
        "ws-1": "One",
        "ws-2": "One",
        "ws-9": "Two",
    }
    assert overview["kpi"]["most_active_workspace"]["organization_name"] == "One"
    sessions = client.get(f"{PLATFORM}/sessions").json()["sessions"]
    assert {s["user_id"]: s["organization_name"] for s in sessions} == {
        "member": "One",
        "viewer": "One",
        "outsider": "Two",
    }
    users = client.get(f"{PLATFORM}/users").json()["directory"]
    organizations = {u["user_id"]: u["organization_ids"] for u in users}
    assert organizations["member"] == ["org-1"]
    assert organizations["outsider"] == ["org-2"]


@pytest.mark.asyncio
async def test_the_platform_s_feed_names_each_workspace_s_organization(world, nexus_db) -> None:
    """Two organizations may have a workspace of one name (#2215)."""
    async with nexus_db() as db:
        for wid in ("ws-1", "ws-9"):
            (await db.get(WorkspaceModel, wid)).name = "General"
        await ActivitySecondaryAdapterPostgres(db).apply_activity(
            [
                NormalizedEvent(
                    key=key,
                    seq=seq,
                    event_type=TRACKER_TYPE,
                    kind="page_viewed",
                    label="",
                    service="nexus",
                    category="interaction",
                    outcome="success",
                    timestamp=T0,
                    user_id=uid,
                    attribution="actor",
                    workspace_id=ws,
                    organization_id=org,
                    page_path=None,
                )
                for seq, (key, uid, ws, org) in enumerate(
                    (
                        ("a-1", "member", "ws-1", "org-1"),
                        ("a-9", "outsider", "ws-9", "org-2"),
                        ("a-org", "admin", None, "org-1"),  # the organization's own page
                    ),
                    start=1,
                )
            ],
            not_before=datetime(2026, 1, 1),
        )
        await db.commit()
    world.platform_admin("stranger")
    client = _client(nexus_db, "stranger")

    def places(base: str, **params: str) -> dict[str, tuple[str | None, str | None]]:
        events = client.get(f"{base}/activity", params=params).json()["feed"]["events"]
        return {e["id"]: (e["workspace_name"], e["organization_name"]) for e in events}

    assert places(PLATFORM) == {
        "a-1": ("General", "One"),
        "a-9": ("General", "Two"),
        "a-org": (None, None),
    }
    # Cut to one user, the platform still names it.
    assert places(PLATFORM, user_id="outsider") == {"a-9": ("General", "Two")}
    # One organization or workspace: nothing to tell apart.
    alone = {"a-1": ("General", None), "a-org": (None, None)}
    assert places(PLATFORM, organization_id="org-1") == places(ORG) == alone
    assert places(PLATFORM, workspace_id="ws-1") == places(WS) == {"a-1": ("General", None)}


@pytest.mark.asyncio
async def test_the_platform_includes_the_admins_in_every_organization(world, nexus_db) -> None:
    await _record(nexus_db, ("e-in-2", "stranger", "ws-9", None, "/workspace/ws-9/home"))
    world.platform_admin("stranger")
    client = _client(nexus_db, "stranger")
    with_admins = {"include_admins": "true"}
    assert client.get(f"{PLATFORM}/overview").json()["kpi"]["active_users"] == 3
    users = client.get(f"{PLATFORM}/users", params=with_admins).json()["users"]
    by_id = {u["user_id"]: u for u in users}
    assert {uid: u["platform_admin"] for uid, u in by_id.items()} == {
        "member": False,
        "viewer": False,
        "outsider": False,
        "stranger": True,
    }
    assert by_id["stranger"]["workspaces"] == 2


def test_a_conversation_s_messages_still_need_the_policy_on_the_platform(world, nexus_db) -> None:
    """Someone given ``ReadSystem`` alone reads the figures and no message."""
    world.allow("stranger", ["nexus:ReadSystem"], [nexus_resource("system")], None)
    client = _client(nexus_db, "stranger")
    assert client.get(f"{PLATFORM}/access").json()["can_include_admins"] is False
    assert client.get(f"{PLATFORM}/chats").json()["can_read_messages"] is False
    assert client.get(f"{PLATFORM}/chats/conv-9").status_code == 403
    world.allow(
        "stranger",
        ["nexus:ReadAnalyticsConversation"],
        ["${scope}/nexus:analytics_conversation/*"],
        world.workspace("org-2", "ws-9"),
    )
    assert client.get(f"{PLATFORM}/chats/conv-9").status_code == 200
    assert client.get(f"{PLATFORM}/chats/conv-1").status_code == 403
    assert client.get(f"{PLATFORM}/access").json()["can_read_conversations"] is True


@pytest.mark.asyncio
async def test_organizations_of_one_time_zone_give_it_to_the_platform(world, nexus_db) -> None:
    async with nexus_db() as db:
        two = await db.get(OrganizationModel, "org-2")
        two.timezone = "Europe/Paris"
        await db.commit()
    world.platform_admin("stranger")
    client = _client(nexus_db, "stranger")
    assert client.get(f"{PLATFORM}/access").json()["timezone"] == "Europe/Paris"
