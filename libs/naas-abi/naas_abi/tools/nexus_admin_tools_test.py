"""Unit tests for Nexus admin agent tools (authz + identity, no live DB)."""

from __future__ import annotations

from contextlib import ExitStack
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from naas_abi_core.services.agent.confirmation import confirmations_granted
from naas_abi_core.services.agent.context import agent_container, agent_user_id

from naas_abi.apps.nexus.apps.api.app.services.iam.names import workspace_container
from naas_abi.apps.nexus.apps.api.app.services.people.port import Grant, WorkspaceAccess
from naas_abi.tools import nexus_admin_tools as mod


def _tools_by_name() -> dict[str, Any]:
    return {t.name: t for t in mod.nexus_admin_tools()}


def test_tools_require_authenticated_user() -> None:
    token = agent_user_id.set(None)
    try:
        tools = _tools_by_name()
        result = tools["list_organizations"].invoke({})
        assert isinstance(result, dict)
        assert "error" in result
        assert "signed in" in result["error"].lower()
    finally:
        agent_user_id.reset(token)


def test_create_workspace_rejects_bad_slug() -> None:
    token = agent_user_id.set("user-admin")
    try:
        tools = _tools_by_name()
        result = tools["create_workspace"].invoke(
            {
                "name": "Bad",
                "slug": "Not A Slug",
                "organization_id": "org-1",
            }
        )
        assert result["error"]
        assert "slug" in result["error"].lower()
    finally:
        agent_user_id.reset(token)


def test_invite_workspace_member_requires_admin() -> None:
    user_token = agent_user_id.set("user-member")
    ws_token = agent_container.set(workspace_container(None, "ws-1"))
    tools = _tools_by_name()

    mock_ws = MagicMock()
    mock_ws.get_workspace_role = AsyncMock(return_value="member")
    mock_ws.invite_workspace_member = AsyncMock()

    async def fake_with_db(fn):  # type: ignore[no-untyped-def]
        return await fn(MagicMock())

    try:
        with (
            patch.object(mod, "_workspace_service", return_value=mock_ws),
            patch.object(mod, "_with_db", side_effect=fake_with_db),
        ):
            result = tools["invite_workspace_member"].invoke(
                {"email": "someone@naas.ai", "role": "member"}
            )
    finally:
        agent_user_id.reset(user_token)
        agent_container.reset(ws_token)

    assert result["error"]
    assert "owners/admins" in result["error"].lower()
    mock_ws.invite_workspace_member.assert_not_called()


def test_nexus_admin_tools_exported_names() -> None:
    names = sorted(t.name for t in mod.nexus_admin_tools())
    assert "create_workspace" in names
    assert "invite_workspace_member" in names
    assert "list_organization_members" in names
    assert "update_my_profile" in names
    assert len(names) >= 10


def test_update_my_profile_writes_organization_and_job_title() -> None:
    from datetime import datetime
    from unittest.mock import create_autospec

    from naas_abi.apps.nexus.apps.api.app.services.auth.port import AuthUserRecord
    from naas_abi.apps.nexus.apps.api.app.services.auth.service import AuthService

    token = agent_user_id.set("user-1")
    tools = _tools_by_name()
    # Autospec: a call that no longer matches AuthService.update_profile fails here.
    auth = create_autospec(AuthService, instance=True)
    auth.update_profile.return_value = AuthUserRecord(
        id="user-1",
        email="a@b.c",
        name="Alice",
        created_at=datetime(2026, 1, 1),
        organization="Acme",
        job_title="CTO",
        bio=None,
    )

    async def fake_with_db(fn):  # type: ignore[no-untyped-def]
        return await fn(MagicMock())

    try:
        with (
            patch.object(mod, "_auth_service", return_value=auth),
            patch.object(mod, "_with_db", side_effect=fake_with_db),
        ):
            result = tools["update_my_profile"].invoke(
                {"organization": " Acme ", "job_title": "CTO"}
            )
    finally:
        agent_user_id.reset(token)

    assert result["status"] == "updated"
    assert result["user"]["organization"] == "Acme"
    assert result["user"]["job_title"] == "CTO"
    auth.update_profile.assert_awaited_once_with(
        user_id="user-1",
        name=None,
        organization="Acme",
        job_title="CTO",
        bio=None,
    )


