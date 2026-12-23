"""The Slides agent's tools, bound at the chat boundary (#2206): they run on the
agent's thread and reach the event loop for the workspace's repository, its theme
and IAM, as the signed-in user, on a real IAM and git on disk."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import User
from naas_abi.apps.nexus.apps.api.app.models import WorkspaceModel
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.testing import (
    code_iam,
    principal_of,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.names import SERVICE, WORKSPACE
from naas_abi.apps.nexus.apps.api.app.services.slides.agent import AgentSlides, bind_agent_slides
from naas_abi.apps.nexus.slides.testing import CleanBrowser
from naas_abi.tools import slides_tools as tools_module
from naas_abi_core.engine.call_context import (
    CallContext,
    service_account,
    use_call_context,
    user,
)
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.services.agent.context import agent_user_id, slides_active_slug
from naas_abi_core.services.source_control.adapters.secondary.LocalGitAdapter import (
    LocalGitAdapter,
)
from naas_abi_core.services.source_control.SourceControlService import (
    SourceControlService,
)
from sqlalchemy import select


def _tool(name: str, **args: Any) -> dict[str, Any]:
    return next(t for t in tools_module.slides_tools() if t.name == name).invoke(args)


@pytest.mark.asyncio
async def test_the_agent_writes_as_the_user_through_the_chat_binding(nexus_db, tmp_path) -> None:
    with code_iam() as nexus:
        async with nexus_db() as session:
            session.add(
                WorkspaceModel(
                    id="ws-1",
                    name="ws-1",
                    slug="team-ws-1",
                    owner_id="owner",
                    organization_id="org-1",
                )
            )
            await session.commit()
        sc = SourceControlService(LocalGitAdapter(repos_root=str(tmp_path / "git")))
        sc.set_services(IEngine.Services(iam=nexus.iam))
        app = SimpleNamespace(
            state=SimpleNamespace(source_control=sc, slides_browser=CleanBrowser())
        )

        async def turn(user_id: str, *calls: tuple[str, dict[str, Any]]) -> list[dict[str, Any]]:
            """One chat turn of ``user_id``: bound on the loop, the tools on a thread."""
            context = CallContext(
                principal=service_account("api"),
                on_behalf_of=user(principal_of(nexus, user_id)),
                container=nexus.iam.container(SERVICE, WORKSPACE, "ws-1"),
            )
            with use_call_context(context):
                tools_module._forget_active_slugs()
                agent_user_id.set(user_id)
                slides_active_slug.set(None)
                bound = bind_agent_slides(
                    app,
                    User.model_construct(id=user_id, email=f"{user_id}@example.com", name=user_id),
                    "ws-1",
                )
                assert isinstance(bound, AgentSlides)
                bound._sessions = nexus_db  # the test's database
                return await asyncio.to_thread(lambda: [_tool(n, **a) for n, a in calls])

        created, added, outline = await turn(
            "member",
            ("create_deck", {"title": "Board review", "theme": None}),
            (
                "add_slide",
                {
                    "layout": "one-column",
                    "after": None,
                    "slots": '{"title": "Results", "body": "Up."}',
                    "notes": None,
                },
            ),
            ("read_deck", {}),
        )
        assert created["ok"], created
        assert added["ok"] and added["slide_id"] == "s2", added
        assert [s["id"] for s in outline["slides"]] == ["s1", "s2"]
        # The first deck made the workspace's Code repository, recorded as its own.
        async with nexus_db() as session:
            row = (
                await session.execute(select(WorkspaceModel).where(WorkspaceModel.id == "ws-1"))
            ).scalar_one()
        assert row.coding_default_repo_id == "abi/team-ws-1"

        # A viewer's agent reads the deck but IAM refuses its writes.
        opened, refused = await turn(
            "viewer",
            ("open_deck", {"slug": "board-review"}),
            ("set_slots", {"slide_id": "s2", "slots": '{"title": "Mine"}', "notes": None}),
        )
        assert opened["ok"], opened
        assert refused["ok"] is False
        assert "permission" in refused["error"].lower()
