from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

import pytest
from naas_abi.apps.nexus.apps.api.app.services.tasks.adapters.secondary import (
    postgres as tasks_postgres,
)


@pytest.mark.asyncio
async def test_assignable_members_are_the_ones_iam_lists(monkeypatch) -> None:
    """Who may be assigned is who IAM lists in the workspace (its own members, then
    its organization's owners and admins), through the workspace service: the
    workspace adapter keeps no members any more."""
    session = object()
    seen: dict[str, Any] = {}

    class Service:
        def __init__(self, adapter: Any) -> None:
            seen["db"] = adapter.db

        async def list_workspace_members(
            self, workspace_id: str, *, with_roles: bool = True
        ) -> list[Any]:
            seen["workspace_id"], seen["with_roles"] = workspace_id, with_roles
            return [
                SimpleNamespace(user_id="u-member"),
                SimpleNamespace(user_id="u-org-admin"),
            ]

    @asynccontextmanager
    async def factory():
        yield session

    monkeypatch.setattr(tasks_postgres, "WorkspaceService", Service)

    ids = await tasks_postgres.PostgresTasksMemberDirectory(factory).member_ids("ws-1")

    assert ids == {"u-member", "u-org-admin"}
    assert seen == {"db": session, "workspace_id": "ws-1", "with_roles": False}
