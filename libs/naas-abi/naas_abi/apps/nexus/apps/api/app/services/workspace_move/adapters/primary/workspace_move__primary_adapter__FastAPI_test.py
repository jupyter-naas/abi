"""The move routes (#1859) on a real IAM and SQLite: the plan, the move, each refusal
with its status, and a step that fails."""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
    User,
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.core.database import get_db
from naas_abi.apps.nexus.apps.api.app.models import WorkspaceModel
from naas_abi.apps.nexus.apps.api.app.services.workspace_move.adapters.secondary.local import (
    MOVED_EVENT,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_move.adapters.secondary.sql import (
    WorkspaceMoveRowsSql,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_move.handlers import router
from naas_abi.apps.nexus.apps.api.app.services.workspace_move.service_test import (
    O1,
    O2,
    O3,
    WS,
    FakeActivityLog,
    World,
    _database,
    _state,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker


@pytest_asyncio.fixture
async def sessions(tmp_path) -> AsyncIterator[async_sessionmaker]:
    async with _database("sqlite", tmp_path) as engine:
        yield async_sessionmaker(engine, expire_on_commit=False)


@pytest_asyncio.fixture
async def world(nexus_iam, sessions) -> World:
    found = World(nexus_iam)
    await found.rows(sessions)
    return found


class Api:
    def __init__(self, sessions: async_sessionmaker) -> None:
        self.sessions = sessions
        self.log = FakeActivityLog()
        self.user = "boss"
        app = FastAPI()
        app.include_router(router, prefix="/api/workspaces")
        app.state.activity_log_service = self.log

        async def db() -> AsyncIterator:
            async with sessions() as session:
                yield session

        app.dependency_overrides[get_db] = db
        app.dependency_overrides[get_current_user_required] = lambda: User.model_construct(
            id=self.user, email=f"{self.user}@example.org", name=self.user
        )
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        )

    async def plan(self, to: str, *, user: str = "boss", workspace: str = WS) -> httpx.Response:
        self.user = user
        return await self.client.get(
            f"/api/workspaces/{workspace}/move", params={"organization_id": to}
        )

    async def move(
        self, to: str, *, user: str = "boss", workspace: str = WS, keep: list[str] | None = None
    ) -> httpx.Response:
        self.user = user
        body: dict = {"organization_id": to}
        if keep is not None:
            body["keep"] = keep
        return await self.client.post(f"/api/workspaces/{workspace}/move", json=body)

    async def organization_of(self, workspace: str = WS) -> str | None:
        async with self.sessions() as db:
            return await db.scalar(
                select(WorkspaceModel.organization_id).where(WorkspaceModel.id == workspace)
            )


@pytest_asyncio.fixture
async def api(sessions, world) -> AsyncIterator[Api]:
    found = Api(sessions)
    async with found.client:
        yield found


async def test_the_plan_says_what_the_move_changes(api, world):
    response = await api.plan(O2)
    assert response.status_code == 200
    plan = response.json()
    assert plan["allowed"] is True and plan["blockers"] == []
    assert plan["from_organization"] == O1 and plan["to_organization"] == O2
    assert {"section": "org_files", "item": "read"} in plan["dropped"]
    assert [i["id"] for i in plan["invitations"]] == ["inv-ws", "inv-both"]
    assert plan["skills_kept"] == [{"id": "sk-1", "name": "Quote"}]
    assert plan["losing"] == [
        {"user_id": "half", "name": "Half", "email": "half@example.org", "role": "admin"}
    ]
    assert await api.organization_of() == O1


@pytest.mark.parametrize(
    "user, to, workspace, status, reason",
    [
        ("half", O2, WS, 403, "forbidden"),  # admin of org-1 only
        ("stranger", O2, WS, 404, "unknown_workspace"),  # does not see ws-1
        ("boss", O2, "ws-none", 404, "unknown_workspace"),
        ("root", "org-gone", WS, 404, "unknown_organization"),
        ("boss", O1, WS, 409, "same_organization"),
        ("root", O3, WS, 409, "organization_not_ready"),
    ],
)
async def test_each_refusal_has_its_status(api, world, user, to, workspace, status, reason):
    before = await _state(world, api.sessions)
    for response in (
        await api.plan(to, user=user, workspace=workspace),
        await api.move(to, user=user, workspace=workspace),
    ):
        assert response.status_code == status
        assert response.json()["detail"]["reason"] == reason
    assert await _state(world, api.sessions) == before
    assert api.log.events == []


async def test_the_move_is_made_and_recorded(api, world):
    response = await api.move(O2)
    assert response.status_code == 200
    body = response.json()
    assert (body["from_organization"], body["to_organization"]) == (O1, O2)
    assert await api.organization_of() == O2
    assert [e.event_type for e in api.log.events] == [MOVED_EVENT]
    # Its plan now says it is there.
    assert (await api.plan(O2)).json()["detail"]["reason"] == "same_organization"


@pytest.mark.parametrize("keep, kept", [(None, ["half"]), ([], []), (["half"], ["half"])])
async def test_the_move_keeps_whom_it_is_asked_to(api, world, keep, kept):
    response = await api.move(O2, keep=keep)
    assert response.status_code == 200
    assert response.json()["kept"] == kept
    assert api.log.events[0].attributes["kept"] == kept


async def test_the_platform_admin_moves_it(api, world):
    assert (await api.move(O2, user="root")).status_code == 200
    assert await api.organization_of() == O2


async def test_a_failed_step_is_a_500_and_changes_nothing(api, world, monkeypatch):
    before = await _state(world, api.sessions)

    async def broken(self, workspace_id, at):
        raise RuntimeError("the database went away")

    monkeypatch.setattr(WorkspaceMoveRowsSql, "end_views", broken)
    response = await api.move(O2)
    assert response.status_code == 500
    assert response.json()["detail"]["reason"] == "move_failed"
    assert "went away" not in response.text
    assert await _state(world, api.sessions) == before
