"""The work service over a real ``nats-server``: each refusal's code on the wire, what the client sends again (an
"unavailable" only), the caller from the call and never from the message, IAM's refusals, and a workspace that caps
the work service at ``read``. Skipped without ``nats-server``; CI's NATS job fails the skip instead."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from typing import Any
from unittest.mock import MagicMock

import pytest
from naas_abi_proto.work.v1 import work_pb2 as pb

from naas_abi_core.engine.call_context import (
    CallContext,
    Principal,
    as_service_account,
    current_call_context,
    use_call_context,
)
from naas_abi_core.engine.engine_configuration.EngineConfiguration import (
    NATSConfiguration,
)
from naas_abi_core.engine.engine_loaders.EngineNATSDependencies import (
    EngineNATSDependencies,
)
from naas_abi_core.engine.IEngine import IEngine
from naas_abi_core.engine.nats_test_tokens import TEST_TOKENS
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.iam.tests.authorization_contract import (
    contract_iam,
    nats_server,
)
from naas_abi_core.services.iam.tests.iam_harness import NEXUS, IAMHarness, org
from naas_abi_core.services.work.adapters.secondary.WorkSecondaryAdapterNATSClient import (
    WorkSecondaryAdapterNATSClient,
)
from naas_abi_core.services.work.board.domain.files import MAX_FILE_SIZE
from naas_abi_core.services.work.host.host import WorkHost
from naas_abi_core.services.work.tests.caps import cap_statements
from naas_abi_core.services.work.tests.landing_world import (
    FEATURES,
    uses_the_features,
)
from naas_abi_core.services.work.tests.nats_support import Served
from naas_abi_core.services.work.tests.work_contract import (  # noqa: F401 - a fixture
    served,
)
from naas_abi_core.services.work.WorkPorts import (
    NewProject,
    NewTask,
    ProjectChanges,
    TaskChanges,
    WorkConflict,
    WorkInvalid,
    WorkNotFound,
    WorkUnavailable,
    WorkUnknown,
)
from naas_abi_core.services.work.WorkService import WorkService

WS = "ws-1"


def wait_for(condition, seconds: float = 20.0) -> None:
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        time.sleep(0.02)


@pytest.fixture
def nats_url() -> Iterator[str]:
    with nats_server() as url:
        yield url


# -- the wire, with a service that refuses as told ------------------------------------------


@dataclass
class Refusing:
    """A `Work` whose operations raise what `refusals` names, in order, the last one again and again (None: it
    answers); `seen` keeps each call's `CallContext`."""

    refusals: dict[str, list[BaseException | None]]

    def __post_init__(self) -> None:
        self.calls: dict[str, int] = {}
        self.seen: list[CallContext] = []

    def _answer(self, operation: str, value: Any) -> Any:
        self.calls[operation] = self.calls.get(operation, 0) + 1
        self.seen.append(current_call_context())
        pending = self.refusals.get(operation)
        if pending:
            refusal = pending.pop(0) if len(pending) > 1 else pending[0]
            if refusal is not None:
                raise refusal
        return value

    def list_projects(self, workspace_id: str) -> list:
        return self._answer("list_projects", [])

    def get_project(self, project_id: int) -> Any:
        return self._answer("get_project", None)

    def get_task(self, task_id: int, card_only: bool = False) -> Any:
        return self._answer("get_task", None)

    def update_task(self, task_id: int, changes: Any) -> Any:
        return self._answer("update_task", None)

    def delete_task(self, task_id: int) -> None:
        return self._answer("delete_task", None)

    def archive_task(self, task_id: int) -> Any:
        return self._answer("archive_task", None)

    def board(self, workspace_id: str, **_: Any) -> Any:
        return self._answer("board", None)

    def delete_project(self, project_id: int) -> None:
        return self._answer("delete_project", None)

    def update_workflow(self, *_: Any) -> Any:
        return self._answer("update_workflow", None)

    def get_coordinator(self, coordinator: str) -> Any:
        return self._answer("get_coordinator", None)

    def configure_coordinator(self, *_: Any) -> Any:
        return self._answer("configure_coordinator", None)

    def talk_to_coordinator(self, *_: Any) -> Any:
        return self._answer("talk_to_coordinator", None)

    def update_coordinator_settings(self, *_: Any) -> Any:
        return self._answer("update_coordinator_settings", None)

    def agent_tools(self, session_id: str) -> list[str]:
        return self._answer("agent_tools", [f"tool_of_{session_id}"])

    def agent_operation(
        self, session_id: str, tool: str, arguments: dict[str, Any]
    ) -> dict[str, Any]:
        time.sleep(float(arguments.get("sleep", 0)))
        return self._answer(
            "agent_operation", {"session": session_id, "tool": tool, "got": arguments}
        )


