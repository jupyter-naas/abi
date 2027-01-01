"""A remote module uses the work service through the SDK (``services.work``), over NATS: a project, a task and
its changes, a version conflict with the stored version, a file's bytes on the transfer stream, a workflow, a
schedule (its changes, a run now and "busy", its files, a preview), its own coordinators, threads, Master and
Settings › Coordinators, and the refusals. The module is the caller."""

from __future__ import annotations

import asyncio
import dataclasses
from collections.abc import Iterator
from typing import Any

import pytest
from naas_abi_sdk.client import ABIClient
from naas_abi_sdk.module import ModuleDependencies, ServicesProxy
from naas_abi_sdk.services.errors import NotFound
from naas_abi_sdk.services.models import CoordinatorRecipe, LineComment, ScheduleChoice
from naas_abi_sdk.services.work import (
    AGENT_OPERATION_SECONDS,
    DELETE_PROJECT_SECONDS,
    WorkBusy,
    WorkConflict,
    WorkInvalid,
    WorkService,
)

from naas_abi_core.engine.nats_test_tokens import TEST_TOKENS
from naas_abi_core.services.iam.tests.authorization_contract import nats_server
from naas_abi_core.services.work.tests.nats_support import Served
from naas_abi_core.services.work.tests.work_contract import (  # noqa: F401 - a fixture
    served,
)
from naas_abi_core.services.work.tests.work_coordinators_contract import (  # noqa: F401 - a fixture
    coordinated,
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


async def _drive_schedules(url: str) -> None:
    client = ABIClient(url, TEST_TOKENS.token(MODULE))
    work: WorkService = ServicesProxy(
        client, ModuleDependencies(services=("work",)), MODULE
    ).work
    try:
        project = await work.create_project(WS, "web")
        other = await work.create_project(WS, "api")
        schedule = await work.create_schedule(
            project.id,
            "Nightly report",
            "0 2 * * *",
            "Europe/Paris",
            description="Sum up the day.",
            stage="ready",
            links=["https://example.org/r"],
            choice=ScheduleChoice(provider="provider-a", model="model-a"),
        )
        assert (schedule.project_id, schedule.owner_id) == (project.id, MODULE)
        assert schedule.choice == ScheduleChoice("provider-a", "model-a", None)
        assert schedule.lands is True and schedule.next_run is not None
        assert [s.id for s in await work.list_schedules(WS)] == [schedule.id]
        assert await work.list_schedules(WS, project_id=other.id) == []
        assert (await work.get_schedule(schedule.id)).title == "Nightly report"

        changed = await work.update_schedule(
            schedule.id,
            title="Weekly report",
            links=[],
            clear=["choice"],
            version=schedule.version,
        )
        assert (changed.title, changed.links, changed.choice) == (
            "Weekly report",
            [],
            None,
        )
        assert changed.description == "Sum up the day."
        with pytest.raises(WorkConflict) as conflict:
            await work.update_schedule(
                schedule.id, title="Stale", version=schedule.version
            )
        assert conflict.value.version == changed.version
        with pytest.raises(WorkInvalid):
            await work.update_schedule(schedule.id, cron="every day")
        moved = await work.update_schedule(schedule.id, project_id=other.id)
        assert moved.project_id == other.id

        paused = await work.pause_schedule(schedule.id)
        assert paused.paused and paused.next_run is None
        assert not (await work.resume_schedule(schedule.id)).paused

        ran = await work.run_schedule(schedule.id)
        assert ran.latest_task is not None and ran.last_run is not None
        assert ran.last_run.outcome == f"created #{ran.latest_task}"
        with pytest.raises(WorkBusy) as busy:
            await work.run_schedule(schedule.id)
        assert busy.value.task_id == ran.latest_task
        # Its task in the final column is closed: the next run makes a new one.
        await work.move_task(ran.latest_task, "done")
        assert (await work.run_schedule(schedule.id)).latest_task != ran.latest_task

        data = bytes(range(256)) * 8193  # 2 MB and more: many frames
        added = await work.add_schedule_file(
            schedule.id, "a.bin", "application/octet-stream", data
        )
        assert (added.schedule_id, added.size) == (schedule.id, len(data))
        content = await work.read_schedule_file(schedule.id, added.id)
        assert content.data == data and content.file.id == added.id
        assert [f.id for f in (await work.get_schedule(schedule.id)).files] == [
            added.id
        ]
        assert (await work.remove_schedule_file(schedule.id, added.id)).id == added.id
        with pytest.raises(NotFound):
            await work.read_schedule_file(schedule.id, added.id)
        with pytest.raises(WorkInvalid):
            await work.add_schedule_file(
                schedule.id, "big.bin", "", b"\0" * (25 * 1024 * 1024 + 1)
            )

        due = await work.preview_schedule(WS, "30 8 * * *", "UTC", 2)
        assert len(due) == 2 and due[0] < due[1] and due[0].minute == 30
        with pytest.raises(WorkInvalid):
            await work.preview_schedule(WS, "61 * * * *", "UTC")
        for_project = await work.preview_schedule(
            WS, "30 8 * * *", "UTC", 2, project_id=project.id
        )
        assert for_project == due
        with pytest.raises(NotFound):
            await work.preview_schedule(WS, "@daily", "UTC", project_id=999_999)

        handed = await work.hand_over_schedule(schedule.id, "usr_bob")
        assert handed.owner_id == "usr_bob"
        await work.delete_schedule(schedule.id)
        with pytest.raises(NotFound):
            await work.get_schedule(schedule.id)
    finally:
        await client.close()


async def _agent_tools(url: str) -> None:
    client = ABIClient(url, TEST_TOKENS.token(MODULE))
    work: WorkService = ServicesProxy(
        client, ModuleDependencies(services=("work",)), MODULE
    ).work
    try:
        # Each call's deadline: a tool call waits as long as a Master's write may (AGENT_OPERATION_SECONDS), a list the
        # transport's default.
        transport = work._client._transport
        call = transport.call
        deadlines: list[float] = []

        async def timed(*args: Any, **options: Any) -> Any:
            deadlines.append(options.get("timeout") or transport.timeout)
            return await call(*args, **options)

        transport.call = timed
        # A session that is no live coordinator's, thread's or Master's: no tool, and each call is refused.
        assert await work.agent_tools("sess-1") == []
        with pytest.raises(NotFound):
            await work.agent_operation("sess-1", "coordinator_status")
        with pytest.raises(WorkInvalid):
            await work.agent_operation("sess-1", "coordinator status", {})
        with pytest.raises(NotFound):
            await work.delete_project(999)
        assert deadlines == [
            transport.timeout,
            AGENT_OPERATION_SECONDS,
            AGENT_OPERATION_SECONDS,
            DELETE_PROJECT_SECONDS,
        ]
        assert transport.timeout < AGENT_OPERATION_SECONDS
    finally:
        await client.close()


async def _send_back(url: str) -> None:
    """A comment with no side is on the new side, as the routes' default says."""
    client = ABIClient(url, TEST_TOKENS.token(MODULE))
    work: WorkService = ServicesProxy(
        client, ModuleDependencies(services=("work",)), MODULE
    ).work
    try:
        project = await work.create_project(WS, "review")
        task = await work.create_task(project.id, "Fix the login", stage="review")
        comment = LineComment(
            path="login.py", line=3, commit="c0ffee1", text="return 1", body="A bool."
        )
        note, moved, repeated = await work.send_back(
            task.id, "One fix.", comments=[comment], idempotency_key="round-1"
        )
        assert (moved.stage, repeated) == ("in_progress", False)
        [kept] = note.comments
        assert (kept.side, kept.line, kept.end_line) == ("new", 3, 3)
        again, _, repeated = await work.send_back(
            task.id, "One fix.", comments=[comment], idempotency_key="round-1"
        )
        assert again.id == note.id and repeated
        [round_] = await work.list_rounds(task.id)
        assert round_.number == 1 and round_.note is not None
        assert round_.note.id == note.id
        changes = await work.get_changes(task.id)
        assert changes.nothing == "nothing" and changes.files == []
    finally:
        await client.close()


def test_a_module_reaches_the_agents_tools_through_the_sdk(remote: Served):
    asyncio.run(_agent_tools(remote.nats_url))


def test_a_module_sends_a_task_back_with_a_comment_through_the_sdk(remote: Served):
    asyncio.run(_send_back(remote.nats_url))


def test_a_module_uses_the_work_service_through_the_sdk(remote: Served):
    asyncio.run(_drive(remote.nats_url))


def test_a_module_uses_the_schedules_through_the_sdk(remote: Served):
    asyncio.run(_drive_schedules(remote.nats_url))


@pytest.fixture
def coordinating(coordinated: CoreWorkService) -> Iterator[Served]:  # noqa: F811 - the fixture
    with nats_server() as url:
        remote = Served(coordinated, url)
        try:
            yield remote
        finally:
            remote.stop()


async def _drive_coordinators(url: str) -> None:
    client = ABIClient(url, TEST_TOKENS.token(MODULE))
    work: WorkService = ServicesProxy(
        client, ModuleDependencies(services=("work",)), MODULE
    ).work
    try:
        project = await work.create_project(WS, "web")
        key = f"project:{project.id}"
        listed = await work.list_coordinators(WS)
        assert [(c.key, c.enabled) for c in listed] == [
            (f"organisation:{WS}", False),
            (f"workspace:{WS}", False),
            (key, False),
        ]
        on = await work.configure_coordinator(key, True)
        assert on.enabled and on.recipe is not None and on.inherits
        chosen = await work.configure_coordinator(
            key, True, CoordinatorRecipe(on.recipe.provider)
        )
        assert not chosen.inherits
        assert (await work.get_coordinator(key)).enabled
        with pytest.raises(WorkInvalid):
            await work.get_coordinator("task:1")
        with pytest.raises(NotFound):
            await work.get_coordinator(f"{key}:usr_someone")

        said = await work.talk_to_coordinator(key, "What is left?")
        assert (said.kind, said.text) == ("you", "What is left?")
        log = await work.read_coordinator_log(key)
        assert said.id in [e.id for e in log.entries]
        assert all(isinstance(e.details, dict) for e in log.entries)
        assert (await work.mark_coordinator_read(key, said.id)).read_up_to == said.id
        assert (await work.wake_coordinator(key)).key == key

        thread = await work.open_coordinator_thread(
            key, "Release", "Plan it.", project_ids=[project.id]
        )
        assert thread.project_ids == [project.id]
        in_thread = await work.talk_to_coordinator(key, "And the docs?", thread.id)
        assert in_thread.thread_id == thread.id
        assert [t.id for t in await work.list_coordinator_threads(key)] == [thread.id]
        assert (await work.close_coordinator_thread(key, thread.id)).status != "open"
        assert await work.list_coordinator_proposals(key) == []
        assert await work.list_coordinator_requests(WS) == []
        assert await work.list_coordinator_requests(WS, answered=20) == []
        with pytest.raises(WorkInvalid):
            await work.list_coordinator_requests(WS, answered=51)
        with pytest.raises(NotFound):
            await work.approve_coordinator_request(WS, 1)

        assert not (await work.get_master(WS)).live
        with pytest.raises(WorkInvalid):
            await work.start_master(WS)
        assert not (await work.stop_master(WS)).live
        assert await work.list_master_requests(WS) == []
        with pytest.raises(NotFound):
            await work.read_master_output(WS, 1)

        settings = await work.get_coordinator_settings(WS)
        changed = await work.update_coordinator_settings(
            WS, dataclasses.replace(settings, home_project=project.id)
        )
        assert changed.home_project == project.id
        assert changed.version > settings.version
        with pytest.raises(WorkConflict):
            await work.update_coordinator_settings(WS, settings)
    finally:
        await client.close()


def test_a_module_uses_its_coordinators_through_the_sdk(coordinating: Served):
    asyncio.run(_drive_coordinators(coordinating.nats_url))