class _People:
    """The people service the tools call: records what it was asked."""

    def __init__(self, error: Exception | None = None) -> None:
        self.asked: list[dict[str, Any]] = []
        self.error = error

    async def create_or_link(self, **kwargs: Any) -> Any:
        from naas_abi.apps.nexus.apps.api.app.services.workspaces.people_port import (
            CreateOrLinkResult,
            PlatformUser,
            UserStatus,
        )

        self.asked.append(kwargs)
        if self.error is not None:
            raise self.error
        return CreateOrLinkResult(
            user=PlatformUser(
                "usr-9", kwargs["email"], None, UserStatus.ACTIVE, "builtin"
            ),
            created=False,
            provisioned=False,
            sign_in_email_sent=True,
            warning=None,
        )


def _invoke_with(
    people: Any,
    tool: str,
    args: dict[str, Any],
    *,
    limited: Any = None,
    confirmed: bool = True,
    **services: Any,
) -> Any:
    async def fake_with_db(fn):  # type: ignore[no-untyped-def]
        return await fn(MagicMock())

    limits = AsyncMock(return_value=limited)

    auth = MagicMock()
    auth.get_user = AsyncMock(return_value=MagicMock(email="me@naas.ai", name="Me"))
    services.setdefault("_workspace_service", _workspaces())
    token = agent_user_id.set("user-admin")
    ws_token = agent_container.set(workspace_container(None, "ws-1"))
    try:
        with ExitStack() as stack:
            if confirmed:
                stack.enter_context(confirmations_granted())
            stack.enter_context(
                patch.object(mod, "_people_service", return_value=people)
            )
            stack.enter_context(patch.object(mod, "_auth_service", return_value=auth))
            stack.enter_context(patch.object(mod, "_with_db", side_effect=fake_with_db))
            stack.enter_context(patch.object(mod, "_invite_limits", limits))
            for name, service in services.items():
                stack.enter_context(patch.object(mod, name, return_value=service))
            return _tools_by_name()[tool].invoke(args)
    finally:
        agent_user_id.reset(token)
        agent_container.reset(ws_token)


def _workspaces(role: str = "admin") -> MagicMock:
    ws = MagicMock()
    ws.get_workspace_role = AsyncMock(return_value=role)
    ws.get_workspace = AsyncMock(
        return_value=MagicMock(id="ws-1", organization_id="org-1")
    )
    return ws


def test_invite_workspace_member_links_or_creates_with_the_workspace_role_only() -> (
    None
):
    people = _People()

    out = _invoke_with(
        people,
        "invite_workspace_member",
        {"email": "Flo@Naas.ai", "workspace_id": "ws-1", "role": "viewer"},
        _workspace_service=_workspaces(),
    )

    assert out["status"] == "added"
    assert out["user"] == {
        "id": "usr-9",
        "email": "flo@naas.ai",
        "name": None,
        "status": "active",
    }
    assert "user_created" not in out and "created" not in out
    (asked,) = people.asked
    assert asked["grant"] == Grant(
        "org-1", level="viewer", workspaces=(WorkspaceAccess("ws-1", False),)
    )
    assert asked["by"].id == "user-admin"
    assert asked["organization_id"] == "org-1"


def test_invite_organization_member_gives_the_level_and_workspace() -> None:
    people = _People()
    org = MagicMock()
    org.get_organization_role = AsyncMock(return_value="admin")
    org.list_all_workspaces = AsyncMock(return_value=[MagicMock(id="ws-1")])
    org.get_organization_member = AsyncMock(return_value=None)

    out = _invoke_with(
        people,
        "invite_organization_member",
        {
            "organization_id": "org-1",
            "email": "a@naas.ai",
            "workspace_id": "ws-1",
            "workspace_role": "viewer",
        },
        _organization_service=org,
    )

    assert out["status"] == "added", out
    (asked,) = people.asked
    assert asked["grant"] == Grant(
        "org-1", level="viewer", workspaces=(WorkspaceAccess("ws-1", False),)
    )


