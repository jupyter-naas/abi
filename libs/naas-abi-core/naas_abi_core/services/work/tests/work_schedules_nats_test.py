"""The schedules' operations over a real ``nats-server``: each refusal's code on the wire (``BUSY`` with the open
task), "unavailable" from an engine without the work lease, IAM's refusals for the stored schedule's project, a
workspace that caps the work service at ``read``, a schedule's file bytes on the transfer stream, and a client
engine's ``services.work``. Skipped without ``nats-server``; CI's NATS job fails the skip instead."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from unittest.mock import MagicMock

import pytest
from naas_abi_proto.work.v1 import work_pb2 as pb

from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.engine.engine_configuration.EngineConfiguration import (
    NATSConfiguration,
)
from naas_abi_core.engine.engine_loaders.EngineNATSDependencies import (
    EngineNATSDependencies,
)
from naas_abi_core.engine.nats_test_tokens import TEST_TOKENS
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.work.adapters.secondary.WorkSecondaryAdapterNATSClient import (
    WorkSecondaryAdapterNATSClient,
)
from naas_abi_core.services.work.board.domain.files import MAX_FILE_SIZE
from naas_abi_core.services.work.host.history import InMemoryHistory
from naas_abi_core.services.work.host.host import WorkHost
from naas_abi_core.services.work.tests.caps import cap_statements
from naas_abi_core.services.work.tests.nats_support import Served
from naas_abi_core.services.work.tests.work_contract import (  # noqa: F401 - a fixture
    served,
)
from naas_abi_core.services.work.tests.work_nats_test import (  # noqa: F401 - fixtures
    World,
    nats_url,
    world,
)
from naas_abi_core.services.work.WorkPorts import (
    NewProject,
    NewSchedule,
    ScheduleChanges,
    WorkBusy,
    WorkConflict,
    WorkInvalid,
    WorkNotFound,
    WorkUnavailable,
    WorkUnknown,
)
from naas_abi_core.services.work.WorkService import WorkService

WS = "ws-1"


# -- the wire, with a service that refuses as told ------------------------------------------


@dataclass
class RefusingSchedules:
    """The schedules' operations, each raising what `refusals` names, the last one again and again; `calls` counts
    them."""

    refusals: dict[str, list[BaseException]]

    def __post_init__(self) -> None:
        self.calls: dict[str, int] = {}

    def _refuse(self, operation: str) -> Any:
        self.calls[operation] = self.calls.get(operation, 0) + 1
        pending = self.refusals[operation]
        raise pending.pop(0) if len(pending) > 1 else pending[0]

    def list_schedules(self, workspace_id: str, project_id: int | None = None) -> Any:
        return self._refuse("list_schedules")

    def get_schedule(self, schedule_id: int) -> Any:
        return self._refuse("get_schedule")

    def create_schedule(self, project_id: int, new: Any) -> Any:
        return self._refuse("create_schedule")

    def update_schedule(self, schedule_id: int, changes: Any, version: Any) -> Any:
        return self._refuse("update_schedule")

    def pause_schedule(self, schedule_id: int) -> Any:
        return self._refuse("pause_schedule")

    def delete_schedule(self, schedule_id: int) -> Any:
        return self._refuse("delete_schedule")

    def run_schedule(self, schedule_id: int) -> Any:
        return self._refuse("run_schedule")


REFUSALS: dict[str, tuple[BaseException, str, bool]] = {
    "get_schedule": (WorkNotFound("No schedule 1"), "NOT_FOUND", False),
    "delete_schedule": (
        PermissionDeniedError(message="Not yours"),
        "PERMISSION_DENIED",
        False,
    ),
    "create_schedule": (
        WorkInvalid("The cron expression has 4 fields."),
        "INVALID_ARGUMENT",
        False,
    ),
    "update_schedule": (
        WorkConflict("Read it again.", version=9),
        "VERSION_CONFLICT",
        False,
    ),
    "run_schedule": (
        WorkBusy("#42 is still open.", task_id=42),
        "BUSY",
        False,
    ),
    "list_schedules": (WorkUnavailable("Not serving"), "UNAVAILABLE", True),
    "pause_schedule": (WorkUnknown("It may be done."), "RESULT_UNKNOWN", False),
}

REQUESTS: dict[str, tuple[Any, Any]] = {
    "get_schedule": (pb.GetScheduleRequest(schedule_id=1), pb.GetScheduleResponse),
    "delete_schedule": (
        pb.DeleteScheduleRequest(schedule_id=1),
        pb.DeleteScheduleResponse,
    ),
    "create_schedule": (
        pb.CreateScheduleRequest(project_id=1),
        pb.CreateScheduleResponse,
    ),
    "update_schedule": (
        pb.UpdateScheduleRequest(schedule_id=1),
        pb.UpdateScheduleResponse,
    ),
    "run_schedule": (pb.RunScheduleRequest(schedule_id=1), pb.RunScheduleResponse),
    "list_schedules": (
        pb.ListSchedulesRequest(workspace_id=WS),
        pb.ListSchedulesResponse,
    ),
    "pause_schedule": (
        pb.PauseScheduleRequest(schedule_id=1),
        pb.PauseScheduleResponse,
    ),
}


def _raw(client: WorkSecondaryAdapterNATSClient, operation: str) -> Any:
    """The response of one call, as it is on the wire."""
    request, response_cls = REQUESTS[operation]
    request.context.CopyFrom(client._rpc._context())
    return client._rpc._call(f"abi.svc.work.v1.{operation}", request, response_cls)


def test_each_schedule_refusal_goes_on_the_wire_with_its_code(nats_url):  # noqa: F811 - the fixture
    stub = RefusingSchedules({op: [exc] for op, (exc, _, _) in REFUSALS.items()})
    remote = Served(stub, nats_url)
    try:
        client = remote.client("api")
        with as_service_account("api"):
            for operation, (_, code, retryable) in REFUSALS.items():
                error = _raw(client, operation).error
                assert (operation, error.code, error.retryable) == (
                    operation,
                    code,
                    retryable,
                )
            assert _raw(client, "update_schedule").conflict_detail.stored_version == 9
            busy = _raw(client, "run_schedule")
            assert busy.busy_detail.task_id == 42
            assert not busy.HasField("conflict_detail")
    finally:
        remote.stop()


def test_the_client_raises_what_the_schedules_raised(nats_url):  # noqa: F811 - the fixture
    stub = RefusingSchedules({op: [exc] for op, (exc, _, _) in REFUSALS.items()})
    remote = Served(stub, nats_url)
    try:
        client = remote.client("api", unavailable_seconds=0.2)
        with as_service_account("api"):
            with pytest.raises(WorkNotFound, match="No schedule 1"):
                client.get_schedule(1)
            with pytest.raises(PermissionDeniedError, match="Not yours"):
                client.delete_schedule(1)
            with pytest.raises(WorkInvalid, match="4 fields"):
                client.create_schedule(1, NewSchedule("Report", "0 * * *", "UTC"))
            with pytest.raises(WorkConflict) as conflict:
                client.update_schedule(1, ScheduleChanges(title="x"), 3)
            assert conflict.value.version == 9
            with pytest.raises(WorkBusy, match="still open") as busy:
                client.run_schedule(1)
            assert busy.value.task_id == 42
            with pytest.raises(WorkUnavailable):
                client.list_schedules(WS)
            assert stub.calls["list_schedules"] > 1  # sent again: it did nothing
            with pytest.raises(WorkUnknown):
                client.pause_schedule(1)
            assert stub.calls["pause_schedule"] == 1  # never sent again
    finally:
        remote.stop()


@pytest.mark.alone
def test_an_engine_without_the_work_lease_is_unavailable_and_does_nothing(
    nats_url,  # noqa: F811 - the fixture
    served,  # noqa: F811 - the fixture
    work_store,
    object_storage,
):
    """A second engine on the same store, while the first holds the work lease: it answers each schedule call with
    a retryable ``UNAVAILABLE``, and the client gives up after ``unavailable_seconds`` with ``WorkUnavailable``."""
    with as_service_account("engine"):
        project = served.create_project(WS, NewProject("web"))
        schedule = served.create_schedule(
            project.id, NewSchedule("Report", "@daily", "UTC")
        )
    standby = WorkHost(work_store, object_storage, lease_seconds=1.0)
    standby.start()
    remote = Served(WorkService(standby, InMemoryHistory()), nats_url)
    try:
        assert not standby.serving
        client = remote.client("api", unavailable_seconds=0.3)
        with as_service_account("api"):
            error = (
                client._rpc._call(
                    "abi.svc.work.v1.run_schedule",
                    _with_context(
                        client, pb.RunScheduleRequest(schedule_id=schedule.id)
                    ),
                    pb.RunScheduleResponse,
                )
            ).error
            assert (error.code, error.retryable) == ("UNAVAILABLE", True)
            for call in (
                lambda: client.list_schedules(WS),
                lambda: client.run_schedule(schedule.id),
                lambda: client.pause_schedule(schedule.id),
                lambda: client.add_schedule_file(
                    schedule.id, "a.txt", "text/plain", b"a"
                ),
            ):
                with pytest.raises(WorkUnavailable):
                    call()
        with as_service_account("engine"):
            kept = served.get_schedule(schedule.id)
        assert (kept.paused, kept.latest_task, kept.files) == (False, None, ())
    finally:
        remote.stop()
        standby.stop()


def _with_context(client: WorkSecondaryAdapterNATSClient, request: Any) -> Any:
    request.context.CopyFrom(client._rpc._context())
    return request


def test_a_schedule_file_of_25_mb_goes_and_comes_back_in_chunks(nats_url, served):  # noqa: F811 - the fixtures
    """The largest file a schedule takes: never one NATS message (the broker's limit is 1 MB here)."""
    remote = Served(served, nats_url)
    data = bytes(range(256)) * (MAX_FILE_SIZE // 256)
    assert len(data) == MAX_FILE_SIZE
    try:
        work = remote.client("api")
        with as_service_account("engine"):
            project = work.create_project(WS, NewProject("web"))
            schedule = work.create_schedule(
                project.id, NewSchedule("Report", "@daily", "UTC")
            )
            added = work.add_schedule_file(
                schedule.id, "dump.bin", "application/octet-stream", data
            )
            assert added.size == MAX_FILE_SIZE
            assert work.read_schedule_file(schedule.id, added.id).data == data
    finally:
        remote.stop()


# -- IAM over NATS ------------------------------------------------------------------------------


@dataclass
class Schedules:
    """A schedule with a file in the workspace, and one with a file in another workspace."""

    project: Any
    other: Any
    schedule: Any
    file: Any
    theirs: Any
    their_file: Any


@pytest.fixture
def schedules(world: World) -> Schedules:  # noqa: F811 - the fixture
    work = world.served.client("api")
    with world.as_("admin"):
        project = work.create_project(WS, NewProject("web"))
        other = work.create_project(WS, NewProject("api"))
        schedule = work.create_schedule(
            project.id, NewSchedule("Report", "@daily", "UTC")
        )
        added = work.add_schedule_file(
            schedule.id, "brief.md", "text/markdown", b"# Brief"
        )
    with world.as_("stranger"):
        elsewhere = work.create_project("ws-2", NewProject("theirs"))
        theirs = work.create_schedule(
            elsewhere.id, NewSchedule("Theirs", "@daily", "UTC")
        )
        their_file = work.add_schedule_file(
            theirs.id, "notes.txt", "text/plain", b"notes"
        )
    return Schedules(project, other, schedule, added, theirs, their_file)


def _writes(
    work: WorkSecondaryAdapterNATSClient, in_world: World, s: Schedules
) -> dict[str, Callable[[], Any]]:
    """Each schedule write over NATS, by its operation."""
    schedule = s.schedule.id
    return {
        "create_schedule": lambda: work.create_schedule(
            s.project.id, NewSchedule("Other", "@daily", "UTC")
        ),
        "update_schedule": lambda: work.update_schedule(
            schedule, ScheduleChanges(title="Weekly report")
        ),
        "pause_schedule": lambda: work.pause_schedule(schedule),
        "resume_schedule": lambda: work.resume_schedule(schedule),
        "run_schedule": lambda: work.run_schedule(schedule),
        "hand_over_schedule": lambda: work.hand_over_schedule(
            schedule, in_world.people["admin"].id
        ),
        # Refused at the transfer's open, before a byte is sent.
        "add_schedule_file": lambda: work.add_schedule_file(
            schedule, "more.md", "text/markdown", b"m" * 4096
        ),
        "remove_schedule_file": lambda: work.remove_schedule_file(schedule, s.file.id),
        "delete_schedule": lambda: work.delete_schedule(schedule),
    }


def _reads(
    work: WorkSecondaryAdapterNATSClient, s: Schedules
) -> dict[str, Callable[[], Any]]:
    return {
        "list_schedules": lambda: work.list_schedules(WS),
        "get_schedule": lambda: work.get_schedule(s.schedule.id),
        "read_schedule_file": lambda: work.read_schedule_file(s.schedule.id, s.file.id),
        "preview_schedule": lambda: work.preview_schedule(WS, "@daily", "UTC"),
    }


def _counting_uploads(world: World, monkeypatch) -> list[int]:  # noqa: F811 - the fixture
    uploads: list[int] = []
    add = world.service.add_schedule_file

    def counted(schedule_id: int, *rest: Any) -> Any:
        uploads.append(schedule_id)
        return add(schedule_id, *rest)

    monkeypatch.setattr(world.service, "add_schedule_file", counted)
    return uploads


def test_over_nats_a_caller_without_the_action_is_refused(
    world: World,  # noqa: F811 - the fixture
    schedules: Schedules,
    monkeypatch,
):
    """A Viewer and a Member read the schedules and change none; each write needs its admin action on the stored
    schedule's project."""
    work = world.served.client("api")
    uploads = _counting_uploads(world, monkeypatch)
    for who in ("viewer", "member"):
        with world.as_(who):
            assert [s.id for s in work.list_schedules(WS)] == [schedules.schedule.id]
            assert work.get_schedule(schedules.schedule.id).title == "Report"
            assert (
                work.read_schedule_file(schedules.schedule.id, schedules.file.id).data
                == b"# Brief"
            )
            assert len(work.preview_schedule(WS, "@daily", "UTC")) == 3
            refused = []
            for name, write in _writes(work, world, schedules).items():
                try:
                    write()
                except PermissionDeniedError:
                    refused.append(name)
            assert refused == list(_writes(work, world, schedules)), who
            with pytest.raises(PermissionDeniedError):
                work.check_add_schedule_file(schedules.schedule.id)
    assert uploads == []
    with as_service_account("engine"):
        kept = world.service.get_schedule(schedules.schedule.id)
    assert (kept.title, kept.paused, kept.latest_task) == ("Report", False, None)
    assert [f.id for f in kept.files] == [schedules.file.id]


def test_over_nats_ids_of_another_workspace_s_schedules_are_not_found(
    world: World,  # noqa: F811 - the fixture
    schedules: Schedules,
    monkeypatch,
):
    """Ids are sequential and platform-wide: an admin of one workspace names a schedule or a schedule file of another,
    and gets "not found" for each operation; a move into a project of another workspace is refused."""
    work = world.served.client("api")
    uploads = _counting_uploads(world, monkeypatch)
    theirs, their_file = schedules.theirs.id, schedules.their_file.id
    with world.as_("admin"):
        assert [s.id for s in work.list_schedules(WS)] == [schedules.schedule.id]
        assert work.list_schedules("ws-2") == []
        for call in (
            lambda: work.get_schedule(theirs),
            lambda: work.update_schedule(theirs, ScheduleChanges(title="Mine")),
            lambda: work.pause_schedule(theirs),
            lambda: work.resume_schedule(theirs),
            lambda: work.run_schedule(theirs),
            lambda: work.hand_over_schedule(theirs, world.people["admin"].id),
            lambda: work.delete_schedule(theirs),
            lambda: work.read_schedule_file(theirs, their_file),
            lambda: work.add_schedule_file(theirs, "a.txt", "text/plain", b"a"),
            lambda: work.check_add_schedule_file(theirs),
            lambda: work.remove_schedule_file(theirs, their_file),
            lambda: work.create_schedule(
                schedules.theirs.project_id, NewSchedule("In", "@daily", "UTC")
            ),
        ):
            with pytest.raises(WorkNotFound):
                call()
        # A file id of another schedule, named under this workspace's schedule.
        with pytest.raises(WorkNotFound):
            work.read_schedule_file(schedules.schedule.id, their_file)
        # A move to a project of another workspace: not found, as one that does not exist.
        with pytest.raises(WorkNotFound):
            work.update_schedule(
                schedules.schedule.id,
                ScheduleChanges(project_id=schedules.theirs.project_id),
            )
        with pytest.raises(WorkNotFound):
            work.preview_schedule(
                WS, "@daily", "UTC", project_id=schedules.theirs.project_id
            )
    assert uploads == []
    with as_service_account("engine"):
        kept = world.service.get_schedule(theirs)
        moved = world.service.get_schedule(schedules.schedule.id)
    assert (kept.title, kept.paused, kept.latest_task) == ("Theirs", False, None)
    assert [f.id for f in kept.files] == [their_file]
    assert moved.project_id == schedules.project.id


def test_over_nats_a_preview_for_a_project_is_checked_on_that_project(
    world: World,  # noqa: F811 - the fixture
    schedules: Schedules,
):
    """A person with a role on one project only gets the preview there, not on the workspace."""
    work = world.served.client("api")
    h = world.h
    world.people["one"] = one = h.user("one-project")
    project = h.iam.container("work", "project", str(schedules.project.id))
    h.attach("builtin.admin", one.id, project)
    with world.as_("one"):
        due = work.preview_schedule(
            WS, "@daily", "UTC", 2, project_id=schedules.project.id
        )
        assert len(due) == 2
        with pytest.raises((PermissionDeniedError, WorkNotFound)):
            work.preview_schedule(WS, "@daily", "UTC")
        with pytest.raises((PermissionDeniedError, WorkNotFound)):
            work.preview_schedule(WS, "@daily", "UTC", project_id=schedules.other.id)


def test_over_nats_a_workspace_that_caps_work_at_read_refuses_each_schedule_write(
    world: World,  # noqa: F811 - the fixture
    schedules: Schedules,
    monkeypatch,
):
    """With `service:work` at `read` on Access › Services, every schedule write over NATS is refused for everyone in
    the workspace, its admins too. Reads still work."""
    work = world.served.client("api")
    with as_service_account("engine"):
        cap = world.h.iam.create_policy(
            "Work read only",
            {"version": "2026-10-13", "statements": cap_statements("read")},
        )
        for who in ("admin", "member"):
            world.h.iam.attach_policy(cap.id, world.people[who].id, world.workspace)
    uploads = _counting_uploads(world, monkeypatch)
    writes = _writes(work, world, schedules)
    for who in ("admin", "member"):
        refused = []
        with world.as_(who):
            for name, write in writes.items():
                try:
                    write()
                except PermissionDeniedError:
                    refused.append(name)
        assert refused == list(writes), who
    assert uploads == []
    with world.as_("admin"):
        for name, read in _reads(work, schedules).items():
            assert read(), name


def test_over_nats_check_add_schedule_file_refuses_as_an_upload_and_adds_nothing(
    world: World,  # noqa: F811 - the fixture
    schedules: Schedules,
):
    """A route calls `check_add_schedule_file` before it reads an upload's body: on a client engine, the NATS client
    opens an upload and closes it unstarted, so the service's own check answers and no file is added."""
    work = world.served.client("api")
    schedule = schedules.schedule.id
    with world.as_("admin"):
        work.check_add_schedule_file(schedule)
        with pytest.raises(WorkNotFound):
            work.check_add_schedule_file(schedule + 1000)
    with world.as_("viewer"), pytest.raises(PermissionDeniedError):
        work.check_add_schedule_file(schedule)
    with world.as_("stranger"), pytest.raises(WorkNotFound):
        work.check_add_schedule_file(schedule)
    with as_service_account("engine"):
        assert [f.id for f in world.service.get_schedule(schedule).files] == [
            schedules.file.id
        ]


def test_a_client_engine_s_services_work_reaches_the_schedules_as_its_caller(
    world: World,  # noqa: F811 - the fixture
):
    """A second API process (a client engine) has no work service of its own: its `services.work` is the NATS
    client, which calls the serving engine's schedules for the user of each call. The schedule and the task of its
    run now are that user's."""
    wiring = EngineNATSDependencies(
        NATSConfiguration(nats_url=world.served.nats_url), TEST_TOKENS.source("engine")
    )
    try:
        services = wiring.build_clients(
            MagicMock(), cache_tiers=[], emit_message_events=False, work=True
        )
        work = services.work
        assert isinstance(work, WorkSecondaryAdapterNATSClient)
        admin = world.people["admin"].id
        with world.as_("admin"):
            project = work.create_project(WS, NewProject("web"))
            schedule = work.create_schedule(
                project.id, NewSchedule("Report", "@daily", "UTC")
            )
            ran = work.run_schedule(schedule.id)
            with pytest.raises(WorkBusy) as busy:
                work.run_schedule(schedule.id)
        assert schedule.owner_id == admin
        assert busy.value.task_id == ran.latest_task
        with as_service_account("engine"):
            assert (
                world.service.get_schedule(schedule.id).latest_task == ran.latest_task
            )
            assert ran.latest_task is not None
            assert world.service.get_task(ran.latest_task).task.owner_id == admin
        with world.as_("viewer"):
            assert work.get_schedule(schedule.id).id == schedule.id
            with pytest.raises(PermissionDeniedError):
                work.run_schedule(schedule.id)
        with world.as_("stranger"), pytest.raises(WorkNotFound):
            work.get_schedule(schedule.id)
    finally:
        wiring.close()
