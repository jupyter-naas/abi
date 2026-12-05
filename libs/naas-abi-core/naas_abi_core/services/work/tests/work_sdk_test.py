"""A remote module uses the work service through the SDK (``services.work``), over NATS: a project, a task and
its changes, a version conflict with the stored version, a file's bytes on the transfer stream, a workflow, and
the refusals. The module is the caller."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator

import pytest
from naas_abi_sdk.client import ABIClient
from naas_abi_sdk.module import ModuleDependencies, ServicesProxy
from naas_abi_sdk.services.errors import NotFound
from naas_abi_sdk.services.work import WorkConflict, WorkInvalid, WorkService

from naas_abi_core.engine.nats_test_tokens import TEST_TOKENS
from naas_abi_core.services.iam.tests.authorization_contract import nats_server
from naas_abi_core.services.work.tests.nats_support import Served
from naas_abi_core.services.work.tests.work_contract import (  # noqa: F401 - a fixture
    served,
)
from naas_abi_core.services.work.WorkService import WorkService as CoreWorkService

MODULE = "work-module"
WS = "ws-1"


@pytest.fixture
def remote(served: CoreWorkService) -> Iterator[Served]:  # noqa: F811 - the fixture
    with nats_server() as url:
        remote = Served(served, url)
        try:
            yield remote
        finally:
            remote.stop()


async def _drive(url: str) -> None:
    client = ABIClient(url, TEST_TOKENS.token(MODULE))
    work: WorkService = ServicesProxy(
        client, ModuleDependencies(services=("work",)), MODULE
    ).work
    try:
        project = await work.create_project(WS, "web", instructions="Ship it.")
        assert project.workspace_id == WS and project.instructions == "Ship it."
        assert [p.id for p in await work.list_projects(WS)] == [project.id]

        task = await work.create_task(
            project.id, "Fix the login", links=["https://example.org/a"]
        )
        assert task.owner_id == MODULE and task.links == ["https://example.org/a"]
        changed = await work.update_task(task.id, title="Fix the sign-in", links=[])
        assert changed.title == "Fix the sign-in" and changed.links == []
        assert changed.version > task.version

        note = await work.add_note(task.id, "Started.")
        data = bytes(range(256)) * 8193  # 2 MB and more: many frames
        added = await work.add_file(task.id, "a.bin", "application/octet-stream", data)
        assert added.size == len(data)
        content = await work.read_file(task.id, added.id)
        assert content.data == data and content.file.id == added.id

        detail = await work.get_task(task.id)
        assert detail.task is not None and detail.task.id == task.id
        assert [n.id for n in detail.notes] == [note.id]
        assert [f.name for f in detail.files] == ["a.bin"]
        assert [t.id for t in await work.board(WS, project_id=project.id)] == [task.id]

        flow = await work.create_workflow(WS, name="Flow")
        definition = {**flow.definition, "name": "Lighter"}
        updated = await work.update_workflow(WS, flow.id, definition, flow.version)
        assert updated.name == "Lighter" and updated.version > flow.version
        with pytest.raises(WorkConflict) as conflict:
            await work.update_workflow(WS, flow.id, definition, flow.version)
        assert conflict.value.version == updated.version
        with pytest.raises(WorkInvalid):
            await work.update_workflow(
                WS, flow.id, {"name": "Broken", "columns": []}, updated.version
            )

        with pytest.raises(NotFound):
            await work.get_task(task.id + 1000)
        with pytest.raises(NotFound):
            await work.read_file(task.id, added.id + 1000)

        await work.delete_task(task.id)
        await work.delete_project(project.id)
        assert await work.list_projects(WS) == []
    finally:
        await client.close()


def test_a_module_uses_the_work_service_through_the_sdk(remote: Served):
    asyncio.run(_drive(remote.nats_url))
