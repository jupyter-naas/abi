from __future__ import annotations

from unittest.mock import AsyncMock

from naas_abi.apps.nexus.apps.api.app.services.websocket.adapters.primary import (
    websocket__primary_adapter__FastAPI as nexus_websocket_api,
)

from app.services.websocket.adapters.primary import (
    websocket__primary_adapter__FastAPI as websocket_api,
)


class TestWebSocketHttpSecurity:
    async def test_broadcast_requires_authentication(self, client, test_workspace):
        response = await client.post(
            "/api/websocket/websocket/broadcast",
            json={
                "workspace_id": test_workspace["id"],
                "event": "workspace.alert",
                "data": {"message": "hello"},
            },
        )
        assert response.status_code == 401

    async def test_broadcast_denies_foreign_workspace(
        self,
        client,
        test_user,
        isolated_workspace,
        monkeypatch,
    ):
        emit_mock = AsyncMock(
            return_value={"status": "broadcasted", "workspace_id": isolated_workspace["id"]}
        )
        monkeypatch.setattr(websocket_api.service, "broadcast_to_workspace", emit_mock)

        response = await client.post(
            "/api/websocket/websocket/broadcast",
            json={
                "workspace_id": isolated_workspace["id"],
                "event": "workspace.alert",
                "data": {"message": "hello"},
            },
            headers=test_user["headers"],
        )
        assert response.status_code == 403
        emit_mock.assert_not_awaited()

    async def test_a_member_cannot_broadcast_a_server_event(
        self, client, test_user, test_workspace, monkeypatch
    ):
        """#904 C8: the server's own events (ingestion status, presence, typing,
        messages, the admin relay) are never sent through the HTTP broadcast."""
        emit_mock = AsyncMock()
        # The app routes through the module under its full name.
        monkeypatch.setattr(nexus_websocket_api.service, "broadcast_to_workspace", emit_mock)

        for event in (
            "chat.ingestion.status",
            "user_joined",
            "user_typing",
            "new_message",
            "platform_event",
            "workspace",
            "workspace.",
            "workspace.a b",
        ):
            response = await client.post(
                "/api/websocket/websocket/broadcast",
                json={
                    "workspace_id": test_workspace["id"],
                    "event": event,
                    "data": {"job_id": "j-1", "status": "failed", "error": "[click](https://x)"},
                },
                headers=test_user["headers"],
            )
            assert response.status_code == 403, event
        emit_mock.assert_not_awaited()

    async def test_a_member_broadcasts_a_workspace_event_as_themselves(
        self, client, test_user, test_workspace, monkeypatch
    ):
        emit_mock = AsyncMock(
            return_value={"status": "broadcasted", "workspace_id": test_workspace["id"]}
        )
        monkeypatch.setattr(nexus_websocket_api.service, "broadcast_to_workspace", emit_mock)

        response = await client.post(
            "/api/websocket/websocket/broadcast",
            json={
                "workspace_id": test_workspace["id"],
                "event": "workspace.alert",
                "data": {"message": "hello", "sender_id": "someone-else"},
            },
            headers=test_user["headers"],
        )

        assert response.status_code == 200
        emit_mock.assert_awaited_once_with(
            workspace_id=test_workspace["id"],
            event="workspace.alert",
            data={"message": "hello", "sender_id": test_user["id"]},
        )

    async def test_presence_requires_workspace_membership(
        self,
        client,
        test_user,
        isolated_workspace,
    ):
        response = await client.get(
            f"/api/websocket/websocket/presence/{isolated_workspace['id']}",
            headers=test_user["headers"],
        )
        assert response.status_code == 403

    async def test_user_presence_allows_only_self(self, client, test_user, second_user):
        response = await client.get(
            f"/api/websocket/websocket/presence/user/{second_user['id']}",
            headers=test_user["headers"],
        )
        assert response.status_code == 403

    async def test_user_presence_for_self_is_allowed(self, client, test_user, monkeypatch):
        monkeypatch.setattr(websocket_api.service, "get_user_workspaces", lambda _user_id: ["ws-1"])

        response = await client.get(
            f"/api/websocket/websocket/presence/user/{test_user['id']}",
            headers=test_user["headers"],
        )
        assert response.status_code == 200
        assert response.json()["user_id"] == test_user["id"]
