"""NATS primary adapter of ``work``: the serving engine's work service (``Work``, ``WorkSchedules`` and
``WorkCoordinators``), over request and reply, and its file bytes over a ``transfer/v1`` stream.

Each call is authenticated (``nats_rpc.authenticate_request``) and runs as the verified caller, on the domain's
worker pool. The caller is never read from a request field. The service checks IAM itself, on the stored resource,
as for an in-process caller: a request names a resource by its id only.

Refusals go on the wire by code (``work_nats_contract``): ``NOT_FOUND``, ``PERMISSION_DENIED``,
``INVALID_ARGUMENT``, ``VERSION_CONFLICT`` (with ``conflict_detail.stored_version`` when the service knows it),
``UNAVAILABLE`` (retryable: this engine does not hold the work lease, and did nothing), ``RESULT_UNKNOWN`` and
``BUSY`` (a schedule's run now while its last task is open: ``busy_detail.task_id``). A fault of the service is
``INTERNAL``, logged here.

**Files.** A file's bytes (25 MB at most) never travel in one message. ``add_file`` is an upload on the transfer
stream: its ``open`` checks ``AddFile`` on the task (``check_add_file``) before a byte is spooled; its ``start``
adds the file, and its one frame is the ``File``. ``read_file`` gives the ``File``, then the bytes in frames of
``FILE_FRAME_BYTES``. A schedule's files go the same way: ``add_schedule_file`` (its ``open`` checks
``UpdateSchedule`` on the schedule, ``check_add_schedule_file``) and ``read_schedule_file``. The transfers belong to
this engine (``nats_sessions.owned_by``): at a handover ``open`` goes
to the next engine and the open transfers finish here.

**A run's events.** ``run_events`` is a transfer on a stream of its own (``EVENTS_PREFIX``), with the limits of
``agent_session``'s follows (they are long reads): ``RUN_EVENTS_MAX_SESSIONS`` on this engine, and
``RUN_EVENTS_MAX_CALLER_SESSIONS`` for one caller. Its ``open`` checks ``GetTask`` as the caller, and that the run has a
session. Its producer (``follow_frames``) reads ``Work.run_events`` as the opener: the events of the run's current
stay only, the session read as the work service's account, on a thread of its own. Its frames are ``agent_session``'s
``FollowFrame``; the last one has ``end`` once the stay's last event is sent, or once the caller may no longer read
the task. When the engine drains (``stop_accepting``), each stream ends without ``end``: the client opens it again,
after the last ``seq`` it got, on the next serving engine.
"""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import AsyncIterator, Callable
from functools import partial
from typing import Any, Protocol, cast

import nats
from google.protobuf.message import DecodeError, Message
from naas_abi_proto.work.v1 import work_pb2 as pb
from nats.micro.request import Request

from naas_abi_core import logger
from naas_abi_core.engine.nats_auth import TokenVerifier
from naas_abi_core.engine.nats_dispatch import DomainRPCDispatcher
from naas_abi_core.engine.nats_rpc import (
    RequestPayloadError,
    authenticate_request,
    request_payload,
    respond_protobuf,
)
from naas_abi_core.engine.nats_tracing import TracedService, add_traced_service
from naas_abi_core.engine.nats_transfer import ServiceWithTransfers, TransferHost
from naas_abi_core.proto.common.v1 import common_pb2
from naas_abi_core.services.agent_session.adapters.primary.agent_session__primary_adapter__NATS import (
    follow_frames,
)
from naas_abi_core.services.work.adapters.work_codec import (
    from_pb,
    to_pb,
    workflow_definition,
)
from naas_abi_core.services.work.adapters.work_nats_contract import (
    ADD_FILE,
    ADD_SCHEDULE_FILE,
    ELEMENT,
    EVENTS_PREFIX,
    INTERNAL,
    OPERATIONS,
    READ_FILE,
    READ_SCHEDULE_FILE,
    RUN_EVENTS,
    SERVICE_NAME,
    SERVICE_VERSION,
    SUBJECT_PREFIX,
    TRANSFER_PREFIX,
    UPLOADS,
    Refusal,
    element_of,
    error_of,
)
from naas_abi_core.services.work.board.domain.files import MAX_FILE_SIZE
from naas_abi_core.services.work.coordinators.domain.models import LOG_PAGE
from naas_abi_core.services.work.WorkPorts import (
    Work,
    WorkCoordinators,
    WorkInvalid,
    WorkNotFound,
    WorkSchedules,
)

__all__ = ["WorkPrimaryAdapterNATS"]

# The frames of a file's bytes, read in this size.
FILE_FRAME_BYTES = 1024 * 1024
# Transfers at once: on the host, and for one caller (an actor acting for one user).
FILE_MAX_SESSIONS = 32
FILE_MAX_CALLER_SESSIONS = 8
# The streams of runs' events at once (long reads, as agent_session's follows): on the host, and for one caller.
RUN_EVENTS_MAX_SESSIONS = 256
RUN_EVENTS_MAX_CALLER_SESSIONS = 32


def _transfer_error(exc: Exception) -> tuple[str, str] | None:
    refused = error_of(exc)
    return (refused.code, refused.message) if refused is not None else None


class _WorkAndSchedules(Work, WorkSchedules, WorkCoordinators, Protocol):
    """What the primary serves: the work service's operations, its schedules' and its coordinators'."""


