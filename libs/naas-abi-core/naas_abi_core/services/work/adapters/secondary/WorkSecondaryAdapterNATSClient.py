"""NATS client of ``work``: ``Work``, ``WorkSchedules`` and ``WorkCoordinators`` on the serving engine
(``WorkPrimaryAdapterNATS``).

A client engine's ``services.work``. Each operation is one request and reply (on a private
``nats_rpc.NatsRPCClient``), made for the current call's user; the service's refusals come back as the same
exceptions (``work_nats_contract.raise_for_error``): ``WorkNotFound``, IAM's ``PermissionDeniedError``,
``WorkInvalid``, ``WorkConflict`` (with the stored ``version`` when the service knows it), ``WorkBusy`` (with the
open ``task_id``), ``WorkUnavailable`` and ``WorkUnknown``.

**Again on "unavailable" only.** ``WorkUnavailable`` means that the engine that answered did nothing: it does not
hold the work lease (during a deploy, two engines serve for a short time), or no engine serves. Such a call is sent
again, after 0.05 s doubled up to 1 s, for ``unavailable_seconds`` (by default the call's timeout); then
``WorkUnavailable`` is raised. No other call is sent again: a timeout or a fault can hide a done operation, and
raises ``WorkUnknown``.

**Files.** ``add_file`` uploads the bytes on the work transfer stream (``add_file``), in chunks; ``read_file`` reads
them back in frames (``read_file``). A schedule's files go the same way (``add_schedule_file``,
``read_schedule_file``). A file over 25 MB is refused here, as the board refuses it, before a byte is sent.

**A run's events.** ``run_events`` follows the ``run_events`` transfer stream (``EVENTS_PREFIX``) as ``agent_session``'s
client follows a session (its ``FollowStream``: a reading thread, a bounded buffer, the same backoff): the events of
the run's current stay, which the serving engine keeps, and whose ``seq`` can skip. The first ``open`` is made in the
call, sent again on "unavailable" as a call is, so its refusal (``WorkNotFound``: no such run, or the caller may not
read the task) is raised there. When the stream ends without its last frame (the serving engine drained, a transfer
expired), it is opened again after the last ``seq`` it got; a refusal then (the task was deleted, the caller may no
longer read it) is raised to the reader. After ``reconnect_seconds`` with no engine: ``WorkUnavailable``.

``close_connection()`` closes the client's NATS connection (the engine does it at shutdown).
"""

from __future__ import annotations

import builtins
import json
import time
from collections.abc import Callable, Iterator, Sequence
from datetime import datetime
from typing import Any, NoReturn, Self, TypeVar

from google.protobuf.message import DecodeError, Message
from naas_abi_proto.transfer.v1 import transfer_pb2 as transfer_pb
from naas_abi_proto.work.v1 import work_pb2 as pb
from naas_abi_sdk.services.work import (
    AGENT_OPERATION_SECONDS,
    DELETE_PROJECT_SECONDS,
    SANDBOX_SECONDS,
)
from naas_abi_sdk.transfer import transfer_subject
from nats.errors import NoRespondersError

