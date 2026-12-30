"""SDK work facade: wire values, models, the work errors, resending while no
engine holds the work, and a file's bytes on the transfer stream."""

import asyncio
import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from naas_abi_proto.work.v1 import work_pb2 as pb
from nats.errors import NoRespondersError

from naas_abi_sdk.permissions import default_manifest
from naas_abi_sdk.services import FACTORIES
from naas_abi_sdk.services.errors import NotFound, PermissionDenied
from naas_abi_sdk.services.models import (
    BoardWorkflow,
    Landing,
    Project,
    PullRequest,
    PullRequestCheck,
    Task,
    TaskDetail,
    TaskLanding,
)
from naas_abi_sdk.services.work import (
    MAX_FILE_SIZE,
    WorkBusy,
    WorkConflict,
    WorkInvalid,
    WorkResultUnknown,
    WorkService,
    WorkUnavailable,
)
from naas_abi_sdk.transport import RPCError


class Engine:
    """The ``WorkClient`` of a test: each operation gives its next answers (an
    exception is raised; the last answer repeats) and records its requests."""

    def __init__(self, **answers):
        self.answers = {op: list(a) for op, a in answers.items()}
        self.requests: dict[str, list] = {}
        self._transport = Streams()
        self._transfer = self._transport.call
        self._transport.call = self._timed
        self.timeouts: dict[str, float] = {}

    async def _timed(self, subject, request, response, *, timeout=None, **options):
        """A call with a time limit of its own; any other is a transfer's."""
        if timeout is None:
            return await self._transfer(subject, request, response, **options)
        operation = subject.rsplit(".", 1)[1]
        self.timeouts[operation] = timeout
        return await getattr(self, operation)(request)

    def __getattr__(self, operation):
        async def call(request):
            self.requests.setdefault(operation, []).append(request)
            answers = self.answers[operation]
            answer = answers.pop(0) if len(answers) > 1 else answers[0]
            if isinstance(answer, BaseException):
                raise answer
            return answer

        return call


class Streams:
    """A transfer/v1 host: ``frames`` for each start, ``refuse`` at open,
    ``fail`` at the first read after the start (an exception, or "sequence"
    for a frame out of sequence)."""

    def __init__(self):
        self.frames: list[bytes] = []
        self.refuse: BaseException | None = None
        self.fail: BaseException | str | None = None
        self.fail_once = False
        self.opened: list[tuple[str, bytes]] = []
        self.uploaded = b""
        self._left: list[bytes] = []

    async def connect(self):
        return SimpleNamespace(max_payload=1024 * 1024)

    async def call(self, subject, request, response_type, transfer=None):
        operation = subject.rsplit(".", 1)[1]
        if operation == "open":
            if self.refuse is not None:
                raise self.refuse
            self.opened.append((request.operation, request.metadata))
            return response_type(id=f"{'a' * 32}:s", chunk_bytes=64 * 1024)
        if operation == "write":
            self.uploaded += request.data
            return response_type()
        if operation == "start":
            self._left = list(self.frames)
            return response_type()
        if operation == "close":
            return response_type()
        if self.fail == "sequence":
            return response_type(
                data=b"x", frame_end=True, sequence=request.sequence + 5
            )
        if isinstance(self.fail, BaseException):
            fail = self.fail
            if self.fail_once:
                self.fail = None
            raise fail
        if not self._left:
            return response_type(done=True, sequence=request.sequence)
        return response_type(
            data=self._left.pop(0), frame_end=True, sequence=request.sequence
        )


def _work(engine, **options) -> WorkService:
    return WorkService(engine, **options)


def _project(**values) -> pb.Project:
    return pb.Project(**{"id": 1, "workspace_id": "ws-1", "name": "Board", **values})


def _task(**values) -> pb.Task:
    task = pb.Task(
        **{"id": 7, "project_id": 1, "title": "T", "stage": "todo", **values}
    )
    task.created_at.FromDatetime(datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc))
    return task