REFUSALS: dict[str, tuple[BaseException, str, bool]] = {
    "get_project": (WorkNotFound("No project 1"), "NOT_FOUND", False),
    "get_task": (
        PermissionDeniedError(message="Not yours"),
        "PERMISSION_DENIED",
        False,
    ),
    "delete_task": (WorkInvalid("Archive it first."), "INVALID_ARGUMENT", False),
    "update_task": (
        WorkConflict("Read it again.", version=7),
        "VERSION_CONFLICT",
        False,
    ),
    "list_projects": (WorkUnavailable("Not serving"), "UNAVAILABLE", True),
    "archive_task": (WorkUnknown("It may be done."), "RESULT_UNKNOWN", False),
    "board": (RuntimeError("the database said no"), "INTERNAL", False),
    "update_workflow": (
        WorkInvalid("A workflow has at most 15 columns.", element="column:c16"),
        "INVALID_ARGUMENT",
        False,
    ),
    "get_coordinator": (
        WorkNotFound("No coordinator project:1"),
        "NOT_FOUND",
        False,
    ),
    "configure_coordinator": (
        PermissionDeniedError(message="Read only"),
        "PERMISSION_DENIED",
        False,
    ),
    "talk_to_coordinator": (
        WorkInvalid("Its coordinator is off: switch it on first."),
        "INVALID_ARGUMENT",
        False,
    ),
    "update_coordinator_settings": (
        WorkConflict("Read them again."),
        "VERSION_CONFLICT",
        False,
    ),
}

REQUESTS: dict[str, tuple[Any, Any]] = {
    "get_project": (pb.GetProjectRequest(project_id=1), pb.GetProjectResponse),
    "get_task": (pb.GetTaskRequest(task_id=1), pb.GetTaskResponse),
    "delete_task": (pb.DeleteTaskRequest(task_id=1), pb.DeleteTaskResponse),
    "update_task": (pb.UpdateTaskRequest(task_id=1), pb.UpdateTaskResponse),
    "list_projects": (pb.ListProjectsRequest(workspace_id=WS), pb.ListProjectsResponse),
    "archive_task": (pb.ArchiveTaskRequest(task_id=1), pb.ArchiveTaskResponse),
    "board": (pb.BoardRequest(workspace_id=WS), pb.BoardResponse),
    "update_workflow": (
        pb.UpdateWorkflowRequest(workspace_id=WS, workflow_id=1, definition=b"{}"),
        pb.UpdateWorkflowResponse,
    ),
    "get_coordinator": (
        pb.GetCoordinatorRequest(coordinator="project:1"),
        pb.GetCoordinatorResponse,
    ),
    "configure_coordinator": (
        pb.ConfigureCoordinatorRequest(coordinator="project:1", enabled=True),
        pb.ConfigureCoordinatorResponse,
    ),
    "talk_to_coordinator": (
        pb.TalkToCoordinatorRequest(coordinator="project:1", text="Hello"),
        pb.TalkToCoordinatorResponse,
    ),
    "update_coordinator_settings": (
        pb.UpdateCoordinatorSettingsRequest(
            workspace_id=WS, settings=pb.CoordinatorSettings()
        ),
        pb.UpdateCoordinatorSettingsResponse,
    ),
}


def _raw(client: WorkSecondaryAdapterNATSClient, operation: str) -> Any:
    """The response of one call, as it is on the wire."""
    request, response_cls = REQUESTS[operation]
    request.context.CopyFrom(client._rpc._context())
    return client._rpc._call(f"abi.svc.work.v1.{operation}", request, response_cls)


