"""The Files agent's tools ask IAM what ``/api/files`` asks, as the chatting user.

A real IAM (``ws-1`` of ``org-1`` with an owner, a member and a viewer) and a
filesystem object storage: the tools decide as the router's ``_authorize_path``
does, with the same action (``ListFiles``, ``GetFile``, ``PutFile``; ``GetMyFile``
and ``PutMyFile`` in My Files) on the same ``file/workspace/<path>`` id, so a
policy that hides a folder from the router hides it from the agent too.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from naas_abi_core.services.agent.confirmation import confirmations_granted
from naas_abi_core.services.agent.context import agent_container, agent_user_id
from naas_abi_core.services.object_storage.adapters.secondary.ObjectStorageSecondaryAdapterFS import (
    ObjectStorageSecondaryAdapterFS,
)
from naas_abi_core.services.object_storage.ObjectStorageService import (
    ObjectStorageService,
)

from naas_abi.agents.feature.context import nexus_feature_context
from naas_abi.apps.nexus.apps.api.app.services.files.service import FilesService
from naas_abi.apps.nexus.apps.api.app.services.iam.names import workspace_container
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi.tools import files_tools as tools_module

WS1 = "naas_abi/workspace-drive/ws-1"
HR = ["${scope}/nexus:file/workspace/hr", "${scope}/nexus:file/workspace/hr/*"]


@pytest.fixture
def world() -> Iterator[NexusIam]:
    nexus = NexusIam()
    with nexus.installed():
        scope = nexus.workspace("org-1", "ws-1")
        for user in ("owner", "member", "viewer"):
            nexus.grant(user, user, scope)
        nexus.user("stranger")
        nexus.scope = scope  # type: ignore[attr-defined]
        yield nexus


@pytest.fixture
def storage(tmp_path, monkeypatch) -> ObjectStorageService:
    storage = ObjectStorageService(ObjectStorageSecondaryAdapterFS(str(tmp_path)))
    storage.put_object(WS1, "readme.md", b"# one")
    storage.put_object(f"{WS1}/hr", "salaries.csv", b"name,salary")
    storage.put_object("naas_abi/my-drive/member", "mine.md", b"# member's")
    monkeypatch.setattr(tools_module, "_service", lambda: FilesService(storage=storage))
    return storage


@pytest.fixture
def tools(world, storage) -> Iterator[dict[str, Any]]:
    # The user approved each write (asking first is ``test_a_write_from_a_turn_asks_first``).
    with confirmations_granted():
        yield {t.name: t for t in tools_module.files_tools()}


@pytest.fixture
def as_user() -> Iterator[Any]:
    tokens: list[Any] = []

    def _as(user_id: str) -> None:
        tokens.append((agent_user_id, agent_user_id.set(user_id)))
        container = workspace_container("org-1", "ws-1")
        tokens.append((agent_container, agent_container.set(container)))
        tokens.append((nexus_feature_context, nexus_feature_context.set(None)))

    yield _as
    for var, token in reversed(tokens):
        var.reset(token)


def test_a_get_file_deny_on_hr_makes_read_text_file_refuse(
    world, tools, as_user
) -> None:
    world.deny("member", ["nexus:GetFile"], HR, world.scope)
    as_user("member")

    refused = tools["read_text_file"].invoke({"path": "hr/salaries.csv"})
    assert "error" in refused and "content" not in refused
    assert tools["read_text_file"].invoke({"path": "readme.md"})["content"] == "# one"


def test_a_viewer_reads_and_cannot_write_a_file(world, tools, storage, as_user) -> None:
    as_user("viewer")

    assert tools["read_text_file"].invoke({"path": "readme.md"})["content"] == "# one"
    refused = tools["write_text_file"].invoke(
        {"path": "readme.md", "content": "changed", "overwrite": True}
    )
    assert "error" in refused
    created = tools["write_text_file"].invoke({"path": "new.md", "content": "x"})
    assert "error" in created
    assert storage.get_object(WS1, "readme.md") == b"# one"


def test_a_member_with_a_deny_cannot_read_or_write_there(
    world, tools, storage, as_user
) -> None:
    world.deny("member", ["nexus:GetFile", "nexus:PutFile"], HR, world.scope)
    as_user("member")

    assert "error" in tools["read_text_file"].invoke({"path": "hr/salaries.csv"})
    refused = tools["write_text_file"].invoke(
        {"path": "hr/salaries.csv", "content": "x", "overwrite": True}
    )
    assert "error" in refused
    assert storage.get_object(f"{WS1}/hr", "salaries.csv") == b"name,salary"

    written = tools["write_text_file"].invoke({"path": "notes.md", "content": "ok"})
    assert written["action"] == "created"
    assert storage.get_object(WS1, "notes.md") == b"ok"


def test_a_list_files_deny_hides_the_folder(world, tools, as_user) -> None:
    world.deny("member", ["nexus:ListFiles"], HR, world.scope)
    as_user("member")

    assert "error" in tools["list_files"].invoke({"path": "hr"})
    names = {e["name"] for e in tools["list_files"].invoke({})["entries"]}
    assert "readme.md" in names


def test_a_stranger_reaches_nothing(tools, as_user) -> None:
    as_user("stranger")

    assert "error" in tools["read_text_file"].invoke({"path": "readme.md"})
    assert "error" in tools["list_files"].invoke({})


def test_my_files_are_decided_at_the_platform_as_the_route_does(
    tools, storage, as_user
) -> None:
    as_user("member")

    mine = tools["read_text_file"].invoke({"path": "my_drive:mine.md"})
    assert mine["content"] == "# member's"
    written = tools["write_text_file"].invoke(
        {"path": "my_drive:todo.md", "content": "x"}
    )
    assert written["action"] == "created"
    assert storage.get_object("naas_abi/my-drive/member", "todo.md") == b"x"


def test_the_tools_ask_the_routes_actions_on_the_routes_ids(
    monkeypatch, tools, as_user
) -> None:
    from naas_abi.apps.nexus.apps.api.app.services.iam import authz

    calls: list[tuple[str, dict[str, Any]]] = []

    async def record(action: str, **target: Any) -> None:
        calls.append((action, target))

    monkeypatch.setattr(authz.AUTHZ, "require", record)
    as_user("member")

    tools["list_files"].invoke({"path": "hr"})
    tools["read_text_file"].invoke({"path": "hr/salaries.csv"})
    tools["write_text_file"].invoke({"path": "hr/new.csv", "content": "x"})
    tools["read_text_file"].invoke({"path": "my_drive:mine.md"})

    assert [(a, t["workspace"], tuple(t["id"])) for a, t in calls] == [
        ("ListFiles", "ws-1", ("workspace", "hr")),
        ("GetFile", "ws-1", ("workspace", "hr", "salaries.csv")),
        ("PutFile", "ws-1", ("workspace", "hr", "new.csv")),
        ("GetMyFile", None, ("member", "mine.md")),
    ]


def test_a_write_from_a_turn_asks_first(world, storage, as_user) -> None:
    """#908 (C3): a page or a document cannot make the agent write a file; the
    user approves the write in the chat, and it runs only then."""
    import contextvars

    from naas_abi_core.services.agent.confirmation import (
        AWAITING_CONFIRMATION,
        ConfirmationChannel,
        PendingConfirmations,
        agent_confirmation_channel,
        run_confirmation,
    )

    as_user("member")
    store = PendingConfirmations()
    ctx = contextvars.copy_context()
    ctx.run(
        agent_confirmation_channel.set,
        ConfirmationChannel(user_id="member", thread_id="t1", store=store),
    )
    write = {t.name: t for t in tools_module.files_tools()}["write_text_file"]

    out = ctx.run(write.invoke, {"path": "notes/a.txt", "content": "hello"})

    assert out["status"] == AWAITING_CONFIRMATION
    read = {t.name: t for t in tools_module.files_tools()}["read_text_file"]
    assert "error" in ctx.run(read.invoke, {"path": "notes/a.txt"})
    done = run_confirmation(
        out["confirmation_id"], user_id="member", approve=True, store=store
    )
    assert done["status"] == "done", done
    assert ctx.run(read.invoke, {"path": "notes/a.txt"})["content"] == "hello"


@pytest.fixture
def quota(monkeypatch) -> Any:
    """A workspace storage quota, as the routes read it, on a fresh count."""
    from naas_abi.apps.nexus.apps.api.app.core import config
    from naas_abi.apps.nexus.apps.api.app.services.files import storage_quota
    from naas_abi.apps.nexus.usage_limits_config import UsageLimitsConfig

    monkeypatch.setattr(storage_quota, "USAGE", storage_quota.DriveUsage())

    def _set(value: int) -> None:
        monkeypatch.setattr(
            config.settings,
            "usage_limits",
            UsageLimitsConfig(workspace_storage_bytes=value),
        )

    return _set


def test_a_write_past_the_workspace_storage_quota_is_refused(
    world, tools, storage, as_user, quota
) -> None:
    """As ``POST /api/files`` and ``PUT /api/files/{path}`` (``_make_room``): the
    workspace drive holds 16 bytes; its quota is 30 (#904 review, Bn12)."""
    quota(30)
    as_user("member")

    refused = tools["write_text_file"].invoke({"path": "big.md", "content": "x" * 20})
    assert "quota" in refused["error"]
    assert not any("big.md" in str(o) for o in storage.list_objects(WS1))

    assert (
        tools["write_text_file"].invoke({"path": "a.md", "content": "x" * 10})["action"]
        == "created"
    )
    # Writing over a file is charged what it adds to it: 5 bytes become 8.
    over = tools["write_text_file"].invoke(
        {"path": "readme.md", "content": "x" * 8, "overwrite": True}
    )
    assert over["action"] == "overwritten"
    refused = tools["write_text_file"].invoke({"path": "b.md", "content": "xx"})
    assert "quota" in refused["error"]

    # A person's own files are not the workspace's.
    mine = tools["write_text_file"].invoke(
        {"path": "my_drive:long.md", "content": "x" * 100}
    )
    assert mine["action"] == "created"