def _refused(code: str, message: str = "no", **response) -> RPCError:
    answer = pb.UpdateTaskResponse(**response)
    answer.error.code, answer.error.message = code, message
    return RPCError(code, message, response=answer)


def test_the_facade_is_the_work_service_of_a_module():
    assert FACTORIES["work"] is WorkService


def test_a_project_and_a_task_are_models():
    engine = Engine(
        create_project=[pb.CreateProjectResponse(project=_project(version=1))],
        get_task=[
            pb.GetTaskResponse(
                detail=pb.TaskDetail(
                    task=_task(edits={"title": 2}), notes=[pb.TaskNote(id=3, body="n")]
                )
            )
        ],
    )
    project = asyncio.run(_work(engine).create_project("ws-1", "Board"))
    detail = asyncio.run(_work(engine).get_task(7))

    assert project == Project(id=1, workspace_id="ws-1", name="Board", version=1)
    request = engine.requests["create_project"][0]
    assert request.workspace_id == "ws-1"
    assert request.project.name == "Board" and request.project.use_workspace
    assert not request.project.HasField("default_branch")
    assert isinstance(detail, TaskDetail) and isinstance(detail.task, Task)
    assert detail.task.edits == {"title": 2}
    assert detail.task.created_at == datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    assert detail.task.archived_at is None and detail.task.workflow_id is None
    assert detail.notes[0].body == "n"


def test_a_landing_with_nothing_on_a_branch_says_why_and_an_older_engine_says_nothing():
    engine = Engine(
        get_landing=[
            pb.GetLandingResponse(
                landing=pb.TaskLanding(
                    task_id=7,
                    landing=pb.Landing(task_id=7, status="landed", **said),
                )
            )
            for said in ({"nothing": "no_repository"}, {})
        ]
    )
    work = _work(engine)
    found = [asyncio.run(work.get_landing(7)).landing for _ in range(2)]
    assert [landing.nothing for landing in found] == ["no_repository", None]


def test_a_task_s_landing_and_its_pull_request_are_models():
    started = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
    landing = pb.Landing(
        task_id=7,
        status="landing",
        branch="work/7-fix",
        pull_number=41,
        waiting="Checks",
    )
    landing.started_at.FromDatetime(started)
    pull = pb.PullRequestInfo(
        task_id=7,
        number=41,
        state="open",
        repository="github:acme/app",
        checks=[pb.PullRequestCheck(name="ci", state="pending")],
    )
    engine = Engine(
        get_landing=[
            pb.GetLandingResponse(
                landing=pb.TaskLanding(
                    task_id=7, landing=landing, pull_request=pull, lands=False
                )
            )
        ],
        land_task=[pb.LandTaskResponse(landing=landing)],
        discard_landing=[pb.DiscardLandingResponse(landing=landing)],
        open_pull_request=[
            pb.OpenPullRequestResponse(landing=pb.TaskLanding(task_id=7, opening=True))
        ],
    )
    work = _work(engine)
    found = asyncio.run(work.get_landing(7))
    assert isinstance(found, TaskLanding) and isinstance(found.landing, Landing)
    assert found.lands is False
    assert found.landing.started_at == started and found.landing.ended_at is None
    assert found.landing.pull_number == 41 and found.landing.commit is None
    assert isinstance(found.pull_request, PullRequest)
    assert found.pull_request.mergeable is None
    assert found.pull_request.checks == [
        PullRequestCheck(name="ci", state="pending", link=None)
    ]
    assert asyncio.run(work.land_task(7, reopen=True)).status == "landing"
    assert engine.requests["land_task"][0].reopen
    assert asyncio.run(work.discard_landing(7)).task_id == 7
    again = asyncio.run(work.open_pull_request(7))
    assert again.opening and again.landing is None and again.pull_request is None
    assert again.lands is None  # an engine that does not say


def test_a_project_names_its_repository():
    engine = Engine(
        update_project=[
            pb.UpdateProjectResponse(project=_project(repository="github:acme/app"))
        ]
    )
    project = asyncio.run(_work(engine).update_project(1, repository=""))
    assert project.repository == "github:acme/app"
    request = engine.requests["update_project"][0]
    assert request.changes.HasField("repository") and request.changes.repository == ""
    assert not request.changes.HasField("name")