def test_each_refusal_goes_on_the_wire_with_its_code(nats_url):
    stub = Refusing({op: [exc] for op, (exc, _, _) in REFUSALS.items()})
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
            conflict = _raw(client, "update_task")
            assert conflict.conflict_detail.stored_version == 7
            assert _raw(client, "update_workflow").invalid_element == "column:c16"
            assert not _raw(client, "delete_task").HasField("conflict_detail")
            # A fault of the service says nothing of its cause.
            assert _raw(client, "board").error.message == "internal error"
    finally:
        remote.stop()


def test_the_delete_of_a_project_waits_longer_than_another_call(nats_url):
    """The sandboxes of its agents go in the call: longer than a client waits for an answer by default."""

    class Slow:
        def delete_project(self, project_id: int) -> None:
            time.sleep(1.5)

        def delete_task(self, task_id: int) -> None:
            time.sleep(1.5)

    remote = Served(Slow(), nats_url)
    try:
        client = remote.client("api", timeout_seconds=1, unavailable_seconds=0.2)
        with as_service_account("api"):
            client.delete_project(1)
            with pytest.raises(WorkUnknown):
                client.delete_task(1)
    finally:
        remote.stop()


def test_a_call_naming_a_workspace_and_no_container_is_invalid(nats_url):
    """An SDK 0.2 envelope: refused as the request's fault, not the service's (never "result unknown")."""
    stub = Refusing({})
    remote = Served(stub, nats_url)
    try:
        client = remote.client("api")
        with as_service_account("api"):
            request = pb.ListProjectsRequest(workspace_id=WS)
            request.context.CopyFrom(client._rpc._context())
            request.context.workspace_id = WS
            request.context.container = ""
            answer = client._rpc._call(
                "abi.svc.work.v1.list_projects", request, pb.ListProjectsResponse
            )
        assert answer.error.code == "INVALID_ARGUMENT"
        assert "container" in answer.error.message
        assert stub.seen == []
    finally:
        remote.stop()


def test_the_client_raises_what_the_service_raised(nats_url):
    stub = Refusing({op: [exc] for op, (exc, _, _) in REFUSALS.items()})
    remote = Served(stub, nats_url)
    try:
        client = remote.client("api", unavailable_seconds=0.2)
        with as_service_account("api"):
            with pytest.raises(WorkNotFound, match="No project 1"):
                client.get_project(1)
            with pytest.raises(PermissionDeniedError, match="Not yours"):
                client.get_task(1)
            with pytest.raises(WorkInvalid, match="Archive it first") as invalid:
                client.delete_task(1)
            assert invalid.value.element is None
            with pytest.raises(WorkInvalid, match="15 columns") as refused:
                client.update_workflow(WS, 1, {}, 3)
            assert refused.value.element == "column:c16"
            with pytest.raises(WorkConflict) as conflict:
                client.update_task(1, TaskChanges(title="x"))
            assert conflict.value.version == 7
            with pytest.raises(WorkUnavailable):
                client.list_projects(WS)
            with pytest.raises(WorkUnknown):
                client.archive_task(1)
            with pytest.raises(WorkUnknown):
                client.board(WS)
    finally:
        remote.stop()


def test_only_an_unavailable_call_is_sent_again(nats_url):
    """An engine that does not hold the work lease did nothing: the call goes again until one serves. A call whose
    result is not known is never sent again."""
    unavailable = WorkUnavailable("Not serving")
    stub = Refusing(
        {
            "list_projects": [unavailable, unavailable, None],
            "archive_task": [WorkUnknown("It may be done.")],
        }
    )
    remote = Served(stub, nats_url)
    try:
        client = remote.client("api", unavailable_seconds=10)
        with as_service_account("api"):
            assert client.list_projects(WS) == []
            assert stub.calls["list_projects"] == 3
            with pytest.raises(WorkUnknown):
                client.archive_task(1)
            assert stub.calls["archive_task"] == 1
    finally:
        remote.stop()


def test_with_no_engine_a_call_is_unavailable(nats_url):
    client = WorkSecondaryAdapterNATSClient(
        nats_url, TEST_TOKENS.source("api"), timeout_seconds=2, unavailable_seconds=0.1
    )
    try:
        with as_service_account("api"), pytest.raises(WorkUnavailable):
            client.get_project(1)
        with as_service_account("api"), pytest.raises(WorkUnavailable):
            client.read_file(1, 1)
    finally:
        client.close_connection()


