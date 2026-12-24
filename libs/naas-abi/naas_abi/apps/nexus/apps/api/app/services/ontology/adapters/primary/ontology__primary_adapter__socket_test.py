from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from naas_abi.apps.nexus.apps.api.app.services.graph.testing import knowledge_team
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.ontology.adapters.primary import (
    ontology__primary_adapter__FastAPI as http,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.adapters.primary import (
    ontology__primary_adapter__socket as socket_adapter,
)
from naas_abi.apps.nexus.apps.api.app.services.ontology.adapters.secondary.ontology_versions_socket import (  # noqa: E501
    ontology_room,
)
from naas_abi.apps.nexus.apps.api.app.services.registry import ServiceRegistry
from naas_abi.apps.nexus.apps.api.app.services.websocket import runtime

ZOO = "https://example.org/ontologies/ws-1/zoo"
FARM = "https://example.org/ontologies/ws-2/farm"
MODULE_FILE = "naas_abi/ontologies/Person.ttl"


@pytest.fixture
def team():
    """Readers of ``ws-1`` with the ontology feature on (``knowledge_team``)."""
    with knowledge_team() as nexus:
        yield nexus


class _Session:
    def __init__(self, session: dict):
        self._session = session

    async def __aenter__(self) -> dict:
        return self._session

    async def __aexit__(self, *_exc) -> bool:
        return False


@pytest.fixture
def world(monkeypatch):
    """A workspace that reads two created ontologies and a module file; a socket per user."""
    sessions: dict[str, dict] = {}
    monkeypatch.setattr(runtime.sio, "session", lambda sid: _Session(sessions[sid]))
    rooms = SimpleNamespace(enter=AsyncMock(), leave=AsyncMock())
    monkeypatch.setattr(runtime.sio, "enter_room", rooms.enter)
    monkeypatch.setattr(runtime.sio, "leave_room", rooms.leave)
    monkeypatch.setattr(
        http, "_catalog_refs_for_workspace", AsyncMock(return_value=[ZOO, FARM, MODULE_FILE])
    )
    files = [SimpleNamespace(path=path) for path in (ZOO, FARM, MODULE_FILE)]
    history = SimpleNamespace(
        latest=AsyncMock(side_effect=lambda iris: {iri: 7 for iri in iris if iri == ZOO})
    )
    ontology = SimpleNamespace(list_ontology_files=AsyncMock(return_value=files), history=history)
    monkeypatch.setattr(
        ServiceRegistry, "instance", classmethod(lambda cls: SimpleNamespace(ontology=ontology))
    )

    def connect(user_id: str) -> str:
        sessions[f"sid-{user_id}"] = {"user_id": user_id}
        return f"sid-{user_id}"

    return SimpleNamespace(sessions=sessions, rooms=rooms, connect=connect, history=history)


@pytest.mark.asyncio
@pytest.mark.parametrize("user", ["viewer", "member", "admin", "owner"])
async def test_a_reader_follows_the_created_ontologies_of_the_workspace(
    team: NexusIam, world, user: str
) -> None:
    sid = world.connect(user)

    answer = await socket_adapter.follow_ontologies(sid, {"workspace_id": "ws-1"})

    assert answer == {"workspace_id": "ws-1", "versions": {ZOO: 7}}
    entered = {call.args[1] for call in world.rooms.enter.await_args_list}
    assert entered == {ontology_room(ZOO), ontology_room(FARM)}


@pytest.mark.asyncio
async def test_a_stranger_follows_nothing(team: NexusIam, world) -> None:
    sid = world.connect("stranger")

    answer = await socket_adapter.follow_ontologies(sid, {"workspace_id": "ws-1"})

    assert answer == {"workspace_id": "ws-1", "versions": {}}
    world.rooms.enter.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_denied_history_is_not_followed(team: NexusIam, world) -> None:
    team.deny(
        "member",
        ["nexus:ListOntologyVersions"],
        ["${scope}/nexus:ontology/*farm"],
        team.workspace("org-1", "ws-1"),
    )
    sid = world.connect("member")

    await socket_adapter.follow_ontologies(sid, {"workspace_id": "ws-1"})

    entered = {call.args[1] for call in world.rooms.enter.await_args_list}
    assert entered == {ontology_room(ZOO)}


@pytest.mark.asyncio
async def test_following_another_workspace_leaves_the_rooms_of_the_first(
    team: NexusIam, world, monkeypatch
) -> None:
    sid = world.connect("member")
    await socket_adapter.follow_ontologies(sid, {"workspace_id": "ws-1"})
    monkeypatch.setattr(socket_adapter, "followed_ontologies", AsyncMock(return_value=[ZOO]))
    world.rooms.enter.reset_mock()

    await socket_adapter.follow_ontologies(sid, {"workspace_id": "ws-2"})

    world.rooms.leave.assert_awaited_once_with(sid, ontology_room(FARM))
    world.rooms.enter.assert_not_awaited()
    assert world.sessions[sid]["ontologies"] == {ontology_room(ZOO)}


@pytest.mark.asyncio
async def test_follow_refuses_an_unsigned_socket_and_a_missing_workspace(world) -> None:
    world.sessions["anon"] = {}

    assert await socket_adapter.follow_ontologies("anon", {"workspace_id": "ws-1"}) == {
        "error": "unauthorized"
    }
    assert await socket_adapter.follow_ontologies("anon", {}) == {"error": "workspace_id required"}


@pytest.mark.asyncio
async def test_a_failing_catalog_joins_nothing(team: NexusIam, world, monkeypatch) -> None:
    monkeypatch.setattr(
        http, "_catalog_refs_for_workspace", AsyncMock(side_effect=RuntimeError("down"))
    )
    sid = world.connect("member")

    assert await socket_adapter.follow_ontologies(sid, {"workspace_id": "ws-1"}) == {
        "error": "unavailable"
    }
    world.rooms.enter.assert_not_awaited()