def test_a_task_change_keeps_what_is_none_and_clears_an_empty_list():
    engine = Engine(update_task=[pb.UpdateTaskResponse(task=_task())])
    work = _work(engine)
    asyncio.run(work.update_task(7, title="New", versions={"title": 1}))
    asyncio.run(work.update_task(7, links=[]))

    kept, cleared = (r.changes for r in engine.requests["update_task"])
    assert kept.title == "New" and dict(kept.versions.fields) == {"title": 1}
    assert not kept.HasField("links") and not kept.HasField("description")
    assert cleared.HasField("links") and list(cleared.links.urls) == []
    assert not cleared.HasField("versions") and not cleared.HasField("title")


def test_a_workflow_definition_is_one_json_object_with_exact_integers():
    big = 2**60 + 1
    stored = pb.BoardWorkflow(
        id=4, name="Flow", definition=json.dumps({"limit": big}).encode(), version=3
    )
    engine = Engine(update_workflow=[pb.UpdateWorkflowResponse(workflow=stored)])
    workflow = asyncio.run(
        _work(engine).update_workflow("ws-1", 4, {"limit": big}, version=2)
    )

    request = engine.requests["update_workflow"][0]
    assert json.loads(request.definition) == {"limit": big}
    assert request.version == 2
    assert isinstance(workflow, BoardWorkflow)
    assert workflow.definition == {"limit": big} and workflow.version == 3


def test_a_version_conflict_carries_the_stored_version():
    stale = _refused("VERSION_CONFLICT", "changed")
    stale.response.conflict_detail.stored_version = 9
    engine = Engine(update_task=[stale])
    with pytest.raises(WorkConflict) as conflict:
        asyncio.run(_work(engine).update_task(7, title="x"))
    assert conflict.value.version == 9 and conflict.value.message == "changed"

    engine = Engine(update_task=[_refused("VERSION_CONFLICT")])
    with pytest.raises(WorkConflict) as conflict:
        asyncio.run(_work(engine).update_task(7, title="x"))
    assert conflict.value.version is None


def test_a_busy_refusal_is_work_busy_with_or_without_its_detail():
    """BUSY carries the open task's id where the reply has the field; on a reply
    without it, it is still WorkBusy, with no id (never a protobuf error)."""
    busy = pb.RunScheduleResponse()
    busy.error.code, busy.error.message = "BUSY", "open"
    busy.busy_detail.task_id = 12
    engine = Engine(run_schedule=[RPCError("BUSY", "open", response=busy)])
    with pytest.raises(WorkBusy) as refused:
        asyncio.run(_work(engine).run_schedule(3))
    assert refused.value.task_id == 12

    engine = Engine(update_task=[_refused("BUSY", "open")])
    with pytest.raises(WorkBusy) as refused:
        asyncio.run(_work(engine).update_task(7, title="x"))
    assert refused.value.task_id is None


@pytest.mark.parametrize(
    ("code", "error"),
    [
        ("NOT_FOUND", NotFound),
        ("PERMISSION_DENIED", PermissionDenied),
        ("WORK_REFUSED", PermissionDenied),
        ("INVALID_ARGUMENT", WorkInvalid),
        ("PAYLOAD_TOO_LARGE", WorkInvalid),
        ("RESULT_UNKNOWN", WorkResultUnknown),
        ("INTERNAL", WorkResultUnknown),
    ],
)
def test_each_refusal_is_its_error_and_is_sent_once(code, error):
    engine = Engine(update_task=[_refused(code)])
    with pytest.raises(error):
        asyncio.run(_work(engine).update_task(7, title="x"))
    assert len(engine.requests["update_task"]) == 1


def test_a_call_is_sent_again_while_no_engine_holds_the_work():
    engine = Engine(
        get_project=[
            _refused("UNAVAILABLE"),
            NoRespondersError(),
            pb.GetProjectResponse(project=_project()),
        ]
    )
    project = asyncio.run(_work(engine).get_project(1))
    assert project.id == 1 and len(engine.requests["get_project"]) == 3