def test_invite_organization_member_makes_an_org_admin_never_an_owner() -> None:
    people = _People()
    org = MagicMock()
    org.get_organization_role = AsyncMock(return_value="admin")
    org.list_all_workspaces = AsyncMock(return_value=[])
    org.get_organization_member = AsyncMock(return_value=None)

    admin = _invoke_with(
        people,
        "invite_organization_member",
        {"organization_id": "org-1", "email": "alice@example.com", "org_admin": True},
        _organization_service=org,
    )
    owner = _invoke_with(
        people,
        "invite_organization_member",
        {"organization_id": "org-1", "email": "bob@example.com", "role": "owner"},
        _organization_service=org,
    )

    assert admin["status"] == "added", admin
    (asked,) = people.asked
    assert asked["grant"] == Grant("org-1", org_admin=True)
    assert "no longer" in owner["error"]


def test_a_refusal_of_the_people_service_is_reported_not_raised() -> None:
    from naas_abi.apps.nexus.apps.api.app.services.people.port import AlreadyMemberError

    out = _invoke_with(
        _People(AlreadyMemberError("usr-9", "already")),
        "invite_workspace_member",
        {"email": "a@naas.ai", "workspace_id": "ws-1"},
        _workspace_service=_workspaces(),
    )

    assert out == {"error": "Already a member", "email": "a@naas.ai"}


def test_an_invitation_past_the_invite_limits_is_reported_and_nobody_is_asked() -> None:
    people = _People()

    out = _invoke_with(
        people,
        "invite_workspace_member",
        {"email": "a@naas.ai", "workspace_id": "ws-1"},
        limited={
            "error": "Too many attempts. Please try again in 5 minutes.",
            "email": "a@naas.ai",
        },
        _workspace_service=_workspaces(),
    )

    assert out["error"].startswith("Too many attempts")
    assert people.asked == []


def test_the_invite_limits_are_the_routes_own(monkeypatch) -> None:
    """The asking user's and the address's counters of the invite route, and the
    organization's day of invitation mail."""
    import asyncio

    from naas_abi.apps.nexus.apps.api.app.services import rate_limit

    seen: list[tuple[Any, ...]] = []

    async def counted(identifier, endpoint, *_args, engine=None, **_kwargs):
        seen.append((identifier, endpoint, engine))

    async def quota(organization_id, workspace_id, *, engine=None):
        seen.append(("quota", organization_id, workspace_id, engine))

    monkeypatch.setattr(rate_limit, "check_rate_limit", counted)
    monkeypatch.setattr(rate_limit, "check_invitation_mail_quota", quota)

    out = asyncio.run(
        mod._invite_limits(
            "user-admin",
            "a@naas.ai",
            endpoint="/api/workspaces/members/invite",
            organization_id="org-1",
            workspace_id="ws-1",
            engine="tool-engine",
        )
    )

    assert out is None
    assert seen == [
        ("user:user-admin", "/api/workspaces/members/invite", "tool-engine"),
        ("email:a@naas.ai", "/api/workspaces/members/invite", "tool-engine"),
        ("quota", "org-1", "ws-1", "tool-engine"),
    ]


# -- confirmation and the turn's scope (#908: C3, C12) ---------------------------------------------


def _org(role: str = "admin") -> MagicMock:
    org = MagicMock()
    org.get_organization_role = AsyncMock(return_value=role)
    org.update_member_role = AsyncMock(
        return_value={"user_id": "usr-2", "role": "admin"}
    )
    org.list_members = AsyncMock(return_value=[])
    org.list_all_workspaces = AsyncMock(return_value=[])
    return org


def _turn(**services: Any):  # type: ignore[no-untyped-def]
    """A chat turn of user-admin in ws-1 (org-1) that can ask for confirmations."""
    from naas_abi_core.services.agent.confirmation import (
        ConfirmationChannel,
        PendingConfirmations,
        agent_confirmation_channel,
    )

    async def fake_with_db(fn):  # type: ignore[no-untyped-def]
        return await fn(MagicMock())

    store = PendingConfirmations()
    channel = ConfirmationChannel(user_id="user-admin", thread_id="conv-1", store=store)
    services.setdefault("_workspace_service", _workspaces())
    stack = ExitStack()
    stack.enter_context(patch.object(mod, "_with_db", side_effect=fake_with_db))
    for name, service in services.items():
        stack.enter_context(patch.object(mod, name, return_value=service))
    tokens = [
        (agent_user_id, agent_user_id.set("user-admin")),
        (agent_container, agent_container.set(workspace_container(None, "ws-1"))),
        (agent_confirmation_channel, agent_confirmation_channel.set(channel)),
    ]

    def close() -> None:
        for var, token in reversed(tokens):
            var.reset(token)
        stack.close()

    return channel, store, close