from naas_abi_core import logger
from naas_abi_core.engine.nats_auth import TokenSource
from naas_abi_core.engine.nats_rpc import (
    NatsRPCClient,
    NatsRPCError,
    NatsRPCPayloadTooLargeError,
)
from naas_abi_core.services.agent_session.adapters.secondary.AgentSessionSecondaryAdapterNATSClient import (
    FollowStream,
    Opened,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import SessionEventStream
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.work.adapters.work_codec import (
    definition_bytes,
    file_from_pb,
    from_pb,
    schedule_file_from_pb,
    timestamp,
    to_pb,
)
from naas_abi_core.services.work.adapters.work_nats_contract import (
    ADD_FILE,
    ADD_SCHEDULE_FILE,
    AUTH_HEADER,
    ELEMENT,
    EVENTS_PREFIX,
    READ_FILE,
    READ_SCHEDULE_FILE,
    RUN_EVENTS,
    SUBJECT_PREFIX,
    TRANSFER_PREFIX,
    raise_after_start,
    raise_for_error,
)
from naas_abi_core.services.work.board.domain import models as board_models
from naas_abi_core.services.work.board.domain.files import check_room
from naas_abi_core.services.work.coordinators.domain.models import LOG_PAGE
from naas_abi_core.services.work.WorkPorts import (
    Board,
    Coordinator,
    CoordinatorLog,
    CoordinatorLogEntry,
    CoordinatorProposal,
    CoordinatorRecipe,
    CoordinatorRequest,
    CoordinatorSettings,
    CoordinatorThread,
    File,
    FileContent,
    KeptSandbox,
    Landing,
    Link,
    MasterRequest,
    MasterState,
    NewProject,
    NewSchedule,
    NewTask,
    Note,
    Project,
    ProjectChanges,
    ReviewRound,
    Run,
    Schedule,
    ScheduleChanges,
    ScheduleFile,
    ScheduleFileContent,
    SendBack,
    SentBack,
    TakeOver,
    Task,
    TaskChanges,
    TaskDetail,
    TaskDiff,
    TaskLanding,
    Work,
    WorkConflict,
    WorkCoordinators,
    Workflow,
    WorkInvalid,
    WorkNotFound,
    WorkSchedules,
    WorkUnavailable,
    WorkUnknown,
)

__all__ = ["WorkSecondaryAdapterNATSClient"]

R = TypeVar("R", bound=Message)
T = TypeVar("T")

FIRST_DELAY_SECONDS = 0.05
MAX_DELAY_SECONDS = 1.0
NO_ENGINE = "No engine serves the work service"
# The chunk size an unstarted check asks for: it sends no byte.
CHECK_CHUNK_BYTES = 64 * 1024


def _final(exc: BaseException) -> bool:
    """A refusal of a run's events that opening the stream again would only repeat."""
    return isinstance(
        exc, (WorkNotFound, WorkInvalid, WorkConflict, PermissionDeniedError)
    )


def _element(response: Message) -> str | None:
    """The part of a workflow a refusal names, in a response that carries one."""
    descriptor: Any = response.DESCRIPTOR
    if ELEMENT not in descriptor.fields_by_name or not response.HasField(ELEMENT):
        return None
    return str(getattr(response, ELEMENT))


class _Stream:
    """Where a transfer is: after an upload's start, the work service may have added the file. A read changes
    nothing: its refusals always keep their class."""

    def __init__(self, upload: bool) -> None:
        self.upload = upload
        self.started = False

    def refuse(self, code: str, message: str) -> NoReturn:
        if self.upload and self.started:
            raise_after_start(code, message)
        raise_for_error(code, message)

    def refused(self, error: Any) -> NoReturn:
        """A transfer's refusal (a ``CallError``)."""
        self.refuse(error.code, error.message)


class _WorkRPC(NatsRPCClient):
    """The wire: request and reply, and the file transfers."""

    def call(
        self,
        operation: str,
        request: Message,
        response_cls: type[R],
        timeout_seconds: float | None = None,
    ) -> R:
        """One call, refusals raised; ``WorkUnavailable`` when no engine serves. ``timeout_seconds``: the client's
        default when None."""
        request.context.CopyFrom(self._context(timeout_seconds))  # type: ignore[attr-defined]
        try:
            response = self._call(
                f"{SUBJECT_PREFIX}.{operation}",
                request,
                response_cls,
                timeout_seconds=timeout_seconds,
            )
        except NoRespondersError:
            raise WorkUnavailable(NO_ENGINE) from None
        except NatsRPCPayloadTooLargeError as exc:
            raise WorkInvalid(str(exc)) from None
        except NatsRPCError as exc:
            raise_for_error(exc.code, str(exc))
        except TimeoutError:
            raise WorkUnknown(
                f"The work service did not answer {operation} in time: it may be done."
            ) from None
        if response.HasField("error"):  # type: ignore[attr-defined]
            error = response.error  # type: ignore[attr-defined]
            detail = response.conflict_detail  # type: ignore[attr-defined]
            busy = getattr(response, "busy_detail", None)
            raise_for_error(
                error.code,
                error.message,
                detail.stored_version if detail.HasField("stored_version") else None,
                task_id=(
                    busy.task_id
                    if busy is not None and busy.HasField("task_id")
                    else None
                ),
                element=_element(response),
            )
        return response

    def transfer(
        self,
        operation: str,
        metadata: Message,
        read: Callable[[Iterator[bytes]], T],
        upload: list[bytes] | None = None,
    ) -> T:
        """One file transfer: ``read`` takes its frames. ``WorkUnavailable`` when no engine opens it (it did
        nothing). After an upload's start, only the service's own refusals keep their class (``raise_after_start``)."""
        stream = _Stream(upload is not None)
        try:
            with self._transfer_stream(
                TRANSFER_PREFIX,
                operation,
                metadata.SerializeToString(),
                stream.refused,
                upload=upload,
            ) as frames:
                if frames is None:
                    raise WorkUnavailable(NO_ENGINE)
                stream.started = True
                return read(frames)
        except NatsRPCPayloadTooLargeError as exc:
            raise WorkInvalid(str(exc)) from None
        except NatsRPCError as exc:
            stream.refuse(exc.code, str(exc))
        except (TimeoutError, NoRespondersError):
            raise WorkUnknown(
                f"The work service did not finish {operation} in time: it may be done."
            ) from None

    def open_events(
        self, task_id: int, run_id: str, after_seq: int, stop: Callable[[], bool]
    ) -> Opened:
        """One ``run_events`` transfer, opened and started: its context (leaving it closes the transfer), its frames,
        and when it opened. Refusals raise; ``WorkUnavailable`` when no engine opens it (nothing is done by a read)."""
        metadata = pb.ReadRunEvents(
            task_id=task_id, run_id=run_id, after_seq=after_seq
        ).SerializeToString()
        stream = self._transfer_stream(
            EVENTS_PREFIX,
            RUN_EVENTS,
            metadata,
            lambda error: raise_for_error(error.code, error.message),
            stop=stop,
        )
        try:
            frames = stream.__enter__()
        except NatsRPCError as exc:
            raise_for_error(exc.code, str(exc))
        except (TimeoutError, NoRespondersError):
            raise WorkUnavailable(
                f"No answer to the open of run {run_id}'s events in time"
            ) from None
        if frames is None:
            stream.__exit__(None, None, None)
            raise WorkUnavailable(NO_ENGINE)
        return stream, frames, time.monotonic()

    def check_open(self, operation: str, metadata: Message) -> None:
        """Open a transfer, then close it unstarted: the open's check (as the caller), and nothing done."""
        request = transfer_pb.OpenRequest(
            operation=operation,
            metadata=metadata.SerializeToString(),
            chunk_bytes=CHECK_CHUNK_BYTES,
        )
        request.context.CopyFrom(self._context())
        try:
            opened = self._call(
                transfer_subject(TRANSFER_PREFIX, "open", ""),
                request,
                transfer_pb.OpenResponse,
            )
        except NoRespondersError:
            raise WorkUnavailable(NO_ENGINE) from None
        except NatsRPCError as exc:
            raise_for_error(exc.code, str(exc))
        except TimeoutError:
            # Nothing is done before a start: the check can be asked again.
            raise WorkUnavailable(
                f"No answer to the {operation} check in time"
            ) from None
        if opened.HasField("error"):
            raise_for_error(opened.error.code, opened.error.message)
        close = transfer_pb.CloseRequest(id=opened.id)
        close.context.CopyFrom(self._context())
        try:
            self._call(
                transfer_subject(TRANSFER_PREFIX, "close", opened.id),
                close,
                transfer_pb.CloseResponse,
            )
        except Exception:  # noqa: BLE001 - the host's idle expiry releases it
            logger.debug(f"Work: an unstarted {operation} check was not closed")


class WorkSecondaryAdapterNATSClient(Work, WorkSchedules, WorkCoordinators):
    """Calls a remote ``WorkPrimaryAdapterNATS`` over NATS."""

    def __init__(
        self,
        nats_url: str,
        credentials: TokenSource,
        timeout_seconds: float = 10.0,
        *,
        unavailable_seconds: float | None = None,
        reconnect_seconds: float = 60.0,
    ) -> None:
        """``unavailable_seconds``: how long a call is sent again while no engine serves (the call's timeout by
        default). ``reconnect_seconds``: how long a run's events stream waits for an engine before it fails."""
        self._rpc = _WorkRPC(
            nats_url, credentials, timeout_seconds, auth_header=AUTH_HEADER
        )
        self.unavailable_seconds = (
            timeout_seconds if unavailable_seconds is None else unavailable_seconds
        )
        self.reconnect_seconds = reconnect_seconds

    def close_connection(self) -> None:
        """Close this client's NATS connection."""
        self._rpc.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close_connection()

    def _again(self, call: Callable[[], T], *, answered: bool = True) -> T:
        """``call``, sent again while an engine answers that it does not serve (it did nothing), for
        ``unavailable_seconds`` at most. ``answered=False``: only while no engine answered at all (`NO_ENGINE`), for a
        call that may write before an engine's own "unavailable"."""
        deadline = time.monotonic() + self.unavailable_seconds
        delay = FIRST_DELAY_SECONDS
        while True:
            try:
                return call()
            except WorkUnavailable as unavailable:
                if not answered and str(unavailable) != NO_ENGINE:
                    raise
                if time.monotonic() + delay > deadline:
                    raise
            time.sleep(delay)
            delay = min(delay * 2, MAX_DELAY_SECONDS)

    def _call(
        self,
        operation: str,
        request: Message,
        response_cls: type[R],
        timeout_seconds: float | None = None,
    ) -> R:
        return self._again(
            lambda: self._rpc.call(
                operation, request, response_cls, timeout_seconds=timeout_seconds
            )
        )

    # -- projects ------------------------------------------------------------------------

    def list_projects(self, workspace_id: str) -> builtins.list[Project]:
        response = self._call(
            "list_projects",
            pb.ListProjectsRequest(workspace_id=workspace_id),
            pb.ListProjectsResponse,
        )
        return [from_pb(p) for p in response.projects]

    def get_project(self, project_id: int) -> Project:
        response = self._call(
            "get_project",
            pb.GetProjectRequest(project_id=project_id),
            pb.GetProjectResponse,
        )
        return from_pb(response.project)

    def create_project(self, workspace_id: str, new: NewProject) -> Project:
        request = pb.CreateProjectRequest(
            workspace_id=workspace_id, project=to_pb(new, pb.NewProject)
        )
        response = self._call("create_project", request, pb.CreateProjectResponse)
        return from_pb(response.project)

    def update_project(self, project_id: int, changes: ProjectChanges) -> Project:
        request = pb.UpdateProjectRequest(
            project_id=project_id, changes=to_pb(changes, pb.ProjectChanges)
        )
        response = self._call("update_project", request, pb.UpdateProjectResponse)
        return from_pb(response.project)

    def delete_project(self, project_id: int) -> None:
        self._call(
            "delete_project",
            pb.DeleteProjectRequest(project_id=project_id),
            pb.DeleteProjectResponse,
            DELETE_PROJECT_SECONDS,
        )

    # -- tasks ---------------------------------------------------------------------------

    def board(
        self,
        workspace_id: str,
        project_id: int | None = None,
        stage: str | None = None,
        archived: bool = False,
        task_ids: Sequence[int] = (),
    ) -> Board:
        request = pb.BoardRequest(
            workspace_id=workspace_id,
            project_id=project_id,
            stage=stage,
            archived=archived,
            task_ids=list(task_ids),
        )
        response = self._call("board", request, pb.BoardResponse)
        return Board(
            tuple(from_pb(t) for t in response.tasks),
            tuple(from_pb(s) for s in response.states),
        )

    def get_task(self, task_id: int, card_only: bool = False) -> TaskDetail:
        response = self._call(
            "get_task",
            pb.GetTaskRequest(task_id=task_id, card_only=card_only),
            pb.GetTaskResponse,
        )
        return from_pb(response.detail)

    def create_task(self, project_id: int, new: NewTask) -> Task:
        request = pb.CreateTaskRequest(
            project_id=project_id, task=to_pb(new, pb.NewTask)
        )
        return from_pb(self._call("create_task", request, pb.CreateTaskResponse).task)

    def update_task(self, task_id: int, changes: TaskChanges) -> Task:
        request = pb.UpdateTaskRequest(
            task_id=task_id, changes=to_pb(changes, pb.TaskChanges)
        )
        return from_pb(self._call("update_task", request, pb.UpdateTaskResponse).task)

    def move_task(self, task_id: int, stage: str, before: int | None = None) -> Task:
        request = pb.MoveTaskRequest(task_id=task_id, stage=stage, before=before)
        return from_pb(self._call("move_task", request, pb.MoveTaskResponse).task)

    def archive_task(self, task_id: int) -> Task:
        response = self._call(
            "archive_task",
            pb.ArchiveTaskRequest(task_id=task_id),
            pb.ArchiveTaskResponse,
        )
        return from_pb(response.task)

    def unarchive_task(self, task_id: int) -> Task:
        response = self._call(
            "unarchive_task",
            pb.UnarchiveTaskRequest(task_id=task_id),
            pb.UnarchiveTaskResponse,
        )
        return from_pb(response.task)

    def delete_task(self, task_id: int) -> None:
        self._call(
            "delete_task", pb.DeleteTaskRequest(task_id=task_id), pb.DeleteTaskResponse
        )

    def add_note(self, task_id: int, body: str) -> Note:
        response = self._call(
            "add_note",
            pb.AddNoteRequest(task_id=task_id, body=body),
            pb.AddNoteResponse,
        )
        return from_pb(response.note)

    def get_changes(self, task_id: int, since: int | None = None) -> TaskDiff:
        request = pb.GetChangesRequest(task_id=task_id, since=since)
        response = self._call("get_changes", request, pb.GetChangesResponse)
        return from_pb(response.changes)

    def list_rounds(self, task_id: int) -> list[ReviewRound]:
        response = self._call(
            "list_rounds",
            pb.ListRoundsRequest(task_id=task_id),
            pb.ListRoundsResponse,
        )
        return [from_pb(r) for r in response.rounds]

    def send_back(self, task_id: int, review: SendBack) -> SentBack:
        request = pb.SendBackRequest(task_id=task_id, review=to_pb(review, pb.SendBack))
        response = self._call("send_back", request, pb.SendBackResponse)
        return SentBack(
            from_pb(response.note), from_pb(response.task), response.repeated
        )

    def add_file(self, task_id: int, name: str, content_type: str, data: bytes) -> File:
        _check_size(name, content_type, data)
        metadata = pb.AddFile(
            task_id=task_id, name=name, content_type=content_type, size=len(data)
        )
        return self._upload(ADD_FILE, metadata, data, _file)

    def check_add_file(self, task_id: int) -> None:
        """Refuses as ``add_file`` does, before any byte is read: no such task (or one the caller may not see), or
        no ``AddFile`` on it. An upload's open, closed at once: nothing is added."""
        metadata = pb.AddFile(task_id=task_id)
        self._again(lambda: self._rpc.check_open(ADD_FILE, metadata))

    def read_file(self, task_id: int, file_id: int) -> FileContent:
        metadata = pb.ReadFile(task_id=task_id, file_id=file_id)
        found, data = self._download(READ_FILE, metadata, file_id, _file)
        return FileContent(found, data)

    def _upload(
        self,
        operation: str,
        metadata: Message,
        data: bytes,
        decode: Callable[[bytes], T],
    ) -> T:
        """An upload of ``data``; its one frame back, decoded."""

        def added(frames: Iterator[bytes]) -> T:
            first = next(frames, None)
            if first is None:
                raise WorkUnknown(
                    "The work service gave no file back: it may be added."
                )
            return decode(first)

        return self._again(
            lambda: self._rpc.transfer(operation, metadata, added, upload=[data])
        )

    def _download(
        self,
        operation: str,
        metadata: Message,
        file_id: int,
        decode: Callable[[bytes], Any],
    ) -> tuple[Any, bytes]:
        """A file read: its first frame decoded, and its bytes."""

        def content(frames: Iterator[bytes]) -> tuple[Any, bytes]:
            first = next(frames, None)
            if first is None:
                raise WorkUnknown("The work service gave no file back.")
            found = decode(first)
            data = b"".join(frames)
            if len(data) != found.size:
                raise WorkUnknown(
                    f"File {file_id} came with {len(data)} bytes, not {found.size}: read it again."
                )
            return found, data

        return self._again(lambda: self._rpc.transfer(operation, metadata, content))

    def link_tasks(self, task_id: int, other_id: int, kind: str = "starts") -> Link:
        request = pb.LinkTasksRequest(task_id=task_id, other_id=other_id, kind=kind)
        return from_pb(self._call("link_tasks", request, pb.LinkTasksResponse).link)

    def unlink_tasks(self, task_id: int, other_id: int) -> None:
        self._call(
            "unlink_tasks",
            pb.UnlinkTasksRequest(task_id=task_id, other_id=other_id),
            pb.UnlinkTasksResponse,
        )

    def remove_file(self, task_id: int, file_id: int) -> File:
        response = self._call(
            "remove_file",
            pb.RemoveFileRequest(task_id=task_id, file_id=file_id),
            pb.RemoveFileResponse,
        )
        return file_from_pb(response.file)

    def approve_stage(self, task_id: int, stage: str | None = None) -> Task:
        request = pb.ApproveStageRequest(task_id=task_id, stage=stage)
        return from_pb(
            self._call("approve_stage", request, pb.ApproveStageResponse).task
        )

    # -- runs ----------------------------------------------------------------------------

    def start_run(self, task_id: int, agent: str) -> Run:
        request = pb.StartRunRequest(task_id=task_id, agent=agent)
        return from_pb(self._call("start_run", request, pb.StartRunResponse).run)

    def stop_run(self, task_id: int, run_id: str) -> Run:
        request = pb.StopRunRequest(task_id=task_id, run_id=run_id)
        return from_pb(self._call("stop_run", request, pb.StopRunResponse).run)

    # Landing

    def get_landing(self, task_id: int) -> TaskLanding:
        request = pb.GetLandingRequest(task_id=task_id)
        return from_pb(
            self._call("get_landing", request, pb.GetLandingResponse).landing
        )

    def land_task(self, task_id: int, reopen: bool = False) -> Landing:
        request = pb.LandTaskRequest(task_id=task_id, reopen=reopen)
        return from_pb(self._call("land_task", request, pb.LandTaskResponse).landing)

    def discard_landing(self, task_id: int) -> Landing:
        request = pb.DiscardLandingRequest(task_id=task_id)
        return from_pb(
            self._call("discard_landing", request, pb.DiscardLandingResponse).landing
        )

    def open_pull_request(self, task_id: int) -> TaskLanding:
        request = pb.OpenPullRequestRequest(task_id=task_id)
        return from_pb(
            self._call("open_pull_request", request, pb.OpenPullRequestResponse).landing
        )

    def check_sandboxes(self, task_id: int) -> list[KeptSandbox]:
        request = pb.CheckSandboxesRequest(task_id=task_id)
        found = self._call(
            "check_sandboxes", request, pb.CheckSandboxesResponse, SANDBOX_SECONDS
        )
        return [from_pb(kept) for kept in found.sandboxes]

    def take_over_work(self, task_id: int) -> TakeOver:
        request = pb.TakeOverWorkRequest(task_id=task_id)
        return from_pb(
            self._call(
                "take_over_work", request, pb.TakeOverWorkResponse, SANDBOX_SECONDS
            ).taken
        )

    def run_events(
        self, task_id: int, run_id: str, after_seq: int = 0
    ) -> SessionEventStream:
        def opener(last: int, stop: Callable[[], bool]) -> Opened:
            return self._rpc.open_events(task_id, run_id, last, stop)

        return self._again(
            lambda: FollowStream(
                None,
                f"run {run_id}",
                max(0, after_seq),
                self.reconnect_seconds,
                opener=opener,
                gaps=True,
                final=_final,
                gone=lambda: WorkUnavailable(NO_ENGINE),
            )
        )

    # -- workflows -----------------------------------------------------------------------

    def list_workflows(self, workspace_id: str) -> builtins.list[Workflow]:
        response = self._call(
            "list_workflows",
            pb.ListWorkflowsRequest(workspace_id=workspace_id),
            pb.ListWorkflowsResponse,
        )
        return [from_pb(w) for w in response.workflows]

    def get_workflow(self, workspace_id: str, workflow_id: int) -> Workflow:
        request = pb.GetWorkflowRequest(
            workspace_id=workspace_id, workflow_id=workflow_id
        )
        return from_pb(
            self._call("get_workflow", request, pb.GetWorkflowResponse).workflow
        )

    def create_workflow(
        self, workspace_id: str, name: str | None = None, copy_of: int | None = None
    ) -> Workflow:
        request = pb.CreateWorkflowRequest(
            workspace_id=workspace_id, name=name, copy_of=copy_of
        )
        response = self._call("create_workflow", request, pb.CreateWorkflowResponse)
        return from_pb(response.workflow)

    def update_workflow(
        self,
        workspace_id: str,
        workflow_id: int,
        definition: dict[str, Any],
        version: int,
    ) -> Workflow:
        try:
            encoded = definition_bytes(definition)
        except ValueError as exc:  # NaN or an infinity
            raise WorkInvalid(f"The workflow has no JSON form: {exc}") from None
        request = pb.UpdateWorkflowRequest(
            workspace_id=workspace_id,
            workflow_id=workflow_id,
            definition=encoded,
            version=version,
        )
        response = self._call("update_workflow", request, pb.UpdateWorkflowResponse)
        return from_pb(response.workflow)

    def delete_workflow(self, workspace_id: str, workflow_id: int) -> None:
        self._call(
            "delete_workflow",
            pb.DeleteWorkflowRequest(
                workspace_id=workspace_id, workflow_id=workflow_id
            ),
            pb.DeleteWorkflowResponse,
        )

    def set_default_workflow(self, workspace_id: str, workflow_id: int) -> Workflow:
        request = pb.SetDefaultWorkflowRequest(
            workspace_id=workspace_id, workflow_id=workflow_id
        )
        response = self._call(
            "set_default_workflow", request, pb.SetDefaultWorkflowResponse
        )
        return from_pb(response.workflow)

    # -- the work agents' tools ----------------------------------------------------------

    def agent_tools(self, session_id: str) -> builtins.list[str]:
        request = pb.AgentToolsRequest(session_id=session_id)
        response = self._call("agent_tools", request, pb.AgentToolsResponse)
        return list(response.tools)

    def agent_operation(
        self, session_id: str, tool: str, arguments: dict[str, Any]
    ) -> dict[str, Any]:
        """A Master's write waits for its person's answer (about 90 s): the call waits for `AGENT_OPERATION_SECONDS`.
        A tool may write: the call goes again only while no engine answered."""
        request = pb.AgentOperationRequest(
            session_id=session_id, tool=tool, arguments_json=json.dumps(arguments)
        )
        response = self._again(
            lambda: self._rpc.call(
                "agent_operation",
                request,
                pb.AgentOperationResponse,
                timeout_seconds=AGENT_OPERATION_SECONDS,
            ),
            answered=False,
        )
        answer: dict[str, Any] = json.loads(response.result_json or "{}")
        return answer

    # -- schedules -----------------------------------------------------------------------

    def list_schedules(
        self, workspace_id: str, project_id: int | None = None
    ) -> builtins.list[Schedule]:
        request = pb.ListSchedulesRequest(
            workspace_id=workspace_id, project_id=project_id
        )
        response = self._call("list_schedules", request, pb.ListSchedulesResponse)
        return [from_pb(s) for s in response.schedules]

    def get_schedule(self, schedule_id: int) -> Schedule:
        response = self._call(
            "get_schedule",
            pb.GetScheduleRequest(schedule_id=schedule_id),
            pb.GetScheduleResponse,
        )
        return from_pb(response.schedule)

    def create_schedule(self, project_id: int, new: NewSchedule) -> Schedule:
        request = pb.CreateScheduleRequest(
            project_id=project_id, schedule=to_pb(new, pb.NewSchedule)
        )
        response = self._call("create_schedule", request, pb.CreateScheduleResponse)
        return from_pb(response.schedule)

    def update_schedule(
        self, schedule_id: int, changes: ScheduleChanges, version: int | None = None
    ) -> Schedule:
        request = pb.UpdateScheduleRequest(
            schedule_id=schedule_id,
            changes=to_pb(changes, pb.ScheduleChanges),
            version=version,
        )
        response = self._call("update_schedule", request, pb.UpdateScheduleResponse)
        return from_pb(response.schedule)

    def pause_schedule(self, schedule_id: int) -> Schedule:
        response = self._call(
            "pause_schedule",
            pb.PauseScheduleRequest(schedule_id=schedule_id),
            pb.PauseScheduleResponse,
        )
        return from_pb(response.schedule)

    def resume_schedule(self, schedule_id: int) -> Schedule:
        response = self._call(
            "resume_schedule",
            pb.ResumeScheduleRequest(schedule_id=schedule_id),
            pb.ResumeScheduleResponse,
        )
        return from_pb(response.schedule)

    def delete_schedule(self, schedule_id: int) -> None:
        self._call(
            "delete_schedule",
            pb.DeleteScheduleRequest(schedule_id=schedule_id),
            pb.DeleteScheduleResponse,
        )

    def run_schedule(self, schedule_id: int) -> Schedule:
        response = self._call(
            "run_schedule",
            pb.RunScheduleRequest(schedule_id=schedule_id),
            pb.RunScheduleResponse,
        )
        return from_pb(response.schedule)

    def hand_over_schedule(self, schedule_id: int, owner_id: str) -> Schedule:
        response = self._call(
            "hand_over_schedule",
            pb.HandOverScheduleRequest(schedule_id=schedule_id, owner_id=owner_id),
            pb.HandOverScheduleResponse,
        )
        return from_pb(response.schedule)

    def add_schedule_file(
        self, schedule_id: int, name: str, content_type: str, data: bytes
    ) -> ScheduleFile:
        _check_size(name, content_type, data)
        metadata = pb.AddScheduleFile(
            schedule_id=schedule_id,
            name=name,
            content_type=content_type,
            size=len(data),
        )
        return self._upload(ADD_SCHEDULE_FILE, metadata, data, _schedule_file)

    def check_add_schedule_file(self, schedule_id: int) -> None:
        """Refuses as ``add_schedule_file`` does, before any byte is read: no such schedule (or one the caller may not
        see), or no ``UpdateSchedule`` on it. An upload's open, closed at once: nothing is added."""
        metadata = pb.AddScheduleFile(schedule_id=schedule_id)
        self._again(lambda: self._rpc.check_open(ADD_SCHEDULE_FILE, metadata))

    def remove_schedule_file(self, schedule_id: int, file_id: int) -> ScheduleFile:
        response = self._call(
            "remove_schedule_file",
            pb.RemoveScheduleFileRequest(schedule_id=schedule_id, file_id=file_id),
            pb.RemoveScheduleFileResponse,
        )
        return from_pb(response.file)

    def read_schedule_file(self, schedule_id: int, file_id: int) -> ScheduleFileContent:
        metadata = pb.ReadScheduleFile(schedule_id=schedule_id, file_id=file_id)
        found, data = self._download(
            READ_SCHEDULE_FILE, metadata, file_id, _schedule_file
        )
        return ScheduleFileContent(found, data)

    def preview_schedule(
        self,
        workspace_id: str,
        cron: str,
        timezone: str,
        count: int = 3,
        project_id: int | None = None,
    ) -> builtins.list[datetime]:
        request = pb.PreviewScheduleRequest(
            workspace_id=workspace_id,
            cron=cron,
            timezone=timezone,
            count=count,
            project_id=project_id,
        )
        response = self._call("preview_schedule", request, pb.PreviewScheduleResponse)
        return [timestamp(due) for due in response.due]

    # -- coordinators and Masters (each the caller's own) --------------------------------

    def list_coordinators(self, workspace_id: str) -> builtins.list[Coordinator]:
        response = self._call(
            "list_coordinators",
            pb.ListCoordinatorsRequest(workspace_id=workspace_id),
            pb.ListCoordinatorsResponse,
        )
        return [from_pb(c) for c in response.coordinators]

    def get_coordinator(self, coordinator: str) -> Coordinator:
        response = self._call(
            "get_coordinator",
            pb.GetCoordinatorRequest(coordinator=coordinator),
            pb.GetCoordinatorResponse,
        )
        return from_pb(response.coordinator)

    def configure_coordinator(
        self,
        coordinator: str,
        enabled: bool,
        recipe: CoordinatorRecipe | None = None,
    ) -> Coordinator:
        request = pb.ConfigureCoordinatorRequest(
            coordinator=coordinator,
            enabled=enabled,
            recipe=to_pb(recipe, pb.CoordinatorRecipe) if recipe is not None else None,
        )
        response = self._call(
            "configure_coordinator", request, pb.ConfigureCoordinatorResponse
        )
        return from_pb(response.coordinator)

    def read_coordinator_log(
        self,
        coordinator: str,
        thread_id: int | None = None,
        before: int | None = None,
        limit: int = LOG_PAGE,
    ) -> CoordinatorLog:
        request = pb.ReadCoordinatorLogRequest(
            coordinator=coordinator, thread_id=thread_id, before=before, limit=limit
        )
        response = self._call(
            "read_coordinator_log", request, pb.ReadCoordinatorLogResponse
        )
        return from_pb(response.log)

    def mark_coordinator_read(
        self, coordinator: str, up_to: int, thread_id: int | None = None
    ) -> CoordinatorLog:
        request = pb.MarkCoordinatorReadRequest(
            coordinator=coordinator, up_to=up_to, thread_id=thread_id
        )
        response = self._call(
            "mark_coordinator_read", request, pb.MarkCoordinatorReadResponse
        )
        return from_pb(response.log)

    def talk_to_coordinator(
        self, coordinator: str, text: str, thread_id: int | None = None
    ) -> CoordinatorLogEntry:
        request = pb.TalkToCoordinatorRequest(
            coordinator=coordinator, text=text, thread_id=thread_id
        )
        response = self._call(
            "talk_to_coordinator", request, pb.TalkToCoordinatorResponse
        )
        return from_pb(response.entry)

    def wake_coordinator(self, coordinator: str) -> Coordinator:
        response = self._call(
            "wake_coordinator",
            pb.WakeCoordinatorRequest(coordinator=coordinator),
            pb.WakeCoordinatorResponse,
        )
        return from_pb(response.coordinator)

    def list_coordinator_threads(
        self, coordinator: str
    ) -> builtins.list[CoordinatorThread]:
        response = self._call(
            "list_coordinator_threads",
            pb.ListCoordinatorThreadsRequest(coordinator=coordinator),
            pb.ListCoordinatorThreadsResponse,
        )
        return [from_pb(t) for t in response.threads]

    def open_coordinator_thread(
        self,
        coordinator: str,
        title: str,
        text: str,
        project_ids: Sequence[int] = (),
        task_ids: Sequence[int] = (),
    ) -> CoordinatorThread:
        request = pb.OpenCoordinatorThreadRequest(
            coordinator=coordinator,
            title=title,
            text=text,
            project_ids=list(project_ids),
            task_ids=list(task_ids),
        )
        response = self._call(
            "open_coordinator_thread", request, pb.OpenCoordinatorThreadResponse
        )
        return from_pb(response.thread)

    def close_coordinator_thread(
        self, coordinator: str, thread_id: int
    ) -> CoordinatorThread:
        request = pb.CloseCoordinatorThreadRequest(
            coordinator=coordinator, thread_id=thread_id
        )
        response = self._call(
            "close_coordinator_thread", request, pb.CloseCoordinatorThreadResponse
        )
        return from_pb(response.thread)

    def list_coordinator_proposals(
        self, coordinator: str
    ) -> builtins.list[CoordinatorProposal]:
        response = self._call(
            "list_coordinator_proposals",
            pb.ListCoordinatorProposalsRequest(coordinator=coordinator),
            pb.ListCoordinatorProposalsResponse,
        )
        return [from_pb(p) for p in response.proposals]

    def list_coordinator_requests(
        self, workspace_id: str, answered: int = 0
    ) -> builtins.list[CoordinatorRequest]:
        response = self._call(
            "list_coordinator_requests",
            pb.ListCoordinatorRequestsRequest(
                workspace_id=workspace_id, answered=answered
            ),
            pb.ListCoordinatorRequestsResponse,
        )
        return [from_pb(r) for r in response.requests]

    def approve_coordinator_request(
        self, workspace_id: str, request_id: int
    ) -> CoordinatorRequest:
        request = pb.ApproveCoordinatorRequestRequest(
            workspace_id=workspace_id, request_id=request_id
        )
        response = self._call(
            "approve_coordinator_request",
            request,
            pb.ApproveCoordinatorRequestResponse,
        )
        return from_pb(response.request)

    def decline_coordinator_request(
        self, workspace_id: str, request_id: int, reason: str | None = None
    ) -> CoordinatorRequest:
        request = pb.DeclineCoordinatorRequestRequest(
            workspace_id=workspace_id, request_id=request_id, reason=reason
        )
        response = self._call(
            "decline_coordinator_request",
            request,
            pb.DeclineCoordinatorRequestResponse,
        )
        return from_pb(response.request)

    def get_master(self, workspace_id: str) -> MasterState:
        response = self._call(
            "get_master",
            pb.GetMasterRequest(workspace_id=workspace_id),
            pb.GetMasterResponse,
        )
        return from_pb(response.master)

    def start_master(self, workspace_id: str) -> MasterState:
        response = self._call(
            "start_master",
            pb.StartMasterRequest(workspace_id=workspace_id),
            pb.StartMasterResponse,
        )
        return from_pb(response.master)

    def new_master(self, workspace_id: str) -> MasterState:
        response = self._call(
            "new_master",
            pb.NewMasterRequest(workspace_id=workspace_id),
            pb.NewMasterResponse,
        )
        return from_pb(response.master)

    def stop_master(self, workspace_id: str) -> MasterState:
        response = self._call(
            "stop_master",
            pb.StopMasterRequest(workspace_id=workspace_id),
            pb.StopMasterResponse,
        )
        return from_pb(response.master)

    def list_master_requests(self, workspace_id: str) -> builtins.list[MasterRequest]:
        response = self._call(
            "list_master_requests",
            pb.ListMasterRequestsRequest(workspace_id=workspace_id),
            pb.ListMasterRequestsResponse,
        )
        return [from_pb(r) for r in response.requests]

    def approve_master_request(
        self, workspace_id: str, request_id: int, comment: str | None = None
    ) -> MasterRequest:
        request = pb.ApproveMasterRequestRequest(
            workspace_id=workspace_id, request_id=request_id, comment=comment
        )
        response = self._call(
            "approve_master_request", request, pb.ApproveMasterRequestResponse
        )
        return from_pb(response.request)

    def deny_master_request(
        self, workspace_id: str, request_id: int, comment: str | None = None
    ) -> MasterRequest:
        request = pb.DenyMasterRequestRequest(
            workspace_id=workspace_id, request_id=request_id, comment=comment
        )
        response = self._call(
            "deny_master_request", request, pb.DenyMasterRequestResponse
        )
        return from_pb(response.request)

    def read_master_output(self, workspace_id: str, request_id: int) -> str:
        request = pb.ReadMasterOutputRequest(
            workspace_id=workspace_id, request_id=request_id
        )
        response = self._call(
            "read_master_output", request, pb.ReadMasterOutputResponse
        )
        return response.output

    def get_coordinator_settings(self, workspace_id: str) -> CoordinatorSettings:
        response = self._call(
            "get_coordinator_settings",
            pb.GetCoordinatorSettingsRequest(workspace_id=workspace_id),
            pb.GetCoordinatorSettingsResponse,
        )
        return from_pb(response.settings)

    def update_coordinator_settings(
        self, workspace_id: str, settings: CoordinatorSettings
    ) -> CoordinatorSettings:
        request = pb.UpdateCoordinatorSettingsRequest(
            workspace_id=workspace_id,
            settings=to_pb(settings, pb.CoordinatorSettings),
        )
        response = self._call(
            "update_coordinator_settings",
            request,
            pb.UpdateCoordinatorSettingsResponse,
        )
        return from_pb(response.settings)


def _check_size(name: str, content_type: str, data: bytes) -> None:
    """A file over 25 MB, refused before a byte is sent (``WorkInvalid``), as the board refuses it."""
    try:
        check_room(None, (), [board_models.FileUpload(name, content_type, data)])
    except board_models.TaskError as refused:
        raise WorkInvalid(str(refused)) from refused


def _schedule_file(frame: bytes) -> ScheduleFile:
    try:
        return schedule_file_from_pb(pb.ScheduleFile.FromString(frame))
    except DecodeError:
        raise WorkUnknown(
            "The work service gave a file this client cannot read."
        ) from None


def _file(frame: bytes) -> File:
    try:
        return file_from_pb(pb.TaskFile.FromString(frame))
    except DecodeError:
        raise WorkUnknown(
            "The work service gave a file this client cannot read."
        ) from None
