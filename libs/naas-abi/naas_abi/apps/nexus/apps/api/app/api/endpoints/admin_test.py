from __future__ import annotations

from datetime import datetime
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.api.endpoints.admin import router
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__schemas import (
    User,
)
from naas_abi.apps.nexus.apps.api.app.services.auth.port import AuthUserRecord
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam

NOW = datetime(2026, 1, 1)
IAM: dict[str, NexusIam] = {}


@pytest.fixture(autouse=True)
def iam(nexus_iam: NexusIam) -> NexusIam:
    """The real IAM the routes decide with: ``user-1`` is a platform admin or not."""
    IAM["nexus"] = nexus_iam
    return nexus_iam


def _client(*, superadmin: bool, auth_service=None) -> TestClient:
    (IAM["nexus"].platform_admin if superadmin else IAM["nexus"].user)("user-1")
    app = FastAPI()
    app.include_router(router, prefix="/api/admin")
    app.dependency_overrides[get_current_user_required] = lambda: User(
        id="user-1", email="me@example.com", name="Me", is_superadmin=superadmin, created_at=NOW
    )
    return TestClient(app)


def _record(user_id: str, *, is_superadmin: bool) -> AuthUserRecord:
    return AuthUserRecord(
        id=user_id,
        email=f"{user_id}@example.com",
        name=user_id,
        created_at=NOW,
        is_superadmin=is_superadmin,
    )


def test_tables_are_superadmin_only() -> None:
    client = _client(superadmin=False, auth_service=AsyncMock())

    assert client.get("/api/admin/tables").status_code == 403
    assert client.get("/api/admin/tables/users").status_code == 403
    assert client.get("/api/admin/tables/users/schema").status_code == 403
    assert client.get("/api/admin/tables/users/rows/user-2").status_code == 403


def test_superadmin_reads_a_table_and_unknown_tables_404(monkeypatch) -> None:
    from naas_abi.apps.nexus.apps.api.app.api.endpoints import admin
    from naas_abi.apps.nexus.apps.api.app.core.database import get_db
    from naas_abi.apps.nexus.apps.api.app.core.platform_tables import (
        PlatformTable,
        UnknownPlatformTableError,
    )

    async def fake_read(_db, name: str):
        if name != "users":
            raise UnknownPlatformTableError(name=name)
        return PlatformTable(
            name="users",
            label="Users",
            description="Accounts",
            columns=["id", "hashed_password"],
            rows=[{"id": "user-2", "hashed_password": "••••••"}],
            total=1,
        )

    monkeypatch.setattr(admin, "read_platform_table", fake_read)
    client = _client(superadmin=True, auth_service=AsyncMock())
    client.app.dependency_overrides[get_db] = lambda: None

    resp = client.get("/api/admin/tables/users")
    assert resp.status_code == 200
    assert resp.json() == {
        "name": "users",
        "label": "Users",
        "description": "Accounts",
        "columns": ["id", "hashed_password"],
        "rows": [{"id": "user-2", "hashed_password": "••••••"}],
        "total": 1,
        "truncated": False,
        "primary_key": [],
    }
    assert client.get("/api/admin/tables/alembic_version").status_code == 404


def test_the_table_list_carries_labels_and_sections(monkeypatch) -> None:
    """The web app reads the tables from here, never from a copy of its own."""
    from naas_abi.apps.nexus.apps.api.app.api.endpoints import admin
    from naas_abi.apps.nexus.apps.api.app.core.database import get_db
    from naas_abi.apps.nexus.apps.api.app.core.platform_tables import PlatformTableSummary

    async def fake_list(_db):
        return [
            PlatformTableSummary(
                name="users",
                label="Users",
                section="People & access",
                description="Accounts",
                rows=2,
                columns=14,
            )
        ]

    monkeypatch.setattr(admin, "list_platform_tables", fake_list)
    client = _client(superadmin=True, auth_service=AsyncMock())
    client.app.dependency_overrides[get_db] = lambda: None

    resp = client.get("/api/admin/tables")
    assert resp.status_code == 200
    assert resp.json() == [
        {
            "name": "users",
            "label": "Users",
            "section": "People & access",
            "description": "Accounts",
            "rows": 2,
            "columns": 14,
            "derived": False,
        }
    ]


def test_superadmin_reads_a_table_schema(monkeypatch) -> None:
    from naas_abi.apps.nexus.apps.api.app.api.endpoints import admin
    from naas_abi.apps.nexus.apps.api.app.core.database import get_db
    from naas_abi.apps.nexus.apps.api.app.core.platform_tables import (
        PlatformColumn,
        PlatformTableSchema,
        UnknownPlatformTableError,
    )

    async def fake_schema(_db, name: str):
        if name != "users":
            raise UnknownPlatformTableError(name=name)
        return PlatformTableSchema(
            name="users",
            description="Accounts",
            columns=[
                PlatformColumn(
                    name="id",
                    type="VARCHAR",
                    nullable=False,
                    default=None,
                    primary_key=True,
                    references=None,
                    redacted=False,
                )
            ],
        )

    monkeypatch.setattr(admin, "read_platform_table_schema", fake_schema)
    client = _client(superadmin=True, auth_service=AsyncMock())
    client.app.dependency_overrides[get_db] = lambda: None

    resp = client.get("/api/admin/tables/users/schema")
    assert resp.status_code == 200
    assert resp.json()["columns"] == [
        {
            "name": "id",
            "type": "VARCHAR",
            "nullable": False,
            "default": None,
            "primary_key": True,
            "references": None,
            "redacted": False,
        }
    ]
    assert client.get("/api/admin/tables/alembic_version/schema").status_code == 404