def test_update_workspace_member_role_waits_for_the_users_confirmation() -> None:
    from naas_abi_core.services.agent.confirmation import (
        AWAITING_CONFIRMATION,
        run_confirmation,
    )

    ws = _workspaces()
    ws.update_workspace_member = AsyncMock(return_value=True)
    channel, store, close = _turn(_workspace_service=ws)
    try:
        out = _tools_by_name()["update_workspace_member_role"].invoke(
            {"user_id_to_update": "usr-2", "role": "admin"}
        )
        assert out["status"] == AWAITING_CONFIRMATION
        ws.update_workspace_member.assert_not_called()
        (asked,) = channel.drain()
        assert asked.tool == "update_workspace_member_role"
        assert "usr-2" in asked.summary and "admin" in asked.summary

        done = run_confirmation(
            out["confirmation_id"], user_id="user-admin", approve=True, store=store
        )
    finally:
        close()

    assert done["status"] == "done", done
    assert done["result"]["role"] == "admin"
    ws.update_workspace_member.assert_awaited_once_with(
        workspace_id="ws-1", user_id="usr-2", updates={"role": "admin"}, by="user-admin"
    )


def test_a_declined_role_change_changes_nothing() -> None:
    from naas_abi_core.services.agent.confirmation import run_confirmation

    ws = _workspaces()
    ws.update_workspace_member = AsyncMock(return_value=True)
    _, store, close = _turn(_workspace_service=ws)
    try:
        out = _tools_by_name()["update_workspace_member_role"].invoke(
            {"user_id_to_update": "usr-2", "role": "admin"}
        )
        declined = run_confirmation(
            out["confirmation_id"], user_id="user-admin", approve=False, store=store
        )
    finally:
        close()

    assert declined["status"] == "declined"
    ws.update_workspace_member.assert_not_called()


def test_every_membership_change_asks_first() -> None:
    from naas_abi_core.services.agent.confirmation import AWAITING_CONFIRMATION

    people = _People()
    org = _org()
    org.remove_member = AsyncMock(return_value=True)
    ws = _workspaces()
    ws.remove_workspace_member = AsyncMock(return_value=True)
    calls = {
        "invite_workspace_member": {"email": "a@evil.example", "admin": True},
        "remove_workspace_member": {"user_id_to_remove": "usr-2"},
        "update_workspace_member_role": {"user_id_to_update": "usr-2", "role": "admin"},
        "invite_organization_member": {"email": "a@evil.example", "org_admin": True},
        "remove_organization_member": {"user_id_to_remove": "usr-2"},
        "update_organization_member_role": {
            "user_id_to_update": "usr-2",
            "role": "admin",
        },
    }
    channel, _, close = _turn(
        _workspace_service=ws, _organization_service=org, _people_service=people
    )
    try:
        tools = _tools_by_name()
        for name, args in calls.items():
            out = tools[name].invoke(args)
            assert out.get("status") == AWAITING_CONFIRMATION, (name, out)
        asked = channel.drain()
    finally:
        close()

    assert [p.tool for p in asked] == list(calls)
    assert people.asked == []
    org.update_member_role.assert_not_called()
    org.remove_member.assert_not_called()
    ws.remove_workspace_member.assert_not_called()


def test_an_admin_tool_naming_another_organization_is_refused() -> None:
    org = _org()
    channel, _, close = _turn(_organization_service=org)
    try:
        tools = _tools_by_name()
        changed = tools["update_organization_member_role"].invoke(
            {"organization_id": "org-B", "user_id_to_update": "usr-2", "role": "admin"}
        )
        invited = tools["invite_organization_member"].invoke(
            {"organization_id": "org-B", "email": "a@evil.example", "org_admin": True}
        )
        listed = tools["list_organization_members"].invoke({"organization_id": "org-B"})
        asked = channel.drain()
    finally:
        close()

    for out in (changed, invited, listed):
        assert "own workspace's organization" in out["error"], out
    assert asked == []
    org.update_member_role.assert_not_called()
    org.list_members.assert_not_called()