def test_a_call_gives_up_after_its_unavailable_time():
    engine = Engine(get_project=[_refused("UNAVAILABLE")])
    with pytest.raises(WorkUnavailable):
        asyncio.run(_work(engine, unavailable_seconds=0.2).get_project(1))
    assert 2 <= len(engine.requests["get_project"]) < 10


def test_a_timeout_is_an_unknown_result_never_sent_again():
    engine = Engine(add_note=[asyncio.TimeoutError()])
    with pytest.raises(WorkResultUnknown):
        asyncio.run(_work(engine).add_note(7, "hello"))
    assert len(engine.requests["add_note"]) == 1


def _file(size: int) -> bytes:
    return pb.TaskFile(id=5, task_id=7, name="a.bin", size=size).SerializeToString()


def test_a_file_s_bytes_travel_on_the_transfer_stream():
    engine = Engine()
    data = bytes(range(256)) * 600  # more than one chunk
    engine._transport.frames = [_file(len(data))]
    added = asyncio.run(_work(engine).add_file(7, "a.bin", "x/y", data))
    assert added.id == 5 and engine._transport.uploaded == data
    operation, metadata = engine._transport.opened[0]
    assert operation == "add_file"
    assert pb.AddFile.FromString(metadata) == pb.AddFile(
        task_id=7, name="a.bin", content_type="x/y", size=len(data)
    )

    engine._transport.frames = [_file(len(data)), data[:1000], data[1000:]]
    content = asyncio.run(_work(engine).read_file(7, 5))
    assert content.file.name == "a.bin" and content.data == data
    assert pb.ReadFile.FromString(engine._transport.opened[1][1]).file_id == 5


def test_a_file_short_of_its_size_is_an_unknown_result():
    engine = Engine()
    engine._transport.frames = [_file(10), b"12345"]
    with pytest.raises(WorkResultUnknown):
        asyncio.run(_work(engine).read_file(7, 5))


def test_a_file_over_25_mb_is_refused_before_it_is_sent():
    engine = Engine()
    with pytest.raises(WorkInvalid, match="25 MB"):
        asyncio.run(_work(engine).add_file(7, "big", "", b"\0" * (MAX_FILE_SIZE + 1)))
    assert engine._transport.opened == []


def test_a_transfer_refusal_is_its_error():
    engine = Engine()
    engine._transport.refuse = RPCError("NOT_FOUND", "no task")
    with pytest.raises(NotFound):
        asyncio.run(_work(engine).read_file(7, 5))

    engine._transport.refuse = NoRespondersError()
    with pytest.raises(WorkUnavailable):
        asyncio.run(_work(engine, unavailable_seconds=0.1).read_file(7, 5))


def test_a_default_grant_never_approves_a_gate():
    from naas_abi_sdk.module import ModuleDependencies

    statements = {
        s["sid"]: s
        for s in default_manifest(ModuleDependencies(services=("work",)))["statements"]
    }
    assert statements["UseWork"]["resources"] == ["abi:work:*"]
    assert statements["NoWorkAdmin"]["effect"] == "Deny"
    assert statements["NoWorkAdmin"]["actions"] == [
        "work:ApproveStage",
        "work:LandTask",
    ]


@pytest.mark.parametrize(
    "fail",
    [
        NoRespondersError(),  # the engine that stored it stopped
        asyncio.TimeoutError(),
        # The transfer host's own refusals: the file may be stored.
        RPCError("NOT_FOUND", "Transfer expired or closed"),
        RPCError("CONFLICT", "Transfer already started; do not replay"),
        RPCError("RESOURCE_EXHAUSTED", "Transfer request capacity reached"),
        RPCError("DEADLINE_EXCEEDED", "Configured operation deadline exceeded"),
        RPCError("UNAUTHENTICATED", "Invalid service token"),
        "sequence",
    ],
)
def test_an_upload_that_breaks_after_its_start_is_never_sent_again(fail):
    """The engine may have stored the file: sending it again could add it twice."""
    engine = Engine()
    engine._transport.frames = [_file(3)]
    engine._transport.fail = fail
    with pytest.raises(WorkResultUnknown):
        asyncio.run(_work(engine).add_file(7, "a.bin", "", b"abc"))
    assert len(engine._transport.opened) == 1