class WorkPrimaryAdapterNATS(ServiceWithTransfers):
    """Serves ``Work``, ``WorkSchedules`` and ``WorkCoordinators`` (the serving engine's ``WorkService``)."""

    def __init__(self, work: Work, verifier: TokenVerifier) -> None:
        # The serving engine's WorkService has both; a stub without the schedules' operations refuses them as a
        # fault of the service (INTERNAL).
        self._work = cast(_WorkAndSchedules, work)
        self._verifier = verifier
        self._dispatch = DomainRPCDispatcher(SERVICE_NAME)
        self._service: TracedService | None = None
        self._transfer = TransferHost(
            TRANSFER_PREFIX,
            verifier,
            self._transfer_frames,
            operations=(ADD_FILE, READ_FILE, ADD_SCHEDULE_FILE, READ_SCHEDULE_FILE),
            uploads=UPLOADS,
            authorize=self._authorize_transfer,
            chunk_bytes=1024 * 1024,
            max_sessions=FILE_MAX_SESSIONS,
            max_caller_sessions=FILE_MAX_CALLER_SESSIONS,
            max_upload_bytes=MAX_FILE_SIZE,
            error_mapper=_transfer_error,
        )
        # Set when the engine drains or stops: every stream of a run's events ends.
        self._draining = threading.Event()
        self._events = TransferHost(
            EVENTS_PREFIX,
            verifier,
            self._event_frames,
            operations=(RUN_EVENTS,),
            checked=(RUN_EVENTS,),
            authorize=self._authorize_run_events,
            chunk_bytes=1024 * 1024,
            max_sessions=RUN_EVENTS_MAX_SESSIONS,
            max_caller_sessions=RUN_EVENTS_MAX_CALLER_SESSIONS,
            error_mapper=_transfer_error,
        )
        self._calls: dict[str, tuple[Any, Any, Callable[[Any], Any]]] = {
            "list_projects": (
                pb.ListProjectsRequest,
                pb.ListProjectsResponse,
                self._list_projects,
            ),
            "get_project": (
                pb.GetProjectRequest,
                pb.GetProjectResponse,
                self._get_project,
            ),
            "create_project": (
                pb.CreateProjectRequest,
                pb.CreateProjectResponse,
                self._create_project,
            ),
            "update_project": (
                pb.UpdateProjectRequest,
                pb.UpdateProjectResponse,
                self._update_project,
            ),
            "delete_project": (
                pb.DeleteProjectRequest,
                pb.DeleteProjectResponse,
                self._delete_project,
            ),
            "board": (pb.BoardRequest, pb.BoardResponse, self._board),
            "get_task": (pb.GetTaskRequest, pb.GetTaskResponse, self._get_task),
            "create_task": (
                pb.CreateTaskRequest,
                pb.CreateTaskResponse,
                self._create_task,
            ),
            "update_task": (
                pb.UpdateTaskRequest,
                pb.UpdateTaskResponse,
                self._update_task,
            ),
            "move_task": (pb.MoveTaskRequest, pb.MoveTaskResponse, self._move_task),
            "archive_task": (
                pb.ArchiveTaskRequest,
                pb.ArchiveTaskResponse,
                self._archive_task,
            ),
            "unarchive_task": (
                pb.UnarchiveTaskRequest,
                pb.UnarchiveTaskResponse,
                self._unarchive_task,
            ),
            "delete_task": (
                pb.DeleteTaskRequest,
                pb.DeleteTaskResponse,
                self._delete_task,
            ),
            "add_note": (pb.AddNoteRequest, pb.AddNoteResponse, self._add_note),
            "get_changes": (
                pb.GetChangesRequest,
                pb.GetChangesResponse,
                self._get_changes,
            ),
            "list_rounds": (
                pb.ListRoundsRequest,
                pb.ListRoundsResponse,
                self._list_rounds,
            ),
            "send_back": (pb.SendBackRequest, pb.SendBackResponse, self._send_back),
            "link_tasks": (
                pb.LinkTasksRequest,
                pb.LinkTasksResponse,
                self._link_tasks,
            ),
            "unlink_tasks": (
                pb.UnlinkTasksRequest,
                pb.UnlinkTasksResponse,
                self._unlink_tasks,
            ),
            "remove_file": (
                pb.RemoveFileRequest,
                pb.RemoveFileResponse,
                self._remove_file,
            ),
            "approve_stage": (
                pb.ApproveStageRequest,
                pb.ApproveStageResponse,
                self._approve_stage,
            ),
            "start_run": (pb.StartRunRequest, pb.StartRunResponse, self._start_run),
            "stop_run": (pb.StopRunRequest, pb.StopRunResponse, self._stop_run),
            "get_landing": (
                pb.GetLandingRequest,
                pb.GetLandingResponse,
                self._get_landing,
            ),
            "land_task": (pb.LandTaskRequest, pb.LandTaskResponse, self._land_task),
            "discard_landing": (
                pb.DiscardLandingRequest,
                pb.DiscardLandingResponse,
                self._discard_landing,
            ),
            "open_pull_request": (
                pb.OpenPullRequestRequest,
                pb.OpenPullRequestResponse,
                self._open_pull_request,
            ),
            "check_sandboxes": (
                pb.CheckSandboxesRequest,
                pb.CheckSandboxesResponse,
                self._check_sandboxes,
            ),
            "take_over_work": (
                pb.TakeOverWorkRequest,
                pb.TakeOverWorkResponse,
                self._take_over_work,
            ),
            "list_workflows": (
                pb.ListWorkflowsRequest,
                pb.ListWorkflowsResponse,
                self._list_workflows,
            ),
            "get_workflow": (
                pb.GetWorkflowRequest,
                pb.GetWorkflowResponse,
                self._get_workflow,
            ),
            "create_workflow": (
                pb.CreateWorkflowRequest,
                pb.CreateWorkflowResponse,
                self._create_workflow,
            ),
            "update_workflow": (
                pb.UpdateWorkflowRequest,
                pb.UpdateWorkflowResponse,
                self._update_workflow,
            ),
            "delete_workflow": (
                pb.DeleteWorkflowRequest,
                pb.DeleteWorkflowResponse,
                self._delete_workflow,
            ),
            "set_default_workflow": (
                pb.SetDefaultWorkflowRequest,
                pb.SetDefaultWorkflowResponse,
                self._set_default_workflow,
            ),
            "agent_tools": (
                pb.AgentToolsRequest,
                pb.AgentToolsResponse,
                self._agent_tools,
            ),
            "agent_operation": (
                pb.AgentOperationRequest,
                pb.AgentOperationResponse,
                self._agent_operation,
            ),
            "list_schedules": (
                pb.ListSchedulesRequest,
                pb.ListSchedulesResponse,
                self._list_schedules,
            ),
            "get_schedule": (
                pb.GetScheduleRequest,
                pb.GetScheduleResponse,
                self._get_schedule,
            ),
            "create_schedule": (
                pb.CreateScheduleRequest,
                pb.CreateScheduleResponse,
                self._create_schedule,
            ),
            "update_schedule": (
                pb.UpdateScheduleRequest,
                pb.UpdateScheduleResponse,
                self._update_schedule,
            ),
            "pause_schedule": (
                pb.PauseScheduleRequest,
                pb.PauseScheduleResponse,
                self._pause_schedule,
            ),
            "resume_schedule": (
                pb.ResumeScheduleRequest,
                pb.ResumeScheduleResponse,
                self._resume_schedule,
            ),
            "delete_schedule": (
                pb.DeleteScheduleRequest,
                pb.DeleteScheduleResponse,
                self._delete_schedule,
            ),
            "run_schedule": (
                pb.RunScheduleRequest,
                pb.RunScheduleResponse,
                self._run_schedule,
            ),
            "hand_over_schedule": (
                pb.HandOverScheduleRequest,
                pb.HandOverScheduleResponse,
                self._hand_over_schedule,
            ),
            "remove_schedule_file": (
                pb.RemoveScheduleFileRequest,
                pb.RemoveScheduleFileResponse,
                self._remove_schedule_file,
            ),
            "preview_schedule": (
                pb.PreviewScheduleRequest,
                pb.PreviewScheduleResponse,
                self._preview_schedule,
            ),
            "list_coordinators": (
                pb.ListCoordinatorsRequest,
                pb.ListCoordinatorsResponse,
                self._list_coordinators,
            ),
            "get_coordinator": (
                pb.GetCoordinatorRequest,
                pb.GetCoordinatorResponse,
                self._get_coordinator,
            ),
            "configure_coordinator": (
                pb.ConfigureCoordinatorRequest,
                pb.ConfigureCoordinatorResponse,
                self._configure_coordinator,
            ),
            "read_coordinator_log": (
                pb.ReadCoordinatorLogRequest,
                pb.ReadCoordinatorLogResponse,
                self._read_coordinator_log,
            ),
            "mark_coordinator_read": (
                pb.MarkCoordinatorReadRequest,
                pb.MarkCoordinatorReadResponse,
                self._mark_coordinator_read,
            ),
            "talk_to_coordinator": (
                pb.TalkToCoordinatorRequest,
                pb.TalkToCoordinatorResponse,
                self._talk_to_coordinator,
            ),
            "wake_coordinator": (
                pb.WakeCoordinatorRequest,
                pb.WakeCoordinatorResponse,
                self._wake_coordinator,
            ),
            "list_coordinator_threads": (
                pb.ListCoordinatorThreadsRequest,
                pb.ListCoordinatorThreadsResponse,
                self._list_coordinator_threads,
            ),
            "open_coordinator_thread": (
                pb.OpenCoordinatorThreadRequest,
                pb.OpenCoordinatorThreadResponse,
                self._open_coordinator_thread,
            ),
            "close_coordinator_thread": (
                pb.CloseCoordinatorThreadRequest,
                pb.CloseCoordinatorThreadResponse,
                self._close_coordinator_thread,
            ),
            "list_coordinator_proposals": (
                pb.ListCoordinatorProposalsRequest,
                pb.ListCoordinatorProposalsResponse,
                self._list_coordinator_proposals,
            ),
            "list_coordinator_requests": (
                pb.ListCoordinatorRequestsRequest,
                pb.ListCoordinatorRequestsResponse,
                self._list_coordinator_requests,
            ),
            "approve_coordinator_request": (
                pb.ApproveCoordinatorRequestRequest,
                pb.ApproveCoordinatorRequestResponse,
                self._approve_coordinator_request,
            ),
            "decline_coordinator_request": (
                pb.DeclineCoordinatorRequestRequest,
                pb.DeclineCoordinatorRequestResponse,
                self._decline_coordinator_request,
            ),
            "get_master": (
                pb.GetMasterRequest,
                pb.GetMasterResponse,
                self._get_master,
            ),
            "start_master": (
                pb.StartMasterRequest,
                pb.StartMasterResponse,
                self._start_master,
            ),
            "new_master": (
                pb.NewMasterRequest,
                pb.NewMasterResponse,
                self._new_master,
            ),
            "stop_master": (
                pb.StopMasterRequest,
                pb.StopMasterResponse,
                self._stop_master,
            ),
            "list_master_requests": (
                pb.ListMasterRequestsRequest,
                pb.ListMasterRequestsResponse,
                self._list_master_requests,
            ),
            "approve_master_request": (
                pb.ApproveMasterRequestRequest,
                pb.ApproveMasterRequestResponse,
                self._approve_master_request,
            ),
            "deny_master_request": (
                pb.DenyMasterRequestRequest,
                pb.DenyMasterRequestResponse,
                self._deny_master_request,
            ),
            "read_master_output": (
                pb.ReadMasterOutputRequest,
                pb.ReadMasterOutputResponse,
                self._read_master_output,
            ),
            "get_coordinator_settings": (
                pb.GetCoordinatorSettingsRequest,
                pb.GetCoordinatorSettingsResponse,
                self._get_coordinator_settings,
            ),
            "update_coordinator_settings": (
                pb.UpdateCoordinatorSettingsRequest,
                pb.UpdateCoordinatorSettingsResponse,
                self._update_coordinator_settings,
            ),
        }
        assert set(self._calls) == set(OPERATIONS)

    async def start(self, nc: nats.NATS) -> None:
        """Register the service on ``nc`` (connected). Again: nothing."""
        if self._service is not None:
            return
        service = await add_traced_service(
            nc,
            name=SERVICE_NAME,
            version=SERVICE_VERSION,
            description="ABI kernel work service, exposed over NATS RPC (v1).",
        )
        for operation in OPERATIONS:
            await service.add_endpoint(
                name=operation,
                subject=f"{SUBJECT_PREFIX}.{operation}",
                handler=partial(self._handle, operation),
            )
        self._service = service
        await self._transfer.start(nc)
        await self._events.start(nc)

    async def stop_accepting(self) -> None:
        """New calls and streams go to the next engine; the streams of runs' events end (their clients open them
        again there), the calls received and the file transfers finish here."""
        await self._events.stop_accepting()
        await super().stop_accepting()
        self._draining.set()

    async def sessions_finished(self) -> None:
        await super().sessions_finished()
        await self._events.sessions_finished()

    async def stop(self) -> None:
        self._draining.set()
        await self._events.stop()
        await super().stop()

    # -- request and reply -------------------------------------------------------------

    async def _handle(self, operation: str, request: Request) -> None:
        request_cls, response_cls, call = self._calls[operation]
        caller = await authenticate_request(request, self._verifier, response_cls)
        if caller is None:
            return
        parsed = request_cls()
        try:
            parsed.ParseFromString(await request_payload(request))
        except RequestPayloadError as exc:
            await self._refuse(request, response_cls, Refusal(exc.code, exc.message))
            return
        except DecodeError:
            await self._refuse(
                request,
                response_cls,
                Refusal("INVALID_ARGUMENT", "invalid protobuf request"),
            )
            return
        try:
            # Sync service calls on the domain's workers, as the verified caller.
            response = await self._dispatch.call(call, parsed, caller)
        except Exception as exc:  # noqa: BLE001 - a handler never crashes the service
            refused = error_of(exc)
            if refused is None:
                logger.opt(exception=True).error(
                    f"WorkPrimaryAdapterNATS: unexpected error on {request.subject!r}"
                )
                refused = Refusal(INTERNAL, "internal error")
            await self._refuse(request, response_cls, refused, element=element_of(exc))
            return
        await respond_protobuf(request, response, response_cls)

    @staticmethod
    async def _refuse(
        request: Request,
        response_cls: Callable[..., Message],
        refused: Refusal,
        *,
        element: str | None = None,
    ) -> None:
        response: Any = response_cls(
            error=common_pb2.CallError(
                code=refused.code,
                message=refused.message,
                retryable=refused.retryable,
            )
        )
        if refused.stored_version is not None:
            response.conflict_detail.stored_version = refused.stored_version
        if refused.task_id is not None and "busy_detail" in (
            response.DESCRIPTOR.fields_by_name
        ):
            response.busy_detail.task_id = refused.task_id
        if element is not None and ELEMENT in response.DESCRIPTOR.fields_by_name:
            setattr(response, ELEMENT, element)
        await respond_protobuf(request, response, response_cls)

    # -- projects (worker threads, the caller's CallContext) ---------------------------

    def _list_projects(self, req: pb.ListProjectsRequest) -> pb.ListProjectsResponse:
        projects = self._work.list_projects(req.workspace_id)
        return pb.ListProjectsResponse(
            projects=[to_pb(p, pb.Project) for p in projects]
        )

    def _get_project(self, req: pb.GetProjectRequest) -> pb.GetProjectResponse:
        project = self._work.get_project(req.project_id)
        return pb.GetProjectResponse(project=to_pb(project, pb.Project))

    def _create_project(self, req: pb.CreateProjectRequest) -> pb.CreateProjectResponse:
        project = self._work.create_project(req.workspace_id, from_pb(req.project))
        return pb.CreateProjectResponse(project=to_pb(project, pb.Project))

    def _update_project(self, req: pb.UpdateProjectRequest) -> pb.UpdateProjectResponse:
        project = self._work.update_project(req.project_id, from_pb(req.changes))
        return pb.UpdateProjectResponse(project=to_pb(project, pb.Project))

    def _delete_project(self, req: pb.DeleteProjectRequest) -> pb.DeleteProjectResponse:
        self._work.delete_project(req.project_id)
        return pb.DeleteProjectResponse()

    # -- tasks -------------------------------------------------------------------------

    def _board(self, req: pb.BoardRequest) -> pb.BoardResponse:
        board = self._work.board(
            req.workspace_id,
            project_id=req.project_id if req.HasField("project_id") else None,
            stage=req.stage if req.HasField("stage") else None,
            archived=req.archived,
            task_ids=tuple(req.task_ids),
        )
        return pb.BoardResponse(
            tasks=[to_pb(t, pb.Task) for t in board.tasks],
            states=[to_pb(s, pb.TaskState) for s in board.states],
        )

    def _get_task(self, req: pb.GetTaskRequest) -> pb.GetTaskResponse:
        detail = self._work.get_task(req.task_id, req.card_only)
        return pb.GetTaskResponse(detail=to_pb(detail, pb.TaskDetail))

    def _create_task(self, req: pb.CreateTaskRequest) -> pb.CreateTaskResponse:
        task = self._work.create_task(req.project_id, from_pb(req.task))
        return pb.CreateTaskResponse(task=to_pb(task, pb.Task))

    def _update_task(self, req: pb.UpdateTaskRequest) -> pb.UpdateTaskResponse:
        task = self._work.update_task(req.task_id, from_pb(req.changes))
        return pb.UpdateTaskResponse(task=to_pb(task, pb.Task))

    def _move_task(self, req: pb.MoveTaskRequest) -> pb.MoveTaskResponse:
        task = self._work.move_task(
            req.task_id, req.stage, req.before if req.HasField("before") else None
        )
        return pb.MoveTaskResponse(task=to_pb(task, pb.Task))

    def _archive_task(self, req: pb.ArchiveTaskRequest) -> pb.ArchiveTaskResponse:
        return pb.ArchiveTaskResponse(
            task=to_pb(self._work.archive_task(req.task_id), pb.Task)
        )

    def _unarchive_task(self, req: pb.UnarchiveTaskRequest) -> pb.UnarchiveTaskResponse:
        return pb.UnarchiveTaskResponse(
            task=to_pb(self._work.unarchive_task(req.task_id), pb.Task)
        )

    def _delete_task(self, req: pb.DeleteTaskRequest) -> pb.DeleteTaskResponse:
        self._work.delete_task(req.task_id)
        return pb.DeleteTaskResponse()

    def _add_note(self, req: pb.AddNoteRequest) -> pb.AddNoteResponse:
        note = self._work.add_note(req.task_id, req.body)
        return pb.AddNoteResponse(note=to_pb(note, pb.TaskNote))

    def _get_changes(self, req: pb.GetChangesRequest) -> pb.GetChangesResponse:
        changes = self._work.get_changes(
            req.task_id, req.since if req.HasField("since") else None
        )
        return pb.GetChangesResponse(changes=to_pb(changes, pb.TaskDiff))

    def _list_rounds(self, req: pb.ListRoundsRequest) -> pb.ListRoundsResponse:
        rounds = self._work.list_rounds(req.task_id)
        return pb.ListRoundsResponse(rounds=[to_pb(r, pb.ReviewRound) for r in rounds])

    def _send_back(self, req: pb.SendBackRequest) -> pb.SendBackResponse:
        sent = self._work.send_back(req.task_id, from_pb(req.review))
        return pb.SendBackResponse(
            note=to_pb(sent.note, pb.TaskNote),
            task=to_pb(sent.task, pb.Task),
            repeated=sent.repeated,
        )

    def _link_tasks(self, req: pb.LinkTasksRequest) -> pb.LinkTasksResponse:
        link = self._work.link_tasks(req.task_id, req.other_id, req.kind or "starts")
        return pb.LinkTasksResponse(link=to_pb(link, pb.TaskLink))

    def _unlink_tasks(self, req: pb.UnlinkTasksRequest) -> pb.UnlinkTasksResponse:
        self._work.unlink_tasks(req.task_id, req.other_id)
        return pb.UnlinkTasksResponse()

    def _remove_file(self, req: pb.RemoveFileRequest) -> pb.RemoveFileResponse:
        removed = self._work.remove_file(req.task_id, req.file_id)
        return pb.RemoveFileResponse(file=to_pb(removed, pb.TaskFile))

    def _approve_stage(self, req: pb.ApproveStageRequest) -> pb.ApproveStageResponse:
        task = self._work.approve_stage(
            req.task_id, req.stage if req.HasField("stage") else None
        )
        return pb.ApproveStageResponse(task=to_pb(task, pb.Task))

    # -- runs --------------------------------------------------------------------------

    def _start_run(self, req: pb.StartRunRequest) -> pb.StartRunResponse:
        run = self._work.start_run(req.task_id, req.agent)
        return pb.StartRunResponse(run=to_pb(run, pb.TaskRun))

    def _stop_run(self, req: pb.StopRunRequest) -> pb.StopRunResponse:
        run = self._work.stop_run(req.task_id, req.run_id)
        return pb.StopRunResponse(run=to_pb(run, pb.TaskRun))

    def _get_landing(self, req: pb.GetLandingRequest) -> pb.GetLandingResponse:
        landing = self._work.get_landing(req.task_id)
        return pb.GetLandingResponse(landing=to_pb(landing, pb.TaskLanding))

    def _land_task(self, req: pb.LandTaskRequest) -> pb.LandTaskResponse:
        landing = self._work.land_task(req.task_id, reopen=req.reopen)
        return pb.LandTaskResponse(landing=to_pb(landing, pb.Landing))

    def _discard_landing(
        self, req: pb.DiscardLandingRequest
    ) -> pb.DiscardLandingResponse:
        landing = self._work.discard_landing(req.task_id)
        return pb.DiscardLandingResponse(landing=to_pb(landing, pb.Landing))

    def _open_pull_request(
        self, req: pb.OpenPullRequestRequest
    ) -> pb.OpenPullRequestResponse:
        landing = self._work.open_pull_request(req.task_id)
        return pb.OpenPullRequestResponse(landing=to_pb(landing, pb.TaskLanding))

    def _check_sandboxes(
        self, req: pb.CheckSandboxesRequest
    ) -> pb.CheckSandboxesResponse:
        found = self._work.check_sandboxes(req.task_id)
        return pb.CheckSandboxesResponse(
            sandboxes=[to_pb(kept, pb.KeptSandbox) for kept in found]
        )

    def _take_over_work(self, req: pb.TakeOverWorkRequest) -> pb.TakeOverWorkResponse:
        taken = self._work.take_over_work(req.task_id)
        return pb.TakeOverWorkResponse(taken=to_pb(taken, pb.TakeOver))

    # -- workflows ---------------------------------------------------------------------

    def _list_workflows(self, req: pb.ListWorkflowsRequest) -> pb.ListWorkflowsResponse:
        workflows = self._work.list_workflows(req.workspace_id)
        return pb.ListWorkflowsResponse(
            workflows=[to_pb(w, pb.BoardWorkflow) for w in workflows]
        )

    def _get_workflow(self, req: pb.GetWorkflowRequest) -> pb.GetWorkflowResponse:
        workflow = self._work.get_workflow(req.workspace_id, req.workflow_id)
        return pb.GetWorkflowResponse(workflow=to_pb(workflow, pb.BoardWorkflow))

    def _create_workflow(
        self, req: pb.CreateWorkflowRequest
    ) -> pb.CreateWorkflowResponse:
        workflow = self._work.create_workflow(
            req.workspace_id,
            name=req.name if req.HasField("name") else None,
            copy_of=req.copy_of if req.HasField("copy_of") else None,
        )
        return pb.CreateWorkflowResponse(workflow=to_pb(workflow, pb.BoardWorkflow))

    def _update_workflow(
        self, req: pb.UpdateWorkflowRequest
    ) -> pb.UpdateWorkflowResponse:
        try:
            definition = workflow_definition(req.definition)
        except ValueError as exc:  # not one JSON object
            raise WorkInvalid(f"The workflow is not a JSON object: {exc}") from None
        workflow = self._work.update_workflow(
            req.workspace_id, req.workflow_id, definition, req.version
        )
        return pb.UpdateWorkflowResponse(workflow=to_pb(workflow, pb.BoardWorkflow))

    def _delete_workflow(
        self, req: pb.DeleteWorkflowRequest
    ) -> pb.DeleteWorkflowResponse:
        self._work.delete_workflow(req.workspace_id, req.workflow_id)
        return pb.DeleteWorkflowResponse()

    def _set_default_workflow(
        self, req: pb.SetDefaultWorkflowRequest
    ) -> pb.SetDefaultWorkflowResponse:
        workflow = self._work.set_default_workflow(req.workspace_id, req.workflow_id)
        return pb.SetDefaultWorkflowResponse(workflow=to_pb(workflow, pb.BoardWorkflow))

    # -- the work agents' tools ----------------------------------------------------------

    def _agent_tools(self, req: pb.AgentToolsRequest) -> pb.AgentToolsResponse:
        return pb.AgentToolsResponse(tools=self._work.agent_tools(req.session_id))

    def _agent_operation(
        self, req: pb.AgentOperationRequest
    ) -> pb.AgentOperationResponse:
        try:
            arguments = json.loads(req.arguments_json or "{}")
        except ValueError:
            raise WorkInvalid("A tool's arguments are a JSON object.") from None
        result = self._work.agent_operation(req.session_id, req.tool, arguments)
        return pb.AgentOperationResponse(result_json=json.dumps(result))

    # -- schedules ---------------------------------------------------------------------

    def _list_schedules(self, req: pb.ListSchedulesRequest) -> pb.ListSchedulesResponse:
        schedules = self._work.list_schedules(
            req.workspace_id,
            req.project_id if req.HasField("project_id") else None,
        )
        return pb.ListSchedulesResponse(
            schedules=[to_pb(s, pb.Schedule) for s in schedules]
        )

    def _get_schedule(self, req: pb.GetScheduleRequest) -> pb.GetScheduleResponse:
        schedule = self._work.get_schedule(req.schedule_id)
        return pb.GetScheduleResponse(schedule=to_pb(schedule, pb.Schedule))

    def _create_schedule(
        self, req: pb.CreateScheduleRequest
    ) -> pb.CreateScheduleResponse:
        schedule = self._work.create_schedule(req.project_id, from_pb(req.schedule))
        return pb.CreateScheduleResponse(schedule=to_pb(schedule, pb.Schedule))

    def _update_schedule(
        self, req: pb.UpdateScheduleRequest
    ) -> pb.UpdateScheduleResponse:
        schedule = self._work.update_schedule(
            req.schedule_id,
            from_pb(req.changes),
            req.version if req.HasField("version") else None,
        )
        return pb.UpdateScheduleResponse(schedule=to_pb(schedule, pb.Schedule))

    def _pause_schedule(self, req: pb.PauseScheduleRequest) -> pb.PauseScheduleResponse:
        schedule = self._work.pause_schedule(req.schedule_id)
        return pb.PauseScheduleResponse(schedule=to_pb(schedule, pb.Schedule))

    def _resume_schedule(
        self, req: pb.ResumeScheduleRequest
    ) -> pb.ResumeScheduleResponse:
        schedule = self._work.resume_schedule(req.schedule_id)
        return pb.ResumeScheduleResponse(schedule=to_pb(schedule, pb.Schedule))

    def _delete_schedule(
        self, req: pb.DeleteScheduleRequest
    ) -> pb.DeleteScheduleResponse:
        self._work.delete_schedule(req.schedule_id)
        return pb.DeleteScheduleResponse()

    def _run_schedule(self, req: pb.RunScheduleRequest) -> pb.RunScheduleResponse:
        schedule = self._work.run_schedule(req.schedule_id)
        return pb.RunScheduleResponse(schedule=to_pb(schedule, pb.Schedule))

    def _hand_over_schedule(
        self, req: pb.HandOverScheduleRequest
    ) -> pb.HandOverScheduleResponse:
        schedule = self._work.hand_over_schedule(req.schedule_id, req.owner_id)
        return pb.HandOverScheduleResponse(schedule=to_pb(schedule, pb.Schedule))

    def _remove_schedule_file(
        self, req: pb.RemoveScheduleFileRequest
    ) -> pb.RemoveScheduleFileResponse:
        removed = self._work.remove_schedule_file(req.schedule_id, req.file_id)
        return pb.RemoveScheduleFileResponse(file=to_pb(removed, pb.ScheduleFile))

    def _preview_schedule(
        self, req: pb.PreviewScheduleRequest
    ) -> pb.PreviewScheduleResponse:
        due = self._work.preview_schedule(
            req.workspace_id,
            req.cron,
            req.timezone,
            req.count if req.HasField("count") else 3,
            req.project_id if req.HasField("project_id") else None,
        )
        response = pb.PreviewScheduleResponse()
        for at in due:
            response.due.add().FromDatetime(at)
        return response

    # -- coordinators and Masters (each the caller's own) -----------------------------

    def _list_coordinators(
        self, req: pb.ListCoordinatorsRequest
    ) -> pb.ListCoordinatorsResponse:
        found = self._work.list_coordinators(req.workspace_id)
        return pb.ListCoordinatorsResponse(
            coordinators=[to_pb(c, pb.Coordinator) for c in found]
        )

    def _get_coordinator(
        self, req: pb.GetCoordinatorRequest
    ) -> pb.GetCoordinatorResponse:
        found = self._work.get_coordinator(req.coordinator)
        return pb.GetCoordinatorResponse(coordinator=to_pb(found, pb.Coordinator))

    def _configure_coordinator(
        self, req: pb.ConfigureCoordinatorRequest
    ) -> pb.ConfigureCoordinatorResponse:
        found = self._work.configure_coordinator(
            req.coordinator,
            req.enabled,
            from_pb(req.recipe) if req.HasField("recipe") else None,
        )
        return pb.ConfigureCoordinatorResponse(coordinator=to_pb(found, pb.Coordinator))

    def _read_coordinator_log(
        self, req: pb.ReadCoordinatorLogRequest
    ) -> pb.ReadCoordinatorLogResponse:
        log = self._work.read_coordinator_log(
            req.coordinator,
            req.thread_id if req.HasField("thread_id") else None,
            req.before if req.HasField("before") else None,
            req.limit if req.HasField("limit") else LOG_PAGE,
        )
        return pb.ReadCoordinatorLogResponse(log=to_pb(log, pb.CoordinatorLog))

    def _mark_coordinator_read(
        self, req: pb.MarkCoordinatorReadRequest
    ) -> pb.MarkCoordinatorReadResponse:
        log = self._work.mark_coordinator_read(
            req.coordinator,
            req.up_to,
            req.thread_id if req.HasField("thread_id") else None,
        )
        return pb.MarkCoordinatorReadResponse(log=to_pb(log, pb.CoordinatorLog))

    def _talk_to_coordinator(
        self, req: pb.TalkToCoordinatorRequest
    ) -> pb.TalkToCoordinatorResponse:
        entry = self._work.talk_to_coordinator(
            req.coordinator,
            req.text,
            req.thread_id if req.HasField("thread_id") else None,
        )
        return pb.TalkToCoordinatorResponse(entry=to_pb(entry, pb.CoordinatorLogEntry))

    def _wake_coordinator(
        self, req: pb.WakeCoordinatorRequest
    ) -> pb.WakeCoordinatorResponse:
        found = self._work.wake_coordinator(req.coordinator)
        return pb.WakeCoordinatorResponse(coordinator=to_pb(found, pb.Coordinator))

    def _list_coordinator_threads(
        self, req: pb.ListCoordinatorThreadsRequest
    ) -> pb.ListCoordinatorThreadsResponse:
        threads = self._work.list_coordinator_threads(req.coordinator)
        return pb.ListCoordinatorThreadsResponse(
            threads=[to_pb(t, pb.CoordinatorThread) for t in threads]
        )

    def _open_coordinator_thread(
        self, req: pb.OpenCoordinatorThreadRequest
    ) -> pb.OpenCoordinatorThreadResponse:
        thread = self._work.open_coordinator_thread(
            req.coordinator,
            req.title,
            req.text,
            tuple(req.project_ids),
            tuple(req.task_ids),
        )
        return pb.OpenCoordinatorThreadResponse(
            thread=to_pb(thread, pb.CoordinatorThread)
        )

    def _close_coordinator_thread(
        self, req: pb.CloseCoordinatorThreadRequest
    ) -> pb.CloseCoordinatorThreadResponse:
        thread = self._work.close_coordinator_thread(req.coordinator, req.thread_id)
        return pb.CloseCoordinatorThreadResponse(
            thread=to_pb(thread, pb.CoordinatorThread)
        )

    def _list_coordinator_proposals(
        self, req: pb.ListCoordinatorProposalsRequest
    ) -> pb.ListCoordinatorProposalsResponse:
        proposals = self._work.list_coordinator_proposals(req.coordinator)
        return pb.ListCoordinatorProposalsResponse(
            proposals=[to_pb(p, pb.CoordinatorProposal) for p in proposals]
        )

    def _list_coordinator_requests(
        self, req: pb.ListCoordinatorRequestsRequest
    ) -> pb.ListCoordinatorRequestsResponse:
        requests = self._work.list_coordinator_requests(req.workspace_id, req.answered)
        return pb.ListCoordinatorRequestsResponse(
            requests=[to_pb(r, pb.CoordinatorRequestEntry) for r in requests]
        )

    def _approve_coordinator_request(
        self, req: pb.ApproveCoordinatorRequestRequest
    ) -> pb.ApproveCoordinatorRequestResponse:
        settled = self._work.approve_coordinator_request(
            req.workspace_id, req.request_id
        )
        return pb.ApproveCoordinatorRequestResponse(
            request=to_pb(settled, pb.CoordinatorRequestEntry)
        )

    def _decline_coordinator_request(
        self, req: pb.DeclineCoordinatorRequestRequest
    ) -> pb.DeclineCoordinatorRequestResponse:
        settled = self._work.decline_coordinator_request(
            req.workspace_id,
            req.request_id,
            req.reason if req.HasField("reason") else None,
        )
        return pb.DeclineCoordinatorRequestResponse(
            request=to_pb(settled, pb.CoordinatorRequestEntry)
        )

    def _get_master(self, req: pb.GetMasterRequest) -> pb.GetMasterResponse:
        state = self._work.get_master(req.workspace_id)
        return pb.GetMasterResponse(master=to_pb(state, pb.MasterState))

    def _start_master(self, req: pb.StartMasterRequest) -> pb.StartMasterResponse:
        state = self._work.start_master(req.workspace_id)
        return pb.StartMasterResponse(master=to_pb(state, pb.MasterState))

    def _new_master(self, req: pb.NewMasterRequest) -> pb.NewMasterResponse:
        state = self._work.new_master(req.workspace_id)
        return pb.NewMasterResponse(master=to_pb(state, pb.MasterState))

    def _stop_master(self, req: pb.StopMasterRequest) -> pb.StopMasterResponse:
        state = self._work.stop_master(req.workspace_id)
        return pb.StopMasterResponse(master=to_pb(state, pb.MasterState))

    def _list_master_requests(
        self, req: pb.ListMasterRequestsRequest
    ) -> pb.ListMasterRequestsResponse:
        requests = self._work.list_master_requests(req.workspace_id)
        return pb.ListMasterRequestsResponse(
            requests=[to_pb(r, pb.MasterRequestEntry) for r in requests]
        )

    def _approve_master_request(
        self, req: pb.ApproveMasterRequestRequest
    ) -> pb.ApproveMasterRequestResponse:
        answered = self._work.approve_master_request(
            req.workspace_id,
            req.request_id,
            req.comment if req.HasField("comment") else None,
        )
        return pb.ApproveMasterRequestResponse(
            request=to_pb(answered, pb.MasterRequestEntry)
        )

    def _deny_master_request(
        self, req: pb.DenyMasterRequestRequest
    ) -> pb.DenyMasterRequestResponse:
        answered = self._work.deny_master_request(
            req.workspace_id,
            req.request_id,
            req.comment if req.HasField("comment") else None,
        )
        return pb.DenyMasterRequestResponse(
            request=to_pb(answered, pb.MasterRequestEntry)
        )

    def _read_master_output(
        self, req: pb.ReadMasterOutputRequest
    ) -> pb.ReadMasterOutputResponse:
        output = self._work.read_master_output(req.workspace_id, req.request_id)
        return pb.ReadMasterOutputResponse(output=output)

    def _get_coordinator_settings(
        self, req: pb.GetCoordinatorSettingsRequest
    ) -> pb.GetCoordinatorSettingsResponse:
        settings = self._work.get_coordinator_settings(req.workspace_id)
        return pb.GetCoordinatorSettingsResponse(
            settings=to_pb(settings, pb.CoordinatorSettings)
        )

    def _update_coordinator_settings(
        self, req: pb.UpdateCoordinatorSettingsRequest
    ) -> pb.UpdateCoordinatorSettingsResponse:
        if not req.HasField("settings"):
            raise WorkInvalid("Give the settings.")
        settings = self._work.update_coordinator_settings(
            req.workspace_id, from_pb(req.settings)
        )
        return pb.UpdateCoordinatorSettingsResponse(
            settings=to_pb(settings, pb.CoordinatorSettings)
        )

    # -- files (transfer/v1) -------------------------------------------------------------

    def _authorize_transfer(self, operation: str, metadata: bytes) -> None:
        """At the ``open`` of an upload, as the caller: may it add a file to that task (``AddFile``), or to that
        schedule (``UpdateSchedule``)? Before any byte is spooled."""
        if operation == ADD_SCHEDULE_FILE:
            self._work_check(
                "check_add_schedule_file",
                pb.AddScheduleFile.FromString(metadata).schedule_id,
            )
            return
        self._work_check("check_add_file", pb.AddFile.FromString(metadata).task_id)

    def _work_check(self, name: str, resource_id: int) -> None:
        check = getattr(self._work, name, None)
        if callable(check):
            check(resource_id)

    def _transfer_frames(
        self, operation: str, metadata: bytes, source: Any
    ) -> AsyncIterator[bytes]:
        if operation == ADD_FILE:
            return self._add_file(pb.AddFile.FromString(metadata), source)
        if operation == ADD_SCHEDULE_FILE:
            return self._add_schedule_file(
                pb.AddScheduleFile.FromString(metadata), source
            )
        if operation == READ_SCHEDULE_FILE:
            return self._read_schedule_file(pb.ReadScheduleFile.FromString(metadata))
        return self._read_file(pb.ReadFile.FromString(metadata))

    @staticmethod
    async def _upload(source: Any, size: int) -> bytes:
        """The bytes of an upload: exactly the ``size`` its open named."""
        data = await asyncio.to_thread(source.read) if source is not None else b""
        if len(data) != size:
            raise WorkInvalid(
                f"The upload has {len(data)} bytes, not the {size} its open named."
            )
        return data

    @staticmethod
    async def _frames(head: Message, data: bytes) -> AsyncIterator[bytes]:
        """A file's frames: its metadata, then its bytes in ``FILE_FRAME_BYTES``."""
        yield head.SerializeToString()
        for offset in range(0, len(data), FILE_FRAME_BYTES):
            yield data[offset : offset + FILE_FRAME_BYTES]

    async def _add_schedule_file(
        self, request: pb.AddScheduleFile, source: Any
    ) -> AsyncIterator[bytes]:
        data = await self._upload(source, request.size)
        # As the transfer's opener: asyncio.to_thread copies its CallContext.
        added = await asyncio.to_thread(
            self._work.add_schedule_file,
            request.schedule_id,
            request.name,
            request.content_type,
            data,
        )
        yield to_pb(added, pb.ScheduleFile).SerializeToString()

    async def _read_schedule_file(
        self, request: pb.ReadScheduleFile
    ) -> AsyncIterator[bytes]:
        content = await asyncio.to_thread(
            self._work.read_schedule_file, request.schedule_id, request.file_id
        )
        async for frame in self._frames(
            to_pb(content.file, pb.ScheduleFile), content.data
        ):
            yield frame

    async def _add_file(self, request: pb.AddFile, source: Any) -> AsyncIterator[bytes]:
        data = await self._upload(source, request.size)
        # As the transfer's opener: asyncio.to_thread copies its CallContext.
        added = await asyncio.to_thread(
            self._work.add_file,
            request.task_id,
            request.name,
            request.content_type,
            data,
        )
        yield to_pb(added, pb.TaskFile).SerializeToString()

    async def _read_file(self, request: pb.ReadFile) -> AsyncIterator[bytes]:
        content = await asyncio.to_thread(
            self._work.read_file, request.task_id, request.file_id
        )
        async for frame in self._frames(to_pb(content.file, pb.TaskFile), content.data):
            yield frame

    # -- a run's events (transfer/v1 on EVENTS_PREFIX) ------------------------------------

    def _authorize_run_events(self, operation: str, metadata: bytes) -> None:
        """At the ``open``, as the caller: ``GetTask``, and the run has a session."""
        request = pb.ReadRunEvents.FromString(metadata)
        detail = self._work.get_task(request.task_id)
        run = next((r for r in detail.runs if r.id == request.run_id), None)
        if run is None or run.session_id is None:
            raise WorkNotFound(
                f"No run {request.run_id} with a session on task #{request.task_id}"
            )

    def _event_frames(
        self, operation: str, metadata: bytes, source: Any
    ) -> AsyncIterator[bytes]:
        request = pb.ReadRunEvents.FromString(metadata)
        return follow_frames(
            lambda: self._work.run_events(
                request.task_id, request.run_id, max(0, request.after_seq)
            ),
            self._draining,
            "work-run-events",
        )