def test_superadmin_reads_one_row_and_missing_rows_404(monkeypatch) -> None:
    from naas_abi.apps.nexus.apps.api.app.api.endpoints import admin
    from naas_abi.apps.nexus.apps.api.app.core.database import get_db
    from naas_abi.apps.nexus.apps.api.app.core.platform_tables import (
        PlatformTableRow,
        UnknownPlatformRowError,
        UnknownPlatformTableError,
    )

    async def fake_row(_db, name: str, row_id: str):
        if name != "users":
            raise UnknownPlatformTableError(name=name)
        if row_id != "user-2":
            raise UnknownPlatformRowError(table=name, row_id=row_id)
        return PlatformTableRow(
            name="users",
            label="Users",
            description="Accounts",
            id="user-2",
            primary_key=["id"],
            columns=["id", "hashed_password"],
            row={"id": "user-2", "hashed_password": "••••••"},
        )

    monkeypatch.setattr(admin, "read_platform_table_row", fake_row)
    client = _client(superadmin=True, auth_service=AsyncMock())
    client.app.dependency_overrides[get_db] = lambda: None

    resp = client.get("/api/admin/tables/users/rows/user-2")
    assert resp.status_code == 200
    assert resp.json()["row"] == {"id": "user-2", "hashed_password": "••••••"}
    assert resp.json()["label"] == "Users"
    assert client.get("/api/admin/tables/users/rows/nobody").json()["detail"] == "Row not found"
    assert client.get("/api/admin/tables/alembic_version/rows/x").status_code == 404


# -- the event log (Settings › Activity) --------------------------------------------------


class _FakeEvents:
    """The engine's event service as the Activity routes read it."""

    def __init__(self, rows, stored_types=()):
        self.rows = rows
        self.stored_types = list(stored_types)
        self.asked: dict = {}

    def event_types(self):
        return self.stored_types

    def query_stored_stream(self, **kwargs):
        from contextlib import contextmanager

        self.asked = kwargs

        @contextmanager
        def block():
            yield iter(self.rows)

        return block()


def test_the_event_log_routes_are_superadmin_only() -> None:
    client = _client(superadmin=False, auth_service=AsyncMock())

    assert client.get("/api/admin/events/summary").status_code == 403
    assert client.get("/api/admin/events/types").status_code == 403


