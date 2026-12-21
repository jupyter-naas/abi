from datetime import UTC, datetime
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
from naas_abi.apps.nexus.apps.api.app.services.analytics.adapters.primary import (
    analytics__primary_adapter__usage as usage,
)
from naas_abi.apps.nexus.apps.api.app.services.analytics.port import (
    ActivityFacets,
    ActivityFeed,
    ActivityFilter,
    ActivityFilters,
    UsageResponse,
)
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
    get_current_user,
)


def _client(calls: list) -> tuple[FastAPI, TestClient]:
    class Service:
        async def usage(self, user_id, period, timezone, selection, *, limit, offset):
            calls.append((user_id, period, timezone, selection, limit, offset))
            return UsageResponse(
                timezone=timezone,
                period_start="2026-01-01",
                total_events=0,
                page_views=0,
                top_page=None,
                days=[],
                filters=ActivityFilters(),
                facets=ActivityFacets(categories=[], outcomes=[], types=[]),
                feed=ActivityFeed(total=0, offset=offset, limit=limit, events=[]),
            )

    app = FastAPI()
    app.include_router(usage.router, prefix="/api/auth")
    app.dependency_overrides[usage.get_usage_service] = Service
    return app, TestClient(app)


def test_usage_uses_only_the_authenticated_account(monkeypatch) -> None:
    calls: list = []
    app, client = _client(calls)
    app.dependency_overrides[get_current_user] = lambda: None
    assert client.get("/api/auth/usage").status_code == 401
    # Even an administrator cannot select another account through request parameters.
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id="alice", is_superadmin=True
    )
    response = client.get(
        "/api/auth/usage?period=this_year&timezone=Europe/Paris&user_id=bob&workspace_id=ws-b"
    )
    assert response.status_code == 200
    assert [c[:3] for c in calls] == [("alice", "this_year", "Europe/Paris")]
    assert client.get("/api/auth/usage?timezone=not-a-zone").status_code == 422
    assert client.get("/api/auth/usage?period=today").status_code == 422
    monkeypatch.setattr(usage, "current_view", lambda: SimpleNamespace(ends_at=datetime.now(UTC)))
    assert client.get("/api/auth/usage").status_code == 403
    assert len(calls) == 1


def test_usage_filters_default_to_own_actions_and_are_checked() -> None:
    calls: list = []
    app, client = _client(calls)
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id="alice")
    assert client.get("/api/auth/usage").status_code == 200
    assert calls[-1][3] == ActivityFilter(categories=("interaction", "activity"))
    query = (
        "/api/auth/usage?categories=all&types=http://x/A|kind&types=http://x/B"
        "&outcomes=denied,failure&limit=20&offset=40"
    )
    assert client.get(query).status_code == 200
    assert calls[-1][3:] == (
        ActivityFilter(
            categories=(), types=("http://x/A|kind", "http://x/B"), outcomes=("denied", "failure")
        ),
        20,
        40,
    )
    assert client.get("/api/auth/usage?categories=secret").status_code == 422
    assert client.get("/api/auth/usage?outcomes=maybe").status_code == 422
    assert client.get("/api/auth/usage?limit=1000").status_code == 422
    assert len(calls) == 2