def test_the_caller_comes_from_the_call_never_from_the_message(nats_url):
    stub = Refusing({})
    remote = Served(stub, nats_url)
    alice = Principal(id="usr_alice", kind="user")
    try:
        api, module = remote.client("api"), remote.client("some-module")
        acting = CallContext(principal=Principal(id="api", kind="service_account"))
        with use_call_context(replace(acting, on_behalf_of=alice)):
            api.list_projects(WS)
            # A module's own token carries no user: naming one in its call gives nothing of hers.
            module.list_projects(WS)
        with as_service_account("some-module"):
            # A user named in the message is not read.
            request = pb.ListProjectsRequest(workspace_id=WS)
            request.context.CopyFrom(module._rpc._context())
            request.context.principal_id = "usr_alice"
            module._rpc._call(
                "abi.svc.work.v1.list_projects", request, pb.ListProjectsResponse
            )
        by_api, by_module, by_message = stub.seen
        assert (by_api.principal.id, by_api.on_behalf_of) == ("api", alice)
        assert (by_module.principal.id, by_module.on_behalf_of) == ("some-module", None)
        assert (by_message.principal.id, by_message.on_behalf_of) == (
            "some-module",
            None,
        )
    finally:
        remote.stop()


@pytest.mark.alone
def test_an_agents_tool_call_goes_as_its_caller_with_its_json_and_waits_long(nats_url):
    """The tools of a work agent's session: the arguments and the answer travel as JSON, the caller is the call's, a
    refusal keeps its class, and a call may take longer than the client's default (a Master's write waits for its
    person)."""
    stub = Refusing(
        {
            "agent_operation": [
                None,
                None,
                WorkNotFound("not one"),
                WorkInvalid("No task #9."),
            ]
        }
    )
    remote = Served(stub, nats_url)
    alice = Principal(id="usr_alice", kind="user")
    try:
        client = remote.client("api", timeout_seconds=1, unavailable_seconds=0.2)
        acting = CallContext(principal=Principal(id="api", kind="service_account"))
        with use_call_context(replace(acting, on_behalf_of=alice)):
            assert client.agent_tools("sess-1") == ["tool_of_sess-1"]
            answer = client.agent_operation(
                "sess-1",
                "coordinator_show",
                {"task": 44, "steps": ["land"], "body": {"a": [1, None]}},
            )
            assert answer == {
                "session": "sess-1",
                "tool": "coordinator_show",
                "got": {"task": 44, "steps": ["land"], "body": {"a": [1, None]}},
            }
            # Past the client's default of 1 s.
            slow = client.agent_operation("sess-1", "master_api", {"sleep": 1.5})
            assert slow["tool"] == "master_api"
            with pytest.raises(WorkNotFound, match="not one"):
                client.agent_operation("sess-1", "coordinator_status", {})
            with pytest.raises(WorkInvalid, match="No task #9"):
                client.agent_operation("sess-1", "coordinator_show", {"task": 9})
        assert {(c.principal.id, c.on_behalf_of) for c in stub.seen} == {("api", alice)}
        # A request whose arguments are not JSON is refused before the service.
        with use_call_context(replace(acting, on_behalf_of=alice)):
            request = pb.AgentOperationRequest(
                session_id="sess-1", tool="x", arguments_json="{"
            )
            request.context.CopyFrom(client._rpc._context())
            refused = client._rpc._call(
                "abi.svc.work.v1.agent_operation", request, pb.AgentOperationResponse
            )
        assert refused.error.code == "INVALID_ARGUMENT"
        assert stub.calls["agent_operation"] == 4
    finally:
        remote.stop()