def test_the_summary_sums_the_frame_read_from_the_stored_records(monkeypatch) -> None:
    import json
    from types import SimpleNamespace

    from naas_abi.apps.nexus.apps.api.app.api.endpoints import admin

    kv = "http://ontology.naas.ai/abi/keyvalue/KeyValueSet"
    rows = [
        SimpleNamespace(
            event_type=kv,
            timestamp="2026-12-08T11:30:00+00:00",
            payload=json.dumps({"actor_user_id": "usr_a"}).encode(),
        )
    ]
    events = _FakeEvents(rows)
    monkeypatch.setattr(admin, "_event_service", lambda: events)

    async def name(actors):
        for actor in actors:
            actor["name"] = "Ada"

    monkeypatch.setattr(admin, "_name_actors", name)
    client = _client(superadmin=True, auth_service=AsyncMock())

    response = client.get(
        "/api/admin/events/summary",
        params={
            "since": "2026-12-08T11:00:00Z",
            "until": "2026-12-08T12:00:00Z",
            "event_class": kv,
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert (body["total"], body["actors"], body["errors"]) == (1, 1, 0)
    assert body["top_actors"] == [
        {"actor": "usr_a", "count": 1, "last_at": "2026-12-08T11:30:00+00:00", "name": "Ada"}
    ]
    assert events.asked == {
        "event_type": kv,
        "since_timestamp": "2026-12-08T11:00:00+00:00",
        "until_timestamp": "2026-12-08T12:00:00+00:00",
    }


def test_a_summary_of_an_unreadable_frame_is_422_and_without_a_log_it_is_empty(monkeypatch) -> None:
    from naas_abi.apps.nexus.apps.api.app.api.endpoints import admin

    monkeypatch.setattr(admin, "_event_service", lambda: None)
    client = _client(superadmin=True, auth_service=AsyncMock())

    assert client.get("/api/admin/events/summary", params={"since": "soon"}).status_code == 422
    empty = client.get("/api/admin/events/summary").json()
    assert (empty["total"], empty["top_actors"], empty["types"]) == (0, [], [])
    assert len(empty["timeline"]) == 48


def test_the_types_join_the_registered_and_the_stored(monkeypatch) -> None:
    from types import SimpleNamespace

    from naas_abi.apps.nexus.apps.api.app.api.endpoints import admin

    kv = "http://ontology.naas.ai/abi/keyvalue/KeyValueSet"
    gone = "http://ontology.naas.ai/abi/bus/BusGone"
    monkeypatch.setattr(admin, "_registered_event_types", lambda: {kv: "KeyValueSet"})
    stored = [
        SimpleNamespace(
            event_type=gone, count=3, last_seq=7, last_timestamp="2026-12-08T10:00:00+00:00"
        )
    ]
    monkeypatch.setattr(admin, "_event_service", lambda: _FakeEvents([], stored))
    client = _client(superadmin=True, auth_service=AsyncMock())

    body = client.get("/api/admin/events/types").json()

    assert [(t["label"], t["service"], t["count"], t["registered"]) for t in body] == [
        ("BusGone", "bus", 3, False),
        ("KeyValueSet", "keyvalue", 0, True),
    ]
    assert body[0]["uri"] == gone and body[0]["last_at"] == "2026-12-08T10:00:00+00:00"


def test_the_most_active_actors_are_named_when_the_identity_graph_knows_them(monkeypatch) -> None:
    import asyncio
    from types import SimpleNamespace

    from naas_abi import ABIModule
    from naas_abi.apps.nexus.apps.api.app.api.endpoints import admin
    from naas_abi.apps.nexus.apps.api.app.services.identity_graph import resolver

    engine = SimpleNamespace(
        services=SimpleNamespace(triple_store=SimpleNamespace(query=lambda q: []))
    )
    monkeypatch.setattr(
        ABIModule, "get_instance", classmethod(lambda cls: SimpleNamespace(engine=engine))
    )

    class Resolver:
        def __init__(self, query):
            self.query = query

        def resolve(self, user_ids=()):
            assert list(user_ids) == ["usr_a", "usr_b"]
            return SimpleNamespace(users={"usr_a": SimpleNamespace(name="Ada")})

    monkeypatch.setattr(resolver, "IdentityResolver", Resolver)
    actors = [{"actor": "usr_a", "count": 2}, {"actor": "usr_b", "count": 1}]
    asyncio.run(admin._name_actors(actors))
    assert actors == [{"actor": "usr_a", "count": 2, "name": "Ada"}, {"actor": "usr_b", "count": 1}]

    # The graph unreadable: the actors keep their ids, the summary is still answered.
    class Broken(Resolver):
        def resolve(self, user_ids=()):
            raise RuntimeError("no graph")

    monkeypatch.setattr(resolver, "IdentityResolver", Broken)
    unnamed = [{"actor": "usr_c", "count": 1}]
    asyncio.run(admin._name_actors(unnamed))
    assert unnamed == [{"actor": "usr_c", "count": 1}]


def test_the_request_log_routes_are_superadmin_only() -> None:
    client = _client(superadmin=False, auth_service=AsyncMock())

    assert client.get("/api/admin/requests/summary").status_code == 403
    assert client.get("/api/admin/requests/recent").status_code == 403


def test_the_requests_summary_sums_every_actor_of_the_frame_and_names_them(monkeypatch) -> None:
    from naas_abi.apps.nexus.apps.api.app.api.endpoints import admin
    from naas_abi.apps.nexus.apps.api.app.services.activity_log.requests_test import (
        FakeLog,
        request,
    )

    log = FakeLog([request("usr_a", 1, 1), request("svc", 2, 1, status_code=500)])
    monkeypatch.setattr(admin, "_activity_log", lambda: log)

    async def name(actors):
        for actor in actors:
            if actor["actor"] == "usr_a":
                actor["name"] = "Ada"

    monkeypatch.setattr(admin, "_name_actors", name)
    client = _client(superadmin=True, auth_service=AsyncMock())

    body = client.get(
        "/api/admin/requests/summary",
        params={"since": "2026-12-08T09:00:00Z", "until": "2026-12-08T11:00:00Z"},
    ).json()

    assert (body["total"], body["errors"], body["actors"]) == (2, 1, 2)
    assert {a["actor"]: a.get("name") for a in body["top_actors"]} == {"usr_a": "Ada", "svc": None}
    one = client.get(
        "/api/admin/requests/summary",
        params={"since": "2026-12-08T09:00:00Z", "until": "2026-12-08T11:00:00Z", "actor": "svc"},
    ).json()
    assert one["total"] == 1


def test_recent_requests_page_on_with_their_cursor_and_a_bad_one_is_422(monkeypatch) -> None:
    from naas_abi.apps.nexus.apps.api.app.api.endpoints import admin
    from naas_abi.apps.nexus.apps.api.app.services.activity_log.requests_test import (
        FakeLog,
        request,
    )

    log = FakeLog([request("usr_a", m, s) for s, m in enumerate([1, 2, 3], start=1)])
    monkeypatch.setattr(admin, "_activity_log", lambda: log)

    async def name(actors):
        for actor in actors:
            actor["name"] = "Ada"

    monkeypatch.setattr(admin, "_name_actors", name)
    client = _client(superadmin=True, auth_service=AsyncMock())
    frame = {"since": "2026-12-08T09:00:00Z", "until": "2026-12-08T11:00:00Z"}

    first = client.get("/api/admin/requests/recent", params={**frame, "limit": 2}).json()
    assert [r["seq"] for r in first["requests"]] == [3, 2]
    assert first["requests"][0]["actor_name"] == "Ada"
    older = client.get(
        "/api/admin/requests/recent", params={**frame, "limit": 2, "before": first["next"]}
    ).json()
    assert ([r["seq"] for r in older["requests"]], older["next"]) == ([1], None)
    assert (
        client.get("/api/admin/requests/recent", params={"before": "nonsense"}).status_code == 422
    )


def test_a_request_log_too_slow_to_read_is_a_504_that_asks_for_a_shorter_frame(monkeypatch) -> None:
    from naas_abi.apps.nexus.apps.api.app.api.endpoints import admin

    class _Failing:
        def __init__(self, error: Exception) -> None:
            self.error = error

        def query_across(self, query=None, actors=None):
            raise self.error

        def aggregate(self, groupings, query=None, actors=None):
            raise self.error

    client = _client(superadmin=True, auth_service=AsyncMock())
    for error, status, detail in (
        (TimeoutError("too long"), 504, admin.REQUEST_LOG_TIMEOUT_DETAIL),
        (RuntimeError("down"), 503, "The activity log cannot be read"),
    ):
        monkeypatch.setattr(admin, "_activity_log", lambda error=error: _Failing(error))
        for path in ("summary", "recent"):
            response = client.get(f"/api/admin/requests/{path}")
            assert (response.status_code, response.json()["detail"]) == (status, detail)


def test_without_an_activity_log_the_request_pages_are_empty(monkeypatch) -> None:
    from naas_abi.apps.nexus.apps.api.app.api.endpoints import admin

    monkeypatch.setattr(admin, "_activity_log", lambda: None)
    client = _client(superadmin=True, auth_service=AsyncMock())

    assert client.get("/api/admin/requests/summary").json()["total"] == 0
    assert client.get("/api/admin/requests/recent").json() == {"requests": [], "next": None}


class _FilteringEvents:
    """The engine's event service for the Events tab: it keeps what its filter matches."""

    def __init__(self, events, stored_types=()):
        self.events = events
        self.stored_types = list(stored_types)
        self.asked: dict = {}

    def event_types(self):
        return self.stored_types

    def query(self, **kwargs):
        from naas_abi_core.services.event.EventCodec import to_event_dict
        from naas_abi_core.services.event.EventFilter import matches

        self.asked = kwargs
        cls = kwargs.get("event_class")
        kept = [
            e
            for e in self.events
            if (cls is None or type(e) is cls)
            and matches(to_event_dict(e), kwargs.get("filter") or {}, event_type=e._class_uri)
        ]
        kept.sort(key=lambda e: e._seq, reverse=True)
        return kept[: kwargs.get("limit")]


def _engine_with(monkeypatch, events) -> None:
    from types import SimpleNamespace

    from naas_abi import ABIModule
    from naas_abi.apps.nexus.apps.api.app.api.endpoints import admin

    engine = SimpleNamespace(
        services=SimpleNamespace(
            events_available=lambda: True,
            events=events,
            triple_store=SimpleNamespace(query=lambda q: []),
        )
    )
    monkeypatch.setattr(
        ABIModule, "get_instance", classmethod(lambda cls: SimpleNamespace(engine=engine))
    )
    monkeypatch.setattr(admin, "_registered_event_types", lambda: {})


def _log(seq: int, **fields):
    from naas_abi_core.services.event.ontologies.modules.EventOntology import LogProcess

    event = LogProcess(**fields)
    event._seq = seq
    return event


def test_recent_events_are_narrowed_on_the_server_by_their_facets(monkeypatch) -> None:
    from types import SimpleNamespace

    events = _FilteringEvents(
        [
            _log(1, actor_user_id="usr_a", actor_container="abi:nexus:workspace/w1"),
            _log(2, actor_user_id="usr_b", actor_container="abi:nexus:workspace/w1"),
            _log(3, actor_user_id="usr_a", actor_workspace_id="w2"),
            _log(4, actor_user_id="usr_c"),
        ],
        # ``platform`` is the types of no service the log knows.
        stored_types=[SimpleNamespace(event_type="http://ontology.naas.ai/abi/LogProcess")],
    )
    _engine_with(monkeypatch, events)
    client = _client(superadmin=True, auth_service=AsyncMock())

    def seqs(**params) -> list[int]:
        response = client.get("/api/admin/events/recent", params=params)
        assert response.status_code == 200, response.text
        return [e["_seq"] for e in response.json()]

    assert seqs() == [1, 2, 3, 4]
    assert events.asked["filter"] is None
    assert seqs(actor="usr_a") == [1, 3]
    assert seqs(actor=["usr_a", "usr_b"], workspace="w1") == [1, 2]
    assert seqs(not_actor="usr_a", not_workspace="w1") == [4]
    assert seqs(service="platform") == [1, 2, 3, 4]
    assert seqs(service="bus") == []
    # The limit counts the matches: the last N of them.
    assert seqs(actor="usr_a", limit=1) == [3]

    every = client.get("/api/admin/events/recent").json()
    assert [e["_workspace"] for e in every] == ["w1", "w1", "w2", None]


def test_a_search_or_a_facet_without_a_start_reads_the_last_24_hours(monkeypatch) -> None:
    from datetime import UTC, timedelta

    events = _FilteringEvents([_log(1, actor_user_id="usr_a")])
    _engine_with(monkeypatch, events)
    client = _client(superadmin=True, auth_service=AsyncMock())

    def since_asked(**params) -> datetime | None:
        response = client.get("/api/admin/events/recent", params=params)
        assert response.status_code == 200, response.text
        since = events.asked["since_timestamp"]
        return None if since is None else datetime.fromisoformat(since)

    assert since_asked() is None
    for params in ({"q": "usr_a"}, {"actor": "usr_a"}, {"not_workspace": "w1"}):
        since = since_asked(**params)
        assert since is not None
        assert abs(datetime.now(UTC) - timedelta(hours=24) - since) < timedelta(minutes=1)
    given = (datetime.now(UTC) - timedelta(hours=2)).replace(microsecond=0)
    assert since_asked(q="usr_a", since=given.isoformat()) == given


def test_an_event_log_read_that_gives_up_is_a_503_that_says_why(monkeypatch) -> None:
    from naas_abi.apps.nexus.apps.api.app.api.endpoints.admin import (
        EVENT_LOG_TIMEOUT_DETAIL,
    )
    from naas_abi_core.services.event.EventPort import EventQueryTimeoutError

    class _Slow(_FilteringEvents):
        def query(self, **kwargs):
            raise EventQueryTimeoutError("too long")

        def query_stored(self, **kwargs):
            raise EventQueryTimeoutError("too long")

    _engine_with(monkeypatch, _Slow([]))
    client = _client(superadmin=True, auth_service=AsyncMock())

    for path, params in (
        ("/api/admin/events/recent", {"q": "x"}),
        ("/api/admin/events/authorization", {"trace_id": "t1"}),
    ):
        response = client.get(path, params=params)
        assert response.status_code == 503, (path, response.text)
        assert response.json()["detail"] == EVENT_LOG_TIMEOUT_DETAIL


def test_a_summary_offers_the_frames_actors_and_workspaces_named(monkeypatch) -> None:
    import json
    from types import SimpleNamespace

    from naas_abi.apps.nexus.apps.api.app.api.endpoints import admin

    kv = "http://ontology.naas.ai/abi/keyvalue/KeyValueSet"
    rows = [
        SimpleNamespace(
            event_type=kv,
            timestamp="2026-12-08T11:30:00+00:00",
            payload=json.dumps({"actor_user_id": f"usr_{i}", "target_workspace_id": "w1"}).encode(),
        )
        for i in range(12)
    ]
    monkeypatch.setattr(admin, "_event_service", lambda: _FakeEvents(rows))
    named: dict[str, list] = {}

    async def name_actors(actors):
        named["actors"] = [a["actor"] for a in actors]

    async def name_workspaces(workspaces):
        for workspace in workspaces:
            workspace["name"] = "Research"

    monkeypatch.setattr(admin, "_name_actors", name_actors)
    monkeypatch.setattr(admin, "_name_workspaces", name_workspaces)
    client = _client(superadmin=True, auth_service=AsyncMock())

    body = client.get(
        "/api/admin/events/summary",
        params={"since": "2026-12-08T11:00:00Z", "until": "2026-12-08T12:00:00Z"},
    ).json()

    # Every actor of the frame is a choice, not only the eight most active.
    assert len(body["top_actors"]) == 8 and len(body["facets"]["actors"]) == 12
    assert len(named["actors"]) == 20
    assert body["facets"]["workspaces"] == [{"workspace": "w1", "count": 12, "name": "Research"}]


def test_workspace_names_come_from_the_identity_graph_and_its_failure_keeps_the_ids(
    monkeypatch,
) -> None:
    import asyncio
    from types import SimpleNamespace

    from naas_abi.apps.nexus.apps.api.app.api.endpoints import admin
    from naas_abi.apps.nexus.apps.api.app.services.identity_graph import resolver

    _engine_with(monkeypatch, _FilteringEvents([]))

    class Resolver:
        def __init__(self, query):
            self.query = query

        def resolve(self, workspace_ids=()):
            assert list(workspace_ids) == ["w1", "w2"]
            return SimpleNamespace(workspaces={"w1": SimpleNamespace(name="Research")})

    monkeypatch.setattr(resolver, "IdentityResolver", Resolver)
    workspaces = [{"workspace": "w1", "count": 2}, {"workspace": "w2", "count": 1}]
    asyncio.run(admin._name_workspaces(workspaces))
    assert workspaces == [
        {"workspace": "w1", "count": 2, "name": "Research"},
        {"workspace": "w2", "count": 1},
    ]

    class Broken(Resolver):
        def resolve(self, workspace_ids=()):
            raise RuntimeError("no graph")

    monkeypatch.setattr(resolver, "IdentityResolver", Broken)
    unnamed = [{"workspace": "w3", "count": 1}]
    asyncio.run(admin._name_workspaces(unnamed))
    assert unnamed == [{"workspace": "w3", "count": 1}]


class _LiveLog(_FilteringEvents):
    """A log whose last ``max_seq`` is behind what it holds: the rest is stored "after" a
    stream opens, so the tail sends it."""

    def __init__(self, events, opened_at: int):
        super().__init__(events)
        self.opened_at = opened_at
        self.queries: list[dict] = []

    def max_seq(self, event_type=None):
        return self.opened_at

    def query(self, **kwargs):
        from naas_abi_core.services.event.EventCodec import to_event_dict
        from naas_abi_core.services.event.EventFilter import matches

        self.queries.append(kwargs)
        after = kwargs.get("since_seq") or 0
        upto = kwargs.get("until_seq")
        kept = [
            e
            for e in self.events
            if e._seq > after
            and (upto is None or e._seq <= upto)
            and matches(to_event_dict(e), kwargs.get("filter") or {}, event_type=e._class_uri)
        ]
        kept.sort(key=lambda e: e._seq, reverse=bool(kwargs.get("newest_first")))
        return kept[: kwargs.get("limit")]


def _live_frames(monkeypatch, log, query: str, path: str = "/api/admin/events") -> list[dict]:
    import json

    from naas_abi.apps.nexus.apps.api.app.api.endpoints import admin
    from naas_abi.apps.nexus.apps.api.app.services.event_log.live import LiveEventsHub

    _engine_with(monkeypatch, log)
    hub = LiveEventsHub(
        lambda seq, limit: admin._serialized(log.query(since_seq=seq, limit=limit)),
        log.max_seq,
        interval=0.01,
    )

    async def live_hub():
        return hub

    monkeypatch.setattr(admin, "_live_hub", live_hub)
    monkeypatch.setattr(admin, "_event_service", lambda: log)
    client = _client(superadmin=True, auth_service=AsyncMock())
    with client.stream("GET", f"{path}/stream?max_seconds=1&{query}") as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        frames = [
            json.loads(line[6:]) for line in response.iter_lines() if line.startswith("data: ")
        ]
    assert not hub.running  # the tail stops with its last viewer
    return frames


def test_the_live_stream_catches_up_then_sends_what_is_stored_filtered(monkeypatch) -> None:
    log = _LiveLog(
        [
            _log(1, actor_user_id="usr_a"),
            _log(2, actor_user_id="usr_a"),
            _log(3, actor_user_id="usr_b"),
            _log(4, actor_user_id="usr_b"),
            _log(5, actor_user_id="usr_a"),
            _log(6, actor_user_id="usr_b"),
        ],
        opened_at=4,
    )

    frames = _live_frames(monkeypatch, log, "after_seq=1&not_actor=usr_a")

    assert frames[0] == {"type": "status", "state": "live", "seq": 4}
    batches = [f for f in frames if f["type"] == "events"]
    # Caught up from the viewer's last event to the stream's start, then the tail.
    assert [[e["_seq"] for e in b["events"]] for b in batches] == [[3, 4], [6]]
    assert batches[0]["gap"] is False
    assert frames[-1] == {"type": "status", "state": "ended", "reason": "stream time limit"}


def test_the_live_stream_without_a_log_says_so(monkeypatch) -> None:
    import json

    from naas_abi.apps.nexus.apps.api.app.api.endpoints import admin

    async def none():
        return None

    monkeypatch.setattr(admin, "_live_hub", none)
    client = _client(superadmin=True, auth_service=AsyncMock())
    with client.stream("GET", "/api/admin/events/stream") as response:
        frames = [
            json.loads(line[6:]) for line in response.iter_lines() if line.startswith("data: ")
        ]
    assert frames == [{"type": "status", "state": "unavailable", "reason": "No event log"}]


def test_the_live_stream_is_superadmin_only() -> None:
    client = _client(superadmin=False, auth_service=AsyncMock())

    assert client.get("/api/admin/events/stream").status_code == 403


def test_the_real_live_hub_is_one_per_process_and_loop(monkeypatch) -> None:
    import asyncio

    from naas_abi.apps.nexus.apps.api.app.api.endpoints import admin

    _engine_with(monkeypatch, _LiveLog([], opened_at=0))
    monkeypatch.setattr(admin, "_live_hubs", None)

    async def twice():
        return await admin._live_hub(), await admin._live_hub()

    first, second = asyncio.run(twice())
    assert first is second and first is not None


def _live_request_frames(monkeypatch, query: str) -> list[dict]:
    import json
    from datetime import timedelta

    from naas_abi.apps.nexus.apps.api.app.api.endpoints import admin
    from naas_abi.apps.nexus.apps.api.app.services.activity_log.live_requests import (
        LiveRequestsHub,
    )
    from naas_abi.apps.nexus.apps.api.app.services.activity_log.requests import requests_since
    from naas_abi.apps.nexus.apps.api.app.services.activity_log.requests_test import (
        T0,
        FakeLog,
        request,
    )

    log = FakeLog([request("usr_a", 1, 1), request("svc", 2, 1), request("usr_a", 3, 2)])
    hub = LiveRequestsHub(
        lambda since, limit: requests_since(log, since, limit),
        now=lambda: T0 + timedelta(minutes=2.5),
        interval=0.01,
    )

    async def live_hub(_log):
        return hub

    async def name(actors):
        for actor in actors:
            if actor["actor"] == "usr_a":
                actor["name"] = "Ada"

    monkeypatch.setattr(admin, "_activity_log", lambda: log)
    monkeypatch.setattr(admin, "_live_requests_hub", live_hub)
    monkeypatch.setattr(admin, "_name_actors", name)
    client = _client(superadmin=True, auth_service=AsyncMock())
    with client.stream("GET", f"/api/admin/requests/stream?max_seconds=1&{query}") as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        frames = [
            json.loads(line[6:]) for line in response.iter_lines() if line.startswith("data: ")
        ]
    assert not hub.running  # the tail stops with its last viewer
    return frames


def test_the_live_requests_catch_up_then_send_what_is_recorded_named(monkeypatch) -> None:
    frames = _live_request_frames(monkeypatch, "after=2026-12-08T10:01:30Z")

    assert frames[0] == {"type": "status", "state": "live"}
    batches = [f for f in frames if f["type"] == "events"]
    # Caught up from the newest request held to the stream's start, then the tail.
    assert [[r["id"] for r in b["events"]] for b in batches] == [["svc/1"], ["usr_a/2"]]
    assert batches[0]["gap"] is False
    assert batches[1]["events"][0]["actor_name"] == "Ada"
    assert frames[-1] == {"type": "status", "state": "ended", "reason": "stream time limit"}


def test_the_live_requests_narrow_to_an_actor_and_a_search(monkeypatch) -> None:
    frames = _live_request_frames(monkeypatch, "after=2026-12-08T10:00:00Z&actor=usr_a")
    batches = [f for f in frames if f["type"] == "events"]
    assert [[r["id"] for r in b["events"]] for b in batches] == [["usr_a/1"], ["usr_a/2"]]


def test_the_live_requests_without_a_log_say_so_and_a_bad_time_is_422(monkeypatch) -> None:
    import json

    from naas_abi.apps.nexus.apps.api.app.api.endpoints import admin

    monkeypatch.setattr(admin, "_activity_log", lambda: None)
    client = _client(superadmin=True, auth_service=AsyncMock())
    with client.stream("GET", "/api/admin/requests/stream") as response:
        frames = [
            json.loads(line[6:]) for line in response.iter_lines() if line.startswith("data: ")
        ]
    assert frames == [{"type": "status", "state": "unavailable", "reason": "No activity log"}]
    assert client.get("/api/admin/requests/stream", params={"after": "soon"}).status_code == 422


def test_the_live_requests_are_superadmin_only() -> None:
    client = _client(superadmin=False, auth_service=AsyncMock())

    assert client.get("/api/admin/requests/stream").status_code == 403


# --- Activity's Administration filter (#1875): the event log's routes kept to the administration changes ---

ABI = "http://ontology.naas.ai/abi/"
POLICY_CHANGE = f"{ABI}iam/PolicyChange"
OTHER_CHANGE = f"{ABI}AdminChange"
KEY_VALUE_SET = f"{ABI}keyvalue/KeyValueSet"


def _audit_events() -> list:
    """One IAM change, one change of an earlier release's operation, two other events."""
    from naas_abi_core.services.iam.ontologies.modules.IAMChangeEventOntology import (
        AdminChange,
        PolicyChange,
    )

    def numbered(seq, event):
        event._seq = seq
        return event

    return [
        _log(1, actor_user_id="usr_a"),
        numbered(2, PolicyChange(operation="create_policy", phase="succeeded", actor_id="usr_a")),
        _log(3, actor_user_id="usr_b"),
        numbered(4, AdminChange(operation="put_set", phase="succeeded", actor_id="usr_b")),
    ]


def test_the_audit_routes_are_superadmin_only() -> None:
    client = _client(superadmin=False, auth_service=AsyncMock())

    for path in ("types", "summary", "recent", "stream"):
        assert client.get(f"/api/admin/audit/events/{path}").status_code == 403, path


def test_the_audit_reads_only_the_administration_changes_whatever_it_is_asked(monkeypatch) -> None:
    events = _FilteringEvents(_audit_events())
    _engine_with(monkeypatch, events)
    client = _client(superadmin=True, auth_service=AsyncMock())

    def seqs(path: str = "/api/admin/audit/events/recent", **params) -> list[int]:
        response = client.get(path, params=params)
        assert response.status_code == 200, response.text
        return [e["_seq"] for e in response.json()]

    assert seqs() == [2, 4]
    # Neither a type asked nor a filter excluding the changes reads past them.
    assert seqs(type=KEY_VALUE_SET) == []
    assert seqs(type=[KEY_VALUE_SET, POLICY_CHANGE]) == [2]
    assert seqs(not_type=POLICY_CHANGE) == [4]
    assert seqs(event_class=f"{ABI}LogProcess") == []
    assert seqs(event_class=POLICY_CHANGE) == [2]
    assert seqs(actor="usr_b") == [4]
    # Activity's own route reads the whole log, as before.
    assert seqs("/api/admin/events/recent") == [1, 2, 3, 4]


def test_the_audit_types_are_the_administration_changes_named_as_access_names_them(
    monkeypatch,
) -> None:
    from types import SimpleNamespace

    from naas_abi.apps.nexus.apps.api.app.api.endpoints import admin

    monkeypatch.setattr(
        admin,
        "_registered_event_types",
        lambda: {
            KEY_VALUE_SET: "KeyValueSet",
            POLICY_CHANGE: "PolicyChange",
            OTHER_CHANGE: "AdminChange",
        },
    )
    stored = [
        SimpleNamespace(
            event_type=f"{ABI}bus/BusGone", count=3, last_seq=7, last_timestamp="2026-12-08"
        ),
        SimpleNamespace(event_type=POLICY_CHANGE, count=2, last_seq=9, last_timestamp="2026-12-09"),
    ]
    monkeypatch.setattr(admin, "_event_service", lambda: _FakeEvents([], stored))
    client = _client(superadmin=True, auth_service=AsyncMock())

    body = client.get("/api/admin/audit/events/types").json()

    assert [(t["uri"], t["label"], t["count"]) for t in body] == [
        (OTHER_CHANGE, "Other change", 0),
        (POLICY_CHANGE, "PolicyChange", 2),
    ]
    every = client.get("/api/admin/events/types").json()
    assert {t["uri"] for t in every} == {
        KEY_VALUE_SET,
        POLICY_CHANGE,
        OTHER_CHANGE,
        f"{ABI}bus/BusGone",
    }


TOKEN_REVOCATION = f"{ABI}iam/TokenRevocation"
MANIFEST_SUBMITTED = f"{ABI}iam/ManifestSubmitted"


def test_the_audit_shows_iams_sign_outs_and_manifests_beside_the_changes(monkeypatch) -> None:
    """#1868: core's iam/TokenRevocation and iam/ManifestSubmitted are the Administration filter's:
    listed in its types, read in its view of the log."""
    from types import SimpleNamespace

    from naas_abi.apps.nexus.apps.api.app.api.endpoints import admin
    from naas_abi_core.services.iam.ontologies.modules.IAMEventOntology import (
        ManifestSubmitted,
        TokenRevocation,
    )

    monkeypatch.setattr(
        admin,
        "_registered_event_types",
        lambda: {
            KEY_VALUE_SET: "KeyValueSet",
            TOKEN_REVOCATION: "TokenRevocation",
            MANIFEST_SUBMITTED: "ManifestSubmitted",
        },
    )
    stored = [
        SimpleNamespace(
            event_type=TOKEN_REVOCATION, count=1, last_seq=5, last_timestamp="2026-12-09"
        )
    ]
    monkeypatch.setattr(admin, "_event_service", lambda: _FakeEvents([], stored))
    client = _client(superadmin=True, auth_service=AsyncMock())

    body = client.get("/api/admin/audit/events/types").json()
    assert [(t["uri"], t["label"], t["count"]) for t in body] == [
        (MANIFEST_SUBMITTED, "ManifestSubmitted", 0),
        (TOKEN_REVOCATION, "TokenRevocation", 1),
    ]

    def numbered(seq, event):
        event._seq = seq
        return event

    events = _FilteringEvents(
        [
            _log(1, actor_user_id="usr_a"),
            numbered(2, TokenRevocation(principal_id="usr_b", actor_id="usr_a")),
            numbered(3, ManifestSubmitted(principal_id="sa_module", actor_id="sa_module")),
        ]
    )
    _engine_with(monkeypatch, events)
    recent = client.get("/api/admin/audit/events/recent")
    assert recent.status_code == 200, recent.text
    assert [e["_seq"] for e in recent.json()] == [2, 3]


class _StoredLog:
    """Stored records read as a frame's summary reads them, its filter applied."""

    def __init__(self, rows):
        self.rows = rows
        self.asked: dict = {}

    def query_stored_stream(self, **kwargs):
        from contextlib import contextmanager

        from naas_abi_core.services.event.EventFilter import matches

        self.asked = kwargs
        kept = [
            row
            for row in self.rows
            if (kwargs.get("event_type") in (None, row.event_type))
            and matches({}, kwargs.get("filter") or {}, event_type=row.event_type)
        ]

        @contextmanager
        def block():
            yield iter(kept)

        return block()


def test_the_audit_summary_sums_only_the_administration_changes(monkeypatch) -> None:
    import json
    from types import SimpleNamespace

    from naas_abi.apps.nexus.apps.api.app.api.endpoints import admin

    def row(event_type: str):
        return SimpleNamespace(
            event_type=event_type,
            timestamp="2026-12-08T11:30:00+00:00",
            payload=json.dumps({"actor_id": "usr_a"}).encode(),
        )

    log = _StoredLog([row(POLICY_CHANGE), row(KEY_VALUE_SET), row(OTHER_CHANGE)])
    monkeypatch.setattr(admin, "_event_service", lambda: log)

    async def name(_actors):
        return None

    monkeypatch.setattr(admin, "_name_actors", name)
    monkeypatch.setattr(admin, "_name_workspaces", name)
    client = _client(superadmin=True, auth_service=AsyncMock())
    frame = {"since": "2026-12-08T11:00:00Z", "until": "2026-12-08T12:00:00Z"}

    def total(path: str = "/api/admin/audit/events/summary", **params) -> int:
        response = client.get(path, params={**frame, **params})
        assert response.status_code == 200, response.text
        return response.json()["total"]

    assert total() == 2
    assert total(event_class=KEY_VALUE_SET) == 0
    assert total(event_class=POLICY_CHANGE) == 1
    assert total("/api/admin/events/summary") == 3


def test_the_audit_live_stream_sends_only_the_administration_changes(monkeypatch) -> None:
    log = _LiveLog(_audit_events(), opened_at=0)

    frames = _live_frames(
        monkeypatch, log, f"after_seq=0&type={KEY_VALUE_SET}", path="/api/admin/audit/events"
    )
    assert [e["_seq"] for f in frames if f["type"] == "events" for e in f["events"]] == []

    frames = _live_frames(monkeypatch, log, "after_seq=0", path="/api/admin/audit/events")
    assert [e["_seq"] for f in frames if f["type"] == "events" for e in f["events"]] == [2, 4]


# -- Activity ↔ Permissions (#1869): what each action emits, what authorized an event ------

ABI = "http://ontology.naas.ai/abi/"
KV_SET = f"{ABI}keyvalue/KeyValueSet"


class _ActionRecords:
    """The engine's event service as the bridge routes read it: its stored types, and the
    stored records its filter matches, within the times asked."""

    def __init__(self, rows=(), stored_types=()):
        self.rows = list(rows)
        self.stored_types = list(stored_types)
        self.asked: list[dict] = []

    def event_types(self):
        return self.stored_types

    def query_stored(self, **kwargs):
        import json

        from naas_abi_core.services.event.EventFilter import matches

        self.asked.append(kwargs)
        since, until = kwargs.get("since_timestamp"), kwargs.get("until_timestamp")
        kept = [
            row
            for row in self.rows
            if matches(json.loads(row.payload), kwargs["filter"], event_type=row.event_type)
            and (since is None or row.timestamp >= since)
            and (until is None or row.timestamp <= until)
        ]
        kept.sort(key=lambda row: row.seq, reverse=True)
        return kept[: kwargs.get("limit")]


def _stored(seq: int, event_type: str, at: str, **fields):
    import json
    from types import SimpleNamespace

    return SimpleNamespace(
        id=f"{ABI}event/{seq}",
        event_type=event_type,
        seq=seq,
        timestamp=at,
        payload=json.dumps({"created_at": at, **fields}).encode(),
    )


def test_the_bridge_routes_are_superadmin_only() -> None:
    client = _client(superadmin=False, auth_service=AsyncMock())

    assert client.get("/api/admin/events/emits").status_code == 403
    assert (
        client.get("/api/admin/events/authorization", params={"trace_id": "t"}).status_code == 403
    )
    assert (
        client.get("/api/admin/audit/events/authorization", params={"trace_id": "t"}).status_code
        == 403
    )


def test_emits_names_each_actions_events_without_reading_the_log(monkeypatch) -> None:
    from naas_abi.apps.nexus.apps.api.app.api.endpoints import admin

    def no_log():
        raise AssertionError("the event log is not read")

    monkeypatch.setattr(admin, "_event_service", no_log)
    client = _client(superadmin=True, auth_service=AsyncMock())

    response = client.get("/api/admin/events/emits", params={"service": ["keyvalue", "module"]})

    assert response.status_code == 200, response.text
    body = response.json()
    assert "counted" not in body
    assert {a["action"].split(":")[0] for a in body["actions"]} == {"keyvalue", "module"}
    by_action = {a["action"]: a for a in body["actions"]}
    assert KV_SET in by_action["keyvalue:Set"]["events"]
    assert by_action["keyvalue:Get"]["events"] == []
    assert by_action["module:UseAgent"]["resource_types"] == ["agent"]
    types = {t["event_type"]: t for t in body["types"]}
    assert types[KV_SET]["label"] == "KeyValueSet"
    assert "count" not in types[f"{ABI}agent/AgentInvocationCompleted"]


def test_the_authorization_of_an_event_is_its_traces_record_of_an_action_it_realizes(
    monkeypatch,
) -> None:
    from naas_abi.apps.nexus.apps.api.app.api.endpoints import admin

    at = "2026-12-09T10:00:00+00:00"
    events = _ActionRecords(
        [
            _stored(1, f"{ABI}ActionPerformed", at, trace_id="t1", action_name="nexus:PutFile"),
            _stored(
                2,
                f"{ABI}ActionPerformed",
                at,
                trace_id="t1",
                span_id="s1",
                action_name="keyvalue:Set",
                policy_id="p-kv",
                principal_id="usr_a",
                resource_name="abi:keyvalue:key/a",
            ),
            # Another trace, and a record two hours before: neither is read.
            _stored(3, f"{ABI}ActionPerformed", at, trace_id="t2", action_name="keyvalue:Set"),
            _stored(
                4,
                f"{ABI}ActionPerformed",
                "2026-12-09T08:00:00+00:00",
                trace_id="t1",
                action_name="keyvalue:Delete",
            ),
            # The event itself, not one of IAM's records.
            _stored(5, KV_SET, at, trace_id="t1"),
        ]
    )
    monkeypatch.setattr(admin, "_event_service", lambda: events)
    client = _client(superadmin=True, auth_service=AsyncMock())

    response = client.get(
        "/api/admin/events/authorization",
        params={"trace_id": "t1", "span_id": "s1", "event_type": KV_SET, "at": at},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["available"] is True
    assert "keyvalue:Set" in body["realizes"]
    assert [(r["action"], r["match"]) for r in body["records"]] == [
        ("keyvalue:Set", "action"),
        ("nexus:PutFile", "trace"),
    ]
    first = body["records"][0]
    assert (first["policy_id"], first["principal_id"], first["resource"]) == (
        "p-kv",
        "usr_a",
        "abi:keyvalue:key/a",
    )
    # One read: the two record types of the trace, an hour around the event, newest first.
    assert len(events.asked) == 1
    asked = events.asked[0]
    assert (asked["since_timestamp"], asked["until_timestamp"]) == (
        "2026-12-09T09:00:00+00:00",
        "2026-12-09T11:00:00+00:00",
    )
    assert asked["newest_first"] is True and asked["limit"] == 200


def test_an_event_nothing_authorized_on_record_answers_no_record(monkeypatch) -> None:
    from naas_abi.apps.nexus.apps.api.app.api.endpoints import admin

    events = _ActionRecords([])
    monkeypatch.setattr(admin, "_event_service", lambda: events)
    client = _client(superadmin=True, auth_service=AsyncMock())

    body = client.get("/api/admin/events/authorization", params={"trace_id": "t9"}).json()
    assert (body["records"], body["realizes"], body["available"]) == ([], [], True)
    assert (
        client.get(
            "/api/admin/events/authorization", params={"trace_id": "t9", "at": "soon"}
        ).status_code
        == 422
    )
    assert client.get("/api/admin/events/authorization").status_code == 422

    monkeypatch.setattr(admin, "_event_service", lambda: None)
    assert (
        client.get("/api/admin/events/authorization", params={"trace_id": "t9"}).json()["available"]
        is False
    )


def test_the_audits_authorization_answers_for_an_administration_change_only(monkeypatch) -> None:
    from naas_abi.apps.nexus.apps.api.app.api.endpoints import admin
    from naas_abi.apps.nexus.apps.api.app.services.event_log.scope import EventScope

    change = f"{ABI}iam/PolicyChange"
    at = "2026-12-09T10:00:00+00:00"
    events = _ActionRecords(
        [_stored(1, f"{ABI}ActionPerformed", at, trace_id="t1", action_name="iam:CreatePolicy")]
    )
    monkeypatch.setattr(admin, "_event_service", lambda: events)
    monkeypatch.setattr(admin, "audit_scope", lambda: EventScope("audit", (change,)))
    client = _client(superadmin=True, auth_service=AsyncMock())

    def records(**params) -> list[str]:
        response = client.get("/api/admin/audit/events/authorization", params=params)
        assert response.status_code == 200, response.text
        return [r["action"] for r in response.json()["records"]]

    assert records(trace_id="t1", event_type=change) == ["iam:CreatePolicy"]
    # Outside the audit's types, or no type named: nothing is read.
    assert records(trace_id="t1", event_type=KV_SET) == []
    assert records(trace_id="t1") == []
    assert len(events.asked) == 1