@pytest.mark.parametrize(
    ("code", "error"),
    [
        ("PERMISSION_DENIED", PermissionDenied),
        ("INVALID_ARGUMENT", WorkInvalid),
        ("PAYLOAD_TOO_LARGE", WorkInvalid),
        ("VERSION_CONFLICT", WorkConflict),
    ],
)
def test_the_work_service_s_refusal_after_the_start_keeps_its_class(code, error):
    """The service's own refusals prove that it added nothing."""
    engine = Engine()
    engine._transport.frames = [_file(3)]
    engine._transport.fail = RPCError(code, "refused")
    with pytest.raises(error):
        asyncio.run(_work(engine).add_file(7, "a.bin", "", b"abc"))
    assert len(engine._transport.opened) == 1


def test_an_upload_the_engine_did_not_hold_after_its_start_is_sent_again():
    """UNAVAILABLE after the start is the service's own: that engine does not hold the work, and added nothing."""
    engine = Engine()
    engine._transport.frames = [_file(3)]
    engine._transport.fail = RPCError("UNAVAILABLE", "not the holder")
    engine._transport.fail_once = True
    added = asyncio.run(_work(engine).add_file(7, "a.bin", "", b"abc"))
    assert added.id == 5 and len(engine._transport.opened) == 2


def test_an_upload_no_engine_opens_is_sent_again():
    engine = Engine()
    engine._transport.refuse = NoRespondersError()
    with pytest.raises(WorkUnavailable):
        asyncio.run(_work(engine, unavailable_seconds=0.2).add_file(7, "a", "", b"a"))
    # open_stream gives None for no responders: the transport saw no open.
    assert engine._transport.opened == []

    engine = Engine()
    engine._transport.refuse = RPCError("UNAVAILABLE", "not the holder")
    with pytest.raises(WorkUnavailable):
        asyncio.run(_work(engine, unavailable_seconds=0.2).add_file(7, "a", "", b"a"))


def test_a_read_s_refusal_after_the_start_keeps_its_class():
    """A read changes nothing: a file the work service does not find is not found."""
    engine = Engine()
    engine._transport.fail = RPCError("NOT_FOUND", "no file")
    with pytest.raises(NotFound):
        asyncio.run(_work(engine).read_file(7, 5))


def test_the_sandboxes_of_a_task_and_a_take_over_are_models():
    kept = pb.KeptSandbox(run_id="r1", agent="build", why="unpushed", left=True)
    asked = pb.KeptSandbox(run_id="r1", agent="build", only_copy=False)
    engine = Engine(
        get_task=[pb.GetTaskResponse(detail=pb.TaskDetail(kept=[kept]))],
        check_sandboxes=[pb.CheckSandboxesResponse(sandboxes=[asked])],
        take_over_work=[
            pb.TakeOverWorkResponse(
                taken=pb.TakeOver(
                    task_id=7, branch="work/7", commit="abc", left=["stashed changes"]
                )
            )
        ],
    )
    work = _work(engine)
    [shown] = asyncio.run(work.get_task(7)).kept
    assert (shown.why, shown.left, shown.only_copy) == ("unpushed", True, None)
    [looked] = asyncio.run(work.check_sandboxes(7))
    assert looked.only_copy is False and looked.why is None
    taken = asyncio.run(work.take_over_work(7))
    assert (taken.branch, taken.commit, taken.file) == ("work/7", "abc", None)
    assert taken.left == ["stashed changes"] and not taken.running
    # The engine may wait 20 s for a sandbox: longer than the transport's own limit.
    assert engine.timeouts == {"check_sandboxes": 60.0, "take_over_work": 60.0}