def test_an_agents_tool_call_goes_again_only_while_no_engine_answers(nats_url):
    """A tool may write: once an engine answered that it is unavailable (which it may say after the write), the call
    is not sent again, as a read is."""
    unavailable = WorkUnavailable("The agent session service is not available")
    stub = Refusing(
        {"agent_operation": [unavailable, None], "agent_tools": [unavailable, None]}
    )
    remote = Served(stub, nats_url)
    alice = Principal(id="usr_alice", kind="user")
    try:
        client = remote.client("api", unavailable_seconds=5)
        acting = CallContext(principal=Principal(id="api", kind="service_account"))
        with use_call_context(replace(acting, on_behalf_of=alice)):
            with pytest.raises(WorkUnavailable, match="agent session service"):
                client.agent_operation("sess-1", "coordinator_note", {"task": 4})
            assert client.agent_tools("sess-1") == ["tool_of_sess-1"]
        assert (stub.calls["agent_operation"], stub.calls["agent_tools"]) == (1, 2)
    finally:
        remote.stop()


def test_a_call_without_a_valid_token_is_refused(nats_url):
    stub = Refusing({})
    remote = Served(stub, nats_url)
    try:

        class Forged:
            identity = "api"

            def token_for(self, *args: Any) -> str:
                return "not-a-token"

        client = WorkSecondaryAdapterNATSClient(nats_url, Forged())  # type: ignore[arg-type]
        remote.clients.append(client)
        with as_service_account("api"), pytest.raises(PermissionDeniedError):
            client.list_projects(WS)
        assert stub.calls == {}
    finally:
        remote.stop()