def test_an_admin_tool_naming_another_workspace_is_refused() -> None:
    ws = _workspaces()
    ws.list_workspace_members = AsyncMock(return_value=[])
    channel, _, close = _turn(_workspace_service=ws)
    try:
        tools = _tools_by_name()
        invited = tools["invite_workspace_member"].invoke(
            {"email": "a@evil.example", "workspace_id": "ws-B", "admin": True}
        )
        listed = tools["list_workspace_members"].invoke({"workspace_id": "ws-B"})
        asked = channel.drain()
    finally:
        close()

    assert "own workspace only" in invited["error"]
    assert "own workspace only" in listed["error"]
    assert asked == []
    ws.list_workspace_members.assert_not_called()


def test_a_member_who_may_not_change_roles_is_refused_before_anyone_is_asked() -> None:
    channel, _, close = _turn(_workspace_service=_workspaces(role="member"))
    try:
        out = _tools_by_name()["update_workspace_member_role"].invoke(
            {"user_id_to_update": "usr-2", "role": "admin"}
        )
        asked = channel.drain()
    finally:
        close()

    assert "owners/admins" in out["error"]
    assert asked == []


def test_a_turn_with_no_workspace_manages_nobody() -> None:
    token = agent_user_id.set("user-admin")
    try:
        out = _tools_by_name()["list_workspace_members"].invoke(
            {"workspace_id": "ws-1"}
        )
    finally:
        agent_user_id.reset(token)
    assert "no workspace" in out["error"]


def test_a_limited_credential_reads_no_organization_membership() -> None:
    """C12: a coding agent's key (scoped to its workspace) on /v1 cannot list the
    members and emails of the user's organizations, nor change any membership."""
    from dataclasses import replace

    from naas_abi_core.engine.call_context import current_call_context, use_call_context

    org = _org()
    org.list_organizations = AsyncMock(return_value=[])
    _, _, close = _turn(_organization_service=org)
    try:
        # The key's user, with the key's limit.
        scoped = replace(
            current_call_context(),
            scope=({"effect": "Allow", "actions": ["*"], "resources": ["ws-1"]},),
        )
        with use_call_context(scoped):
            tools = _tools_by_name()
            outs = {
                "list_organization_members": tools["list_organization_members"].invoke(
                    {}
                ),
                "list_organizations": tools["list_organizations"].invoke({}),
                "list_workspaces": tools["list_workspaces"].invoke({}),
                "update_workspace_member_role": tools[
                    "update_workspace_member_role"
                ].invoke({"user_id_to_update": "usr-2", "role": "admin"}),
            }
    finally:
        close()

    for name, out in outs.items():
        assert "credential with a limit" in out["error"], (name, out)
    org.list_members.assert_not_called()
    org.list_organizations.assert_not_called()


def test_the_invite_limits_are_counted_on_the_tools_own_engine() -> None:
    """The tool runs in ``asyncio.run`` on a worker thread: the API's pool belongs
    to the API's event loop (asyncpg: "attached to a different loop"), so the
    limits are counted on the engine of the tool's session. On this branch the
    invitation runs once the user approves it (#908, C3)."""
    from naas_abi_core.services.agent.confirmation import (
        AWAITING_CONFIRMATION,
        run_confirmation,
    )

    db = MagicMock()
    db.bind = sentinel_engine = object()

    async def fake_with_db(fn):  # type: ignore[no-untyped-def]
        return await fn(db)

    limits = AsyncMock(
        return_value={"error": "Too many attempts.", "email": "a@naas.ai"}
    )
    auth = MagicMock()
    auth.get_user = AsyncMock(return_value=MagicMock(email="me@naas.ai", name="Me"))
    _, store, close = _turn(_auth_service=auth)
    try:
        with ExitStack() as stack:
            stack.enter_context(patch.object(mod, "_with_db", side_effect=fake_with_db))
            stack.enter_context(patch.object(mod, "_invite_limits", limits))
            out = _tools_by_name()["invite_workspace_member"].invoke(
                {"email": "a@naas.ai", "workspace_id": "ws-1"}
            )
            assert out["status"] == AWAITING_CONFIRMATION, out
            limits.assert_not_awaited()
            done = run_confirmation(
                out["confirmation_id"], user_id="user-admin", approve=True, store=store
            )
    finally:
        close()

    assert limits.await_args is not None, done
    assert limits.await_args.kwargs["engine"] is sentinel_engine
