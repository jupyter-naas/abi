"""``GET /api/workspaces/{id}/activity``: members only, each change shown to who may read
its resource, paged back in time. A real IAM decides (``knowledge_team``: ``ws-1`` and
``ws-2`` of ``org-1``, a user of each role in each, ``stranger``)."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from naas_abi.apps.nexus.apps.api.app.services.graph.adapters.secondary import graph_iam
from naas_abi.apps.nexus.apps.api.app.services.graph.testing import (
    acting_as_header,
    client,
    knowledge_team,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.names import nexus_resource
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.adapters.primary import (
    workspace_activity__primary_adapter__FastAPI as routes,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.adapters.secondary.iam_read_access import (  # noqa: E501
    IamReadAccess,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.adapters.secondary.memory import (  # noqa: E501
    InMemoryActivityStore,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.recorder import (
    get_activity_service,
)
from naas_abi.apps.nexus.apps.api.app.services.workspace_activity.service import (
    WorkspaceActivityService,
)
from naas_abi_core.engine.call_context import as_service_account

OURS, THEIRS = "urn:graph:ours", "urn:graph:theirs"


@pytest.fixture
def world() -> Iterator[tuple[NexusIam, WorkspaceActivityService]]:
    with knowledge_team() as nexus:
        ws1 = nexus.workspace("org-1", "ws-1")
        ws2 = nexus.workspace("org-1", "ws-2")
        with as_service_account("api"):
            nexus.iam.put_placement("triple_store", graph_iam.graph_id(OURS), ws1)
            nexus.iam.put_placement("triple_store", graph_iam.graph_id(THEIRS), ws2)
        yield nexus, WorkspaceActivityService(InMemoryActivityStore(), IamReadAccess())


def app_for(service: WorkspaceActivityService) -> FastAPI:
    app = FastAPI()
    app.include_router(routes.router, prefix="/api/workspaces")
    app.dependency_overrides[get_activity_service] = lambda: service
    return acting_as_header(app)


async def read(service: WorkspaceActivityService, user: str, workspace: str = "ws-1", **query):
    async with client(app_for(service), user) as http:
        return await http.get(f"/api/workspaces/{workspace}/activity", params=query)


@pytest.mark.parametrize(("user", "workspace"), [("stranger", "ws-1"), ("member2", "ws-1")])
async def test_only_the_workspaces_members_read_its_activity(world, user, workspace) -> None:
    _, service = world
    await service.record("ws-1", "created", "slides", "t-1", "Deck", actor_id="member")
    response = await read(service, user, workspace)
    assert response.status_code == 403


async def test_a_change_reads_with_its_resources_label(world) -> None:
    _, service = world
    await service.record(
        "ws-1", "created", "slides", "t-1", "Write spec", label="Write spec", actor_id="member"
    )
    await service.record("ws-1", "created", "slides", "t-2", "Older", actor_id="member")
    entries = (await read(service, "member")).json()["entries"]
    assert [(e["resource_id"], e["resource_label"]) for e in entries] == [
        ("t-2", ""),
        ("t-1", "Write spec"),
    ]


async def test_a_member_does_not_see_a_change_on_a_graph_they_cannot_read(world) -> None:
    _, service = world
    await service.record("ws-1", "updated", "graph", OURS, "Added 3 triples", actor_id="owner")
    await service.record("ws-1", "updated", "graph", THEIRS, "Cleared", actor_id="owner")
    response = await read(service, "member")
    assert response.status_code == 200
    [entry] = response.json()["entries"]
    assert (entry["resource_type"], entry["resource_id"], entry["summary"]) == (
        "graph",
        OURS,
        "Added 3 triples",
    )
    assert (entry["action"], entry["actor"]) == ("updated", "owner")
    # ws-2's member reads ws-2's graph, not this workspace's activity on it.
    assert (await read(service, "member2", "ws-2")).json()["entries"] == []


async def test_a_deny_on_one_deck_or_file_hides_its_changes(world) -> None:
    nexus, service = world
    ws1 = nexus.workspace("org-1", "ws-1")
    nexus.deny(
        "member",
        ["nexus:GetProject"],
        [nexus_resource("project", container=ws1, id=("slides", "secret"))],
        ws1,
    )
    nexus.deny(
        "member",
        ["nexus:GetFile"],
        [nexus_resource("file", container=ws1, id=("workspace", "hr", "pay.csv"))],
        ws1,
    )
    for kind, rid in (
        ("slides", "secret"),
        ("slides", "pitch"),
        ("file", "hr/pay.csv"),
        ("file", "docs/readme.md"),
        ("slides", "t-1"),
    ):
        await service.record("ws-1", "created", kind, rid, actor_id="owner")
    seen = {
        (e["resource_type"], e["resource_id"])
        for e in (await read(service, "member")).json()["entries"]
    }
    assert seen == {("slides", "pitch"), ("file", "docs/readme.md"), ("slides", "t-1")}
    owner = {
        (e["resource_type"], e["resource_id"])
        for e in (await read(service, "owner")).json()["entries"]
    }
    assert len(owner) == 5


async def test_this_page_and_paging_through_the_api(world) -> None:
    _, service = world
    for i in range(3):
        await service.record("ws-1", "created", "slides", f"t-{i}", actor_id="member")
    await service.record("ws-1", "updated", "graph", OURS, actor_id="member")
    first = (await read(service, "member", limit=2, resource_type="slides")).json()
    assert [e["resource_id"] for e in first["entries"]] == ["t-2", "t-1"]
    rest = await read(
        service, "member", limit=2, resource_type="slides", before=first["next_before"]
    )
    assert [e["resource_id"] for e in rest.json()["entries"]] == ["t-0"]
    assert rest.json()["next_before"] is None
    page = (await read(service, "member", resource_type="graph", resource_id=OURS)).json()
    assert [e["resource_id"] for e in page["entries"]] == [OURS]
    assert (await read(service, "member", resource_type="secret")).status_code == 400
    assert (await read(service, "member", before="nope")).status_code == 400