def test_a_file_of_25_mb_goes_and_comes_back_in_chunks(nats_url, served):  # noqa: F811 - the fixture
    """The largest file a task takes: never one NATS message (the broker's limit is 1 MB here)."""
    remote = Served(served, nats_url)
    data = bytes(range(256)) * (MAX_FILE_SIZE // 256)
    assert len(data) == MAX_FILE_SIZE
    try:
        work = remote.client("api")
        with as_service_account("engine"):
            project = work.create_project(WS, NewProject("web"))
            task = work.create_task(project.id, NewTask("Fix the login"))
            added = work.add_file(task.id, "dump.bin", "application/octet-stream", data)
            assert added.size == MAX_FILE_SIZE
            assert work.read_file(task.id, added.id).data == data
    finally:
        remote.stop()


# -- IAM over NATS ------------------------------------------------------------------------------


@dataclass
class World:
    h: IAMHarness
    served: Served
    service: WorkService
    workspace: str
    people: dict[str, Any]

    def as_(self, who: str):
        """A call `api` makes for that person, as Nexus does."""
        return use_call_context(
            self.h.context(actor="api", on_behalf_of=self.people[who])
        )


@pytest.fixture
def world(nats_url, work_store, object_storage) -> Iterator[World]:
    iam = contract_iam()
    iam._register_catalog(FEATURES)
    h = IAMHarness(iam)
    workspace = h.register(WS)
    people = {}
    for role in ("viewer", "member", "admin"):
        people[role] = h.user(role)
        h.attach(f"builtin.{role}", people[role].id, workspace)
        uses_the_features(h, people[role].id, workspace)
    people["stranger"] = h.user("stranger")
    h.attach("builtin.admin", people["stranger"].id, h.register("ws-2"))
    # One host: a short lease is lost on a loaded machine, and nothing here takes it over
    host = WorkHost(work_store, object_storage, lease_seconds=10.0)
    service = WorkService(host)
    service.set_services(IEngine.Services(iam=iam))
    host.start()
    wait_for(lambda: host.serving)
    remote = Served(service, nats_url)
    try:
        yield World(h, remote, service, workspace, people)
    finally:
        remote.stop()
        host.stop()


def test_over_nats_a_caller_without_the_right_is_refused(world: World, monkeypatch):
    work = world.served.client("api")
    with world.as_("admin"):
        project = work.create_project(WS, NewProject("web"))
        task = work.create_task(project.id, NewTask("Fix the login", stage="qa"))
        added = work.add_file(task.id, "spec.md", "text/markdown", b"# Spec")

    uploads: list[int] = []
    add_file = world.service.add_file

    def counted(task_id: int, *rest: Any) -> Any:
        uploads.append(task_id)
        return add_file(task_id, *rest)

    monkeypatch.setattr(world.service, "add_file", counted)
    with world.as_("viewer"):
        assert [t.id for t in work.board(WS).tasks] == [task.id]
        assert work.get_task(task.id).task.id == task.id
        assert work.read_file(task.id, added.id).data == b"# Spec"
        for write in (
            lambda: work.create_task(project.id, NewTask("Write the spec")),
            lambda: work.add_note(task.id, "Seen."),
            lambda: work.update_project(project.id, ProjectChanges(name="site")),
            # Refused at the transfer's open, before a byte is sent.
            lambda: work.add_file(task.id, "b.txt", "text/plain", b"b" * 4096),
        ):
            with pytest.raises(PermissionDeniedError):
                write()
    # QA to Done waits for an approver.
    with world.as_("member"), pytest.raises(PermissionDeniedError):
        work.approve_stage(task.id)
    with world.as_("stranger"):
        assert work.board(WS).tasks == ()
        assert work.list_projects(WS) == []
        for call in (
            lambda: work.get_task(task.id),
            lambda: work.read_file(task.id, added.id),
            lambda: work.add_file(task.id, "c.txt", "text/plain", b"c"),
        ):
            with pytest.raises(WorkNotFound):
                call()
    assert uploads == []


def test_over_nats_a_member_s_create_past_a_gate_of_you_is_refused(world: World):
    """A task made in Done (past QA to Done, on Standard) is an approval: a Member's is refused over NATS and nothing
    is made; an Admin's is made. Made in In progress, it approves nothing."""
    work = world.served.client("api")
    with world.as_("admin"):
        project = work.create_project(WS, NewProject("web"))
    with world.as_("member"):
        with pytest.raises(PermissionDeniedError):
            work.create_task(project.id, NewTask("Ship it", stage="done"))
        assert work.board(WS).tasks == ()
        started = work.create_task(project.id, NewTask("Build it", stage="in_progress"))
        assert started.stage == "in_progress"
    with world.as_("admin"):
        assert (
            work.create_task(project.id, NewTask("Ship it", stage="done")).stage
            == "done"
        )


def test_over_nats_a_workspace_that_caps_work_at_read_refuses_each_write(world: World):
    """With `service:work` at `read` on Access › Services, every write over NATS is refused for everyone in the
    workspace, its admins too. Reads still work."""
    work = world.served.client("api")
    with world.as_("admin"):
        project = work.create_project(WS, NewProject("web"))
        task = work.create_task(project.id, NewTask("Fix the login", stage="qa"))
        other = work.create_task(project.id, NewTask("Write the spec"))
        added = work.add_file(task.id, "spec.md", "text/markdown", b"# Spec")
        work.link_tasks(task.id, other.id)
        standard = next(w for w in work.list_workflows(WS) if w.default)

    with as_service_account("engine"):
        cap = world.h.iam.create_policy(
            "Work read only",
            {"version": "2026-10-13", "statements": cap_statements("read")},
        )
        for who in ("admin", "member"):
            world.h.iam.attach_policy(cap.id, world.people[who].id, world.workspace)

    writes: dict[str, Callable[[], Any]] = {
        "create_project": lambda: work.create_project(WS, NewProject("api")),
        "update_project": lambda: work.update_project(
            project.id, ProjectChanges(name="site")
        ),
        "delete_project": lambda: work.delete_project(project.id),
        "create_task": lambda: work.create_task(project.id, NewTask("New")),
        "update_task": lambda: work.update_task(task.id, TaskChanges(title="Other")),
        "move_task": lambda: work.move_task(other.id, "ready"),
        "archive_task": lambda: work.archive_task(task.id),
        "unarchive_task": lambda: work.unarchive_task(task.id),
        "delete_task": lambda: work.delete_task(other.id),
        "add_note": lambda: work.add_note(task.id, "Seen."),
        "add_file": lambda: work.add_file(task.id, "b.txt", "text/plain", b"b"),
        "link_tasks": lambda: work.link_tasks(other.id, task.id),
        "unlink_tasks": lambda: work.unlink_tasks(task.id, other.id),
        "remove_file": lambda: work.remove_file(task.id, added.id),
        "approve_stage": lambda: work.approve_stage(task.id),
        "start_run": lambda: work.start_run(other.id, "scoping"),
        "stop_run": lambda: work.stop_run(task.id, "r1"),
        "create_workflow": lambda: work.create_workflow(WS, "Light"),
        "update_workflow": lambda: work.update_workflow(
            WS, standard.id, standard.definition, standard.version
        ),
        "set_default_workflow": lambda: work.set_default_workflow(WS, standard.id),
        "delete_workflow": lambda: work.delete_workflow(WS, standard.id),
    }
    for who in ("admin", "member"):
        refused = []
        with world.as_(who):
            for name, write in writes.items():
                try:
                    write()
                except PermissionDeniedError:
                    refused.append(name)
        assert refused == list(writes), who

    with world.as_("admin"):
        assert [p.id for p in work.list_projects(WS)] == [project.id]
        assert work.get_project(project.id).name == "web"
        assert {t.id for t in work.board(WS).tasks} == {task.id, other.id}
        assert [lk.other_id for lk in work.get_task(task.id).links] == [other.id]
        assert work.read_file(task.id, added.id).data == b"# Spec"
        assert work.get_workflow(WS, standard.id).id == standard.id


def test_a_client_engine_s_services_work_reaches_the_serving_engine_as_its_caller(
    world: World,
):
    """A second API process (a client engine) has no work service of its own: its `services.work` is the NATS
    client that `build_clients` gives it, which calls the serving engine's service for the user of each call."""
    wiring = EngineNATSDependencies(
        NATSConfiguration(nats_url=world.served.nats_url), TEST_TOKENS.source("engine")
    )
    try:
        services = wiring.build_clients(
            MagicMock(), cache_tiers=[], emit_message_events=False, work=True
        )
        work = services.work
        assert isinstance(work, WorkSecondaryAdapterNATSClient)
        with world.as_("admin"):
            project = work.create_project(WS, NewProject("web"))
            task = work.create_task(project.id, NewTask("Fix the login"))
        assert task.owner_id == world.people["admin"].id
        # The serving engine's service has it.
        with as_service_account("engine"):
            assert world.service.get_task(task.id).task.title == "Fix the login"
        with world.as_("viewer"), pytest.raises(PermissionDeniedError):
            work.add_note(task.id, "Seen.")
        with world.as_("stranger"), pytest.raises(WorkNotFound):
            work.get_task(task.id)
    finally:
        wiring.close()


def test_over_nats_check_add_file_refuses_as_an_upload_and_adds_nothing(world: World):
    """A route calls `check_add_file` before it reads an upload's body: on a client engine, the NATS client opens an
    upload and closes it unstarted, so the service's own check answers and no file is added."""
    work = world.served.client("api")
    with world.as_("admin"):
        project = work.create_project(WS, NewProject("web"))
        task = work.create_task(project.id, NewTask("Fix the login"))
        work.check_add_file(task.id)
    with world.as_("member"):
        work.check_add_file(task.id)
    with world.as_("viewer"), pytest.raises(PermissionDeniedError):
        work.check_add_file(task.id)
    with world.as_("stranger"), pytest.raises(WorkNotFound):
        work.check_add_file(task.id)
    with world.as_("admin"), pytest.raises(WorkNotFound):
        work.check_add_file(task.id + 1000)

    with as_service_account("engine"):
        cap = world.h.iam.create_policy(
            "Work read only",
            {"version": "2026-10-13", "statements": cap_statements("read")},
        )
        world.h.iam.attach_policy(cap.id, world.people["admin"].id, world.workspace)
    with world.as_("admin"), pytest.raises(PermissionDeniedError):
        work.check_add_file(task.id)

    with as_service_account("engine"):
        assert world.service.get_task(task.id).files == ()


# -- coordinators and Masters over NATS, with IAM ------------------------------------------------


@pytest.fixture
def coordinated(nats_url, work_store, object_storage) -> Iterator[World]:
    """The IAM world, its organisation's coordinators and Masters composed (no agent session service)."""
    iam = contract_iam()
    iam._register_catalog(NEXUS)
    h = IAMHarness(iam)
    workspace = h.register(WS)
    people = {}
    for role in ("viewer", "member", "admin"):
        people[role] = h.user(role)
        h.attach(f"builtin.{role}", people[role].id, workspace)
    people["other"] = h.user("other")
    h.attach("builtin.member", people["other"].id, workspace)
    people["owner"] = h.user("owner")
    h.attach("builtin.admin", people["owner"].id, org())
    holder: list[WorkService] = []
    host = WorkHost(
        work_store,
        object_storage,
        lease_seconds=5.0,
        organisation_of=lambda w: holder[0].organisation_of(w),
    )
    service = WorkService(host)
    holder.append(service)
    service.set_services(IEngine.Services(iam=iam))
    host.bind_organisations(service.organisation_binding())
    host.start()
    wait_for(lambda: host.serving)
    remote = Served(service, nats_url)
    try:
        yield World(h, remote, service, workspace, people)
    finally:
        remote.stop()
        host.stop()


def test_over_nats_a_member_switches_on_their_own_coordinator_alone(
    coordinated: World,
):
    world = coordinated
    work = world.served.client("api")
    with world.as_("admin"):
        project = work.create_project(WS, NewProject("web"))
    key = f"project:{project.id}"
    with world.as_("member"):
        on = work.configure_coordinator(key, True)
        assert (on.key, on.enabled) == (key, True)
        assert {c.key: c.enabled for c in work.list_coordinators(WS)}[key] is True
    with world.as_("other"):
        # Their own coordinator of the project, still off; the Member's is not found.
        assert work.get_coordinator(key).enabled is False
        with pytest.raises(WorkNotFound):
            work.get_coordinator(f"{key}:{world.people['member'].id}")
    with world.as_("viewer"):
        # A Viewer reads; a coordinator acts for its person, which takes write.
        assert work.get_coordinator(key).enabled is False
        with pytest.raises(PermissionDeniedError):
            work.configure_coordinator(key, True)
    with world.as_("member"):
        assert work.get_coordinator(key).enabled is True


def test_over_nats_an_org_admin_updates_the_settings_and_a_member_is_refused(
    coordinated: World,
):
    world = coordinated
    work = world.served.client("api")
    with world.as_("owner"):
        settings = work.get_coordinator_settings(WS)
        changed = work.update_coordinator_settings(
            WS, replace(settings, quiet_minutes=settings.quiet_minutes + 1)
        )
        assert changed.version > settings.version
        with pytest.raises(WorkConflict):
            work.update_coordinator_settings(WS, settings)
    for who in ("member", "admin"):
        with world.as_(who):
            for call in (
                lambda: work.get_coordinator_settings(WS),
                lambda: work.update_coordinator_settings(WS, changed),
            ):
                with pytest.raises((WorkNotFound, PermissionDeniedError)):
                    call()


def test_over_nats_a_workspace_that_caps_work_at_read_refuses_each_coordinator_write(
    coordinated: World,
):
    """With `service:work` at `read`, each write on a person's coordinators of the workspace is refused over NATS;
    their reads still work."""
    world = coordinated
    work = world.served.client("api")
    with world.as_("admin"):
        project = work.create_project(WS, NewProject("web"))
    key = f"project:{project.id}"
    with world.as_("member"):
        work.configure_coordinator(key, True)
        said = work.talk_to_coordinator(key, "Hello")
        thread = work.open_coordinator_thread(key, "Release", "Plan it.")
    with as_service_account("engine"):
        cap = world.h.iam.create_policy(
            "Work read only",
            {"version": "2026-10-13", "statements": cap_statements("read")},
        )
        world.h.iam.attach_policy(cap.id, world.people["member"].id, world.workspace)

    writes: dict[str, Callable[[], Any]] = {
        "configure_coordinator": lambda: work.configure_coordinator(key, False),
        "configure_workspace": lambda: work.configure_coordinator(
            f"workspace:{WS}", True
        ),
        "talk_to_coordinator": lambda: work.talk_to_coordinator(key, "Again"),
        "mark_coordinator_read": lambda: work.mark_coordinator_read(key, said.id),
        "wake_coordinator": lambda: work.wake_coordinator(key),
        "open_coordinator_thread": lambda: work.open_coordinator_thread(
            key, "Other", "Plan it."
        ),
        "close_coordinator_thread": lambda: work.close_coordinator_thread(
            key, thread.id
        ),
    }
    refused = []
    with world.as_("member"):
        for name, write in writes.items():
            try:
                write()
            except PermissionDeniedError:
                refused.append(name)
        assert refused == list(writes)
        assert work.get_coordinator(key).enabled is True
        assert said.id in [e.id for e in work.read_coordinator_log(key).entries]
        assert [t.id for t in work.list_coordinator_threads(key)] == [thread.id]
