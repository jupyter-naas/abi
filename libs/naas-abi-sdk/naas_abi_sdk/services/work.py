"""Work facade: the projects, tasks, workflows and schedules of a workspace's boards,
and each person's coordinators and Master.

The serving engine holds the work; every call goes to it over NATS, as the
caller (the module, or the user it acts for). The service finds the workspace
of a project or a task from what it stores, never from the call; ``workspace_id``
names one only where nothing is stored yet (a list, a new project) or for a
workflow. A schedule is named by its id only: its project and its workspace
come from what the engine stores.

Errors: ``NotFound`` (also for what the caller may not see), ``PermissionDenied``,
``WorkInvalid``, ``WorkConflict`` (with the stored ``version`` when the engine
knows it), ``WorkBusy`` (a schedule's run now while the task of its last run is
open: ``task_id``), ``WorkUnavailable`` (no engine holds the work: the call did
nothing, it is sent again for up to ``unavailable_seconds`` first) and
``WorkResultUnknown`` (the call may have been done: read before you send it again).

A file's bytes (at most 25 MB), a task's or a schedule's, travel on the transfer
stream ``abi.svc.work.v1.transfer``, never in one message.

A coordinator, a thread, a request and a Master are the caller's own (the user
the call acts for): a coordinator is named by its place alone
(``project:3``, ``workspace:<id>``, ``organisation:<id>``), never by its
person; another person's is ``NotFound``. An organisation's requests, Masters
and Settings › Coordinators are named by a workspace of it. A request is
settled by its person, or by a request approver it names.
"""

from __future__ import annotations

import asyncio
import builtins
import json
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any, TypeVar

from google.protobuf.message import DecodeError
from naas_abi_proto.work.v1 import work_pb2 as pb
from nats.errors import NoRespondersError

from naas_abi_sdk.services._codec import decode, message
from naas_abi_sdk.services._streams import open_stream
from naas_abi_sdk.services.errors import (
    ProviderUnavailable,
    ServiceError,
    VersionConflict,
    domain_error,
)
from naas_abi_sdk.services.models import (
    BoardWorkflow,
    Coordinator,
    CoordinatorLog,
    CoordinatorLogEntry,
    CoordinatorProposal,
    CoordinatorRecipe,
    CoordinatorRequestEntry,
    CoordinatorSettings,
    CoordinatorThread,
    KeptSandbox,
    Landing,
    LineComment,
    MasterRequestEntry,
    MasterState,
    Project,
    ReviewRound,
    Schedule,
    ScheduleChoice,
    ScheduleFile,
    ScheduleFileContent,
    TakeOver,
    Task,
    TaskDetail,
    TaskDiff,
    TaskFile,
    TaskFileContent,
    TaskLanding,
    TaskLink,
    TaskNote,
    TaskRun,
)
from naas_abi_sdk.transport import RPCError

TRANSFER_PREFIX = "abi.svc.work.v1.transfer"
SUBJECT_PREFIX = "abi.svc.work.v1"
# How long a work agent's tool call may take (``agent_operation``): a Master's
# write waits about 90 s for its person's answer, and the work host gives an
# operation 120 s. The engine's own work client waits as long.
AGENT_OPERATION_SECONDS = 125.0
# How long a call that looks into sandboxes may take (``check_sandboxes``,
# ``take_over_work``): the engine answers after 20 s at most, once it has read
# IAM, the forge and its store.
SANDBOX_SECONDS = 60.0
# How long the delete of a project may take (``delete_project``): the sandboxes of
# its deleted tasks (the work host gives an operation 120 s), then the agents of
# its coordinators (45 s).
DELETE_PROJECT_SECONDS = 170.0
ADD_FILE = "add_file"
READ_FILE = "read_file"
ADD_SCHEDULE_FILE = "add_schedule_file"
READ_SCHEDULE_FILE = "read_schedule_file"
# The largest file of a task.
MAX_FILE_SIZE = 25 * 1024 * 1024

# After a transfer's start, the engine may have done the operation. Only the
# work service's own refusals prove that it did nothing: these codes keep their
# class (UNAVAILABLE: this engine does not hold the work, and is sent again).
# Any other is "result unknown": NOT_FOUND too, which the transfer host also
# gives for a session that is gone. The engine's client has the same rule.
_NOTHING_DONE_AFTER_START = frozenset(
    {
        "PERMISSION_DENIED",
        "INVALID_ARGUMENT",
        "PAYLOAD_TOO_LARGE",
        "VERSION_CONFLICT",
        "UNAVAILABLE",
    }
)

_FIRST_DELAY = 0.05
_MAX_DELAY = 1.0

T = TypeVar("T")


class WorkInvalid(ServiceError, ValueError):
    """The request is not valid (a field, a stage, a workflow, a file too large)."""


class WorkConflict(VersionConflict):
    """The resource changed since it was read. ``version``: its stored version,
    when the engine knows it; read it again before you change it."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        response: Any = None,
        version: int | None = None,
    ) -> None:
        super().__init__(code, message, response=response)
        self.version = version


class WorkBusy(ServiceError):
    """A schedule's run now, refused: the task of its last run is still open
    (``task_id``). Run it again once that task is in its final column or
    archived."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        response: Any = None,
        task_id: int | None = None,
    ) -> None:
        super().__init__(code, message, response=response)
        self.task_id = task_id


class WorkUnavailable(ProviderUnavailable):
    """No engine holds the work now. The call did nothing: send it again."""


class WorkResultUnknown(ServiceError):
    """The call may have been done or not (a timeout, a lost engine)."""


def _error(exc: RPCError) -> ServiceError:
    """The work class of a refusal."""
    if exc.code == "VERSION_CONFLICT":
        response = exc.response
        version = None
        if response is not None and response.HasField("conflict_detail"):
            detail = response.conflict_detail
            if detail.HasField("stored_version"):
                version = detail.stored_version
        return WorkConflict(
            exc.code, exc.message, response=exc.response, version=version
        )
    if exc.code == "BUSY":
        response = exc.response
        task_id = None
        # Only the replies of operations that can be BUSY have the field: another one gives no task id.
        if (
            response is not None
            and "busy_detail" in response.DESCRIPTOR.fields_by_name
            and response.HasField("busy_detail")
        ):
            detail = response.busy_detail
            if detail.HasField("task_id"):
                task_id = detail.task_id
        return WorkBusy(exc.code, exc.message, response=exc.response, task_id=task_id)
    if exc.code in ("INVALID_ARGUMENT", "PAYLOAD_TOO_LARGE"):
        return WorkInvalid(exc.code, exc.message, response=exc.response)
    if exc.code in ("UNAVAILABLE", "RESOURCE_EXHAUSTED"):
        return WorkUnavailable(exc.code, exc.message, response=exc.response)
    if exc.code in ("RESULT_UNKNOWN", "DEADLINE_EXCEEDED", "INTERNAL", "UNKNOWN"):
        return WorkResultUnknown(exc.code, exc.message, response=exc.response)
    return domain_error(exc)


def _unavailable() -> WorkUnavailable:
    return WorkUnavailable("UNAVAILABLE", "No engine serves the work service")


def _task_changes(
    title: str | None,
    description: str | None,
    links: builtins.list[str] | None,
    summary: str | None,
    versions: dict[str, int] | None,
) -> pb.TaskChanges:
    changes = message(
        pb.TaskChanges, {"title": title, "description": description, "summary": summary}
    )
    # Set even when empty: an empty list clears the links, None keeps them.
    if links is not None:
        changes.links.SetInParent()
        changes.links.urls.extend(links)
    if versions is not None:
        changes.versions.SetInParent()
        changes.versions.fields.update(versions)
    return changes


class WorkService:
    """``client``: the engine's ``WorkClient`` (``ABIClient.work``).

    ``unavailable_seconds``: how long a call refused with "no engine holds the
    work" (or with no engine at all) is sent again before ``WorkUnavailable``."""

    def __init__(self, client: Any, *, unavailable_seconds: float = 10.0) -> None:
        self._client = client
        self._unavailable_seconds = unavailable_seconds

    async def _again(self, attempt: Callable[[], Awaitable[T]]) -> T:
        """``attempt``, sent again while no engine holds the work, which did nothing."""
        loop = asyncio.get_running_loop()
        give_up = loop.time() + self._unavailable_seconds
        delay = _FIRST_DELAY
        while True:
            try:
                return await attempt()
            except WorkUnavailable:
                remaining = give_up - loop.time()
                if remaining <= 0:
                    raise
                await asyncio.sleep(min(delay, remaining))
                delay = min(delay * 2, _MAX_DELAY)

    async def _call(
        self, operation: str, values: dict[str, Any], timeout: float | None = None
    ) -> Any:
        """``timeout``: in place of the transport's."""
        name = "".join(p.title() for p in operation.split("_"))
        request = message(getattr(pb, f"{name}Request"), values)

        async def attempt() -> Any:
            try:
                if timeout is not None:
                    return await self._client._transport.call(
                        f"{SUBJECT_PREFIX}.{operation}",
                        request,
                        getattr(pb, f"{name}Response"),
                        timeout=timeout,
                    )
                return await getattr(self._client, operation)(request)
            except NoRespondersError as exc:
                raise _unavailable() from exc
            except asyncio.TimeoutError as exc:
                raise WorkResultUnknown(
                    "RESULT_UNKNOWN", f"No answer to {operation} in time"
                ) from exc
            except RPCError as exc:
                raise _error(exc) from exc

        return await self._again(attempt)

    # Projects.

    async def list_projects(self, workspace_id: str) -> builtins.list[Project]:
        response = await self._call("list_projects", {"workspace_id": workspace_id})
        return [decode(p) for p in response.projects]

    async def get_project(self, project_id: int) -> Project:
        response = await self._call("get_project", {"project_id": project_id})
        return decode(response.project)

    async def create_project(
        self,
        workspace_id: str,
        name: str,
        *,
        instructions: str = "",
        setup: str = "",
        use_workspace: bool = True,
        use_organisation: bool = True,
        pull_requests: bool = True,
        default_branch: str | None = None,
        repository: str | None = None,
    ) -> Project:
        """``repository``: the ``source_control`` id of the repository its tasks
        land in (``acme/app``, ``github:acme/app``); you must read it there."""
        new = {
            "name": name,
            "instructions": instructions,
            "setup": setup,
            "use_workspace": use_workspace,
            "use_organisation": use_organisation,
            "pull_requests": pull_requests,
            "default_branch": default_branch,
            "repository": repository,
        }
        response = await self._call(
            "create_project", {"workspace_id": workspace_id, "project": new}
        )
        return decode(response.project)

    async def update_project(
        self,
        project_id: int,
        *,
        name: str | None = None,
        instructions: str | None = None,
        setup: str | None = None,
        use_workspace: bool | None = None,
        use_organisation: bool | None = None,
        workflow_id: int | None = None,
        pull_requests: bool | None = None,
        issues: bool | None = None,
        default_branch: str | None = None,
        repository: str | None = None,
    ) -> Project:
        """Change the fields given (None keeps a field). ``repository``: the
        ``source_control`` id of the repository its tasks land in, which you
        must read there; ``""`` clears it. ``pull_requests``: off, a task opens
        and merges its pull request at once when it lands."""
        changes = {
            "name": name,
            "instructions": instructions,
            "setup": setup,
            "use_workspace": use_workspace,
            "use_organisation": use_organisation,
            "workflow_id": workflow_id,
            "pull_requests": pull_requests,
            "issues": issues,
            "default_branch": default_branch,
            "repository": repository,
        }
        response = await self._call(
            "update_project", {"project_id": project_id, "changes": changes}
        )
        return decode(response.project)

    async def delete_project(self, project_id: int) -> None:
        """Delete a project with no task (archived ones count) and no schedule.
        The agents of its coordinators end with it."""
        await self._call(
            "delete_project",
            {"project_id": project_id},
            timeout=DELETE_PROJECT_SECONDS,
        )

    # Tasks.

    async def board(
        self,
        workspace_id: str,
        *,
        project_id: int | None = None,
        stage: str | None = None,
        archived: bool = False,
    ) -> builtins.list[Task]:
        """The tasks the caller may see, in column then in-column order
        (archived ones newest first)."""
        response = await self._call(
            "board",
            {
                "workspace_id": workspace_id,
                "project_id": project_id,
                "stage": stage,
                "archived": archived,
            },
        )
        return [decode(t) for t in response.tasks]

    async def get_task(self, task_id: int) -> TaskDetail:
        """A task with its notes, files, links, history and runs."""
        response = await self._call("get_task", {"task_id": task_id})
        return decode(response.detail)

    async def create_task(
        self,
        project_id: int,
        title: str,
        *,
        description: str = "",
        stage: str | None = None,
        links: builtins.list[str] | None = None,
        workflow_id: int | None = None,
        idempotency_key: str | None = None,
    ) -> Task:
        """``stage``: None for the workflow's first column. ``idempotency_key``:
        the same key in the same project gives the same task again."""
        new = {
            "title": title,
            "description": description,
            "stage": stage,
            "links": links or [],
            "workflow_id": workflow_id,
            "idempotency_key": idempotency_key,
        }
        response = await self._call(
            "create_task", {"project_id": project_id, "task": new}
        )
        return decode(response.task)

    async def update_task(
        self,
        task_id: int,
        *,
        title: str | None = None,
        description: str | None = None,
        links: builtins.list[str] | None = None,
        summary: str | None = None,
        versions: dict[str, int] | None = None,
    ) -> Task:
        """Change the fields given (None keeps a field; ``links=[]`` clears the
        links). ``versions``: the version of each field as it was read
        (``Task.edits``): ``WorkConflict`` when another caller changed it since."""
        changes = _task_changes(title, description, links, summary, versions)
        response = await self._call(
            "update_task", {"task_id": task_id, "changes": changes}
        )
        return decode(response.task)

    async def move_task(
        self, task_id: int, stage: str, *, before: int | None = None
    ) -> Task:
        """Move a task to ``stage``, before the task ``before`` (None: last)."""
        response = await self._call(
            "move_task", {"task_id": task_id, "stage": stage, "before": before}
        )
        return decode(response.task)

    async def archive_task(self, task_id: int) -> Task:
        return decode((await self._call("archive_task", {"task_id": task_id})).task)

    async def unarchive_task(self, task_id: int) -> Task:
        return decode((await self._call("unarchive_task", {"task_id": task_id})).task)

    async def delete_task(self, task_id: int) -> None:
        await self._call("delete_task", {"task_id": task_id})

    async def add_note(self, task_id: int, body: str) -> TaskNote:
        response = await self._call("add_note", {"task_id": task_id, "body": body})
        return decode(response.note)

    # Changes and review rounds.

    async def get_changes(self, task_id: int, *, since: int | None = None) -> TaskDiff:
        """The task's changes on the forge: its branch against the head of the
        branch it was cut from (compared from their merge base), or, with
        ``since``, from that review round's head. A file over a limit (300 files,
        256 KiB of one patch, 2 MiB of all) or a binary one has no patch;
        ``binary`` is set when the forge's patch says so (not on GitHub, which
        gives no patch for it). A round whose head the branch no longer holds (a
        rebase) is refused: read the whole diff. With nothing to show,
        ``nothing`` says why. Needs ``work:GetTask``, and
        ``source_control:GetDiff`` on the repository."""
        response = await self._call("get_changes", {"task_id": task_id, "since": since})
        return decode(response.changes)

    async def list_rounds(self, task_id: int) -> builtins.list[ReviewRound]:
        """The task's review rounds, oldest first: who sent it back to its build
        column, when, the head of its branch then, and the round's note."""
        response = await self._call("list_rounds", {"task_id": task_id})
        return [decode(r) for r in response.rounds]

    async def send_back(
        self,
        task_id: int,
        body: str = "",
        *,
        comments: builtins.list[LineComment] | None = None,
        idempotency_key: str | None = None,
    ) -> tuple[TaskNote, Task, bool]:
        """One note with ``comments`` pinned to lines of the changes, then a move
        of the task back to its build column (``work:AddNote`` and
        ``work:MoveTask``). A comment with no ``side`` is on the new side. With
        ``idempotency_key``, a repeat writes no second note and moves the task
        at most once. The note, the task, and whether the call was a repeat that
        did nothing."""
        review = {
            "body": body,
            "comments": builtins.list(comments or []),
            "idempotency_key": idempotency_key,
        }
        response = await self._call("send_back", {"task_id": task_id, "review": review})
        return decode(response.note), decode(response.task), response.repeated

    async def link_tasks(
        self, task_id: int, other_id: int, kind: str = "starts"
    ) -> TaskLink:
        """``kind``: ``starts`` (the other task starts when this one lands) or
        ``lands`` (this one lands with the other)."""
        response = await self._call(
            "link_tasks", {"task_id": task_id, "other_id": other_id, "kind": kind}
        )
        return decode(response.link)

    async def unlink_tasks(self, task_id: int, other_id: int) -> None:
        await self._call("unlink_tasks", {"task_id": task_id, "other_id": other_id})

    async def remove_file(self, task_id: int, file_id: int) -> TaskFile:
        """Remove a file of the task; returns the file removed."""
        response = await self._call(
            "remove_file", {"task_id": task_id, "file_id": file_id}
        )
        return decode(response.file)

    async def approve_stage(self, task_id: int, stage: str | None = None) -> Task:
        """Approve the task's stage (``stage``: the stage it must be in), which
        moves it on."""
        response = await self._call(
            "approve_stage", {"task_id": task_id, "stage": stage}
        )
        return decode(response.task)

    async def start_run(self, task_id: int, agent: str) -> TaskRun:
        response = await self._call("start_run", {"task_id": task_id, "agent": agent})
        return decode(response.run)

    async def stop_run(self, task_id: int, run_id: str) -> TaskRun:
        response = await self._call("stop_run", {"task_id": task_id, "run_id": run_id})
        return decode(response.run)

    # Landing.

    async def get_landing(self, task_id: int) -> TaskLanding:
        """A task's landing and its pull request, each None when it has none."""
        response = await self._call("get_landing", {"task_id": task_id})
        return decode(response.landing)

    async def land_task(self, task_id: int, *, reopen: bool = False) -> Landing:
        """Land the task now, or retry its landing (``work:LandTask``, and
        ``source_control:Merge`` on its repository). It goes on in the
        background: read ``get_landing``. ``reopen``: its pull request, closed
        on the forge, is reopened first."""
        response = await self._call("land_task", {"task_id": task_id, "reopen": reopen})
        return decode(response.landing)

    async def discard_landing(self, task_id: int) -> Landing:
        """Throw away the work of a task whose landing is off."""
        response = await self._call("discard_landing", {"task_id": task_id})
        return decode(response.landing)

    async def open_pull_request(self, task_id: int) -> TaskLanding:
        """Open, or update, the task's pull request again."""
        response = await self._call("open_pull_request", {"task_id": task_id})
        return decode(response.landing)

    # Sandboxes.

    async def check_sandboxes(self, task_id: int) -> list[KeptSandbox]:
        """Each sandbox of the task's runs, looked into now
        (``work:ArchiveTask``): what goes when the task is archived or
        deleted."""
        response = await self._call(
            "check_sandboxes", {"task_id": task_id}, timeout=SANDBOX_SECONDS
        )
        return [decode(kept) for kept in response.sandboxes]

    async def take_over_work(self, task_id: int) -> TakeOver:
        """Take over the work that a person who left the workspace has in a
        sandbox (``work:TakeOverWork``): it is saved on the task's branch, or
        in the task's files, and the task is the caller's."""
        response = await self._call(
            "take_over_work", {"task_id": task_id}, timeout=SANDBOX_SECONDS
        )
        return decode(response.taken)

    # Files.

    async def add_file(
        self, task_id: int, name: str, content_type: str, data: bytes
    ) -> TaskFile:
        """Attach ``data`` (at most 25 MB) to a task. Sent again only while no
        engine opens the upload; once it has started, a lost engine is
        ``WorkResultUnknown``: read the task before you add the file again."""
        metadata = pb.AddFile(
            task_id=task_id, name=name, content_type=content_type, size=len(data)
        )
        return await self._upload(ADD_FILE, metadata, data, pb.TaskFile)

    async def read_file(self, task_id: int, file_id: int) -> TaskFileContent:
        """A file of a task with its bytes."""
        metadata = pb.ReadFile(task_id=task_id, file_id=file_id)
        file, data = await self._download(READ_FILE, metadata, pb.TaskFile)
        return TaskFileContent(file=file, data=data)

    async def _upload(
        self, operation: str, metadata: Any, data: bytes, file_cls: Any
    ) -> Any:
        """An upload of ``data``; its one frame back, decoded as ``file_cls``."""
        if len(data) > MAX_FILE_SIZE:
            raise WorkInvalid("INVALID_ARGUMENT", "A file is at most 25 MB")
        encoded = metadata.SerializeToString()

        async def attempt() -> Any:
            frames = await self._transfer(operation, encoded, upload=[data])
            if not frames:
                raise WorkResultUnknown(
                    "RESULT_UNKNOWN", "The engine ended the upload without a file"
                )
            return self._file(frames[0], file_cls)

        return await self._again(attempt)

    async def _download(
        self, operation: str, metadata: Any, file_cls: Any
    ) -> tuple[Any, bytes]:
        """A file (its first frame, decoded as ``file_cls``) and its bytes."""
        encoded = metadata.SerializeToString()

        async def attempt() -> tuple[Any, bytes]:
            frames = await self._transfer(operation, encoded)
            if not frames:
                raise WorkResultUnknown("RESULT_UNKNOWN", "The engine sent no file")
            file = self._file(frames[0], file_cls)
            data = b"".join(frames[1:])
            if len(data) != file.size:
                raise WorkResultUnknown(
                    "RESULT_UNKNOWN",
                    f"The engine sent {len(data)} bytes of a {file.size}-byte file",
                )
            return file, data

        return await self._again(attempt)

    async def _transfer(
        self, operation: str, metadata: bytes, upload: Any = None
    ) -> builtins.list[bytes]:
        """The frames of a transfer. Before its start, nothing is done: no
        engine (``WorkUnavailable``) or a refusal. After its start, the engine
        may have done the operation: a lost engine, a timeout or a broken
        stream is ``WorkResultUnknown``, never sent again, as is a refusal of
        an upload that is not the work service's own
        (``_NOTHING_DONE_AFTER_START``). A read's refusals keep their class."""
        started = False
        try:
            async with open_stream(
                self._client, TRANSFER_PREFIX, operation, metadata, upload=upload
            ) as frames:
                if frames is None:  # no engine answered the open
                    raise _unavailable()
                started = True
                return [frame async for frame in frames]
        except RPCError as exc:  # a refusal (the SDK's errors are RPCErrors too)
            # A read changes nothing: its refusals always keep their class.
            if (
                upload is not None
                and started
                and exc.code not in _NOTHING_DONE_AFTER_START
            ):
                raise WorkResultUnknown(
                    "RESULT_UNKNOWN", exc.message, response=exc.response
                ) from exc
            raise _error(exc) from exc
        except (NoRespondersError, asyncio.TimeoutError, ValueError) as exc:
            # A lost engine, no answer in time, a broken frame sequence.
            raise WorkResultUnknown(
                "RESULT_UNKNOWN", f"The {operation} stream broke: {exc!r}"
            ) from exc

    @staticmethod
    def _file(frame: bytes, file_cls: Any) -> Any:
        try:
            return decode(file_cls.FromString(frame))
        except DecodeError as exc:
            raise WorkResultUnknown(
                "RESULT_UNKNOWN", "The engine sent a file this client cannot read"
            ) from exc

    # Workflows.

    async def list_workflows(self, workspace_id: str) -> builtins.list[BoardWorkflow]:
        response = await self._call("list_workflows", {"workspace_id": workspace_id})
        return [decode(w) for w in response.workflows]

    async def get_workflow(self, workspace_id: str, workflow_id: int) -> BoardWorkflow:
        response = await self._call(
            "get_workflow", {"workspace_id": workspace_id, "workflow_id": workflow_id}
        )
        return decode(response.workflow)

    async def create_workflow(
        self,
        workspace_id: str,
        *,
        name: str | None = None,
        copy_of: int | None = None,
    ) -> BoardWorkflow:
        """A new workflow: a copy of ``copy_of``, else of the default one."""
        response = await self._call(
            "create_workflow",
            {"workspace_id": workspace_id, "name": name, "copy_of": copy_of},
        )
        return decode(response.workflow)

    async def update_workflow(
        self,
        workspace_id: str,
        workflow_id: int,
        definition: dict[str, Any],
        version: int,
    ) -> BoardWorkflow:
        """Replace the workflow's definition. ``version``: the version it was
        read at (``WorkConflict`` when it changed since)."""
        response = await self._call(
            "update_workflow",
            {
                "workspace_id": workspace_id,
                "workflow_id": workflow_id,
                "definition": definition,  # one JSON object on the wire
                "version": version,
            },
        )
        return decode(response.workflow)

    async def delete_workflow(self, workspace_id: str, workflow_id: int) -> None:
        await self._call(
            "delete_workflow",
            {"workspace_id": workspace_id, "workflow_id": workflow_id},
        )

    async def set_default_workflow(
        self, workspace_id: str, workflow_id: int
    ) -> BoardWorkflow:
        response = await self._call(
            "set_default_workflow",
            {"workspace_id": workspace_id, "workflow_id": workflow_id},
        )
        return decode(response.workflow)

    # The work agents' tools over MCP: ABI's MCP route calls them for the agent
    # session its session key is bound to, as that session's owner.

    async def agent_tools(self, session_id: str) -> builtins.list[str]:
        """The names of the tools the agent session gets now: those of a live
        coordinator, thread or Master of the caller's; none for any other."""
        response = await self._call("agent_tools", {"session_id": session_id})
        return list(response.tools)

    async def agent_operation(
        self, session_id: str, tool: str, arguments: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """One call of a tool by the agent session, as the agent's account on
        behalf of its person: its answer, as JSON values. ``NotFound`` for a
        session that is no live agent of the caller's; ``WorkInvalid`` for a
        refusal (the message says why)."""
        request = pb.AgentOperationRequest(
            session_id=session_id, tool=tool, arguments_json=json.dumps(arguments or {})
        )
        # A tool may write: sent again only when no engine answered, never after an
        # engine's own "unavailable", which may come once the write is done.
        loop = asyncio.get_running_loop()
        give_up = loop.time() + self._unavailable_seconds
        delay = _FIRST_DELAY
        while True:
            try:
                response = await self._client._transport.call(
                    f"{SUBJECT_PREFIX}.agent_operation",
                    request,
                    pb.AgentOperationResponse,
                    timeout=AGENT_OPERATION_SECONDS,
                )
                break
            except NoRespondersError as exc:
                remaining = give_up - loop.time()
                if remaining <= 0:
                    raise _unavailable() from exc
                await asyncio.sleep(min(delay, remaining))
                delay = min(delay * 2, _MAX_DELAY)
            except asyncio.TimeoutError as exc:
                raise WorkResultUnknown(
                    "RESULT_UNKNOWN", "No answer to agent_operation in time"
                ) from exc
            except RPCError as exc:
                raise _error(exc) from exc
        answer: dict[str, Any] = json.loads(response.result_json or "{}")
        return answer

    # Schedules.

    async def list_schedules(
        self, workspace_id: str, *, project_id: int | None = None
    ) -> builtins.list[Schedule]:
        """The schedules of the workspace's projects the caller may list (of one
        project when ``project_id`` is given)."""
        response = await self._call(
            "list_schedules", {"workspace_id": workspace_id, "project_id": project_id}
        )
        return [decode(s) for s in response.schedules]

    async def get_schedule(self, schedule_id: int) -> Schedule:
        response = await self._call("get_schedule", {"schedule_id": schedule_id})
        return decode(response.schedule)

    async def create_schedule(
        self,
        project_id: int,
        title: str,
        cron: str,
        timezone: str,
        *,
        description: str = "",
        workflow_id: int | None = None,
        stage: str | None = None,
        links: builtins.list[str] | None = None,
        target: str | None = None,
        lands: bool = True,
        new_branch: bool = False,
        new_from: str | None = None,
        choice: ScheduleChoice | dict[str, Any] | None = None,
        paused: bool = False,
    ) -> Schedule:
        """A schedule of the project: a task from this template at each due time
        of ``cron`` (5 fields) in ``timezone`` (an IANA zone). The caller is its
        owner: each run's task is theirs. Nothing runs at once."""
        new = {
            "title": title,
            "cron": cron,
            "timezone": timezone,
            "description": description,
            "workflow_id": workflow_id,
            "stage": stage,
            "links": links or [],
            "target": target,
            "lands": lands,
            "new_branch": new_branch,
            "new_from": new_from,
            "choice": choice,
            "paused": paused,
        }
        response = await self._call(
            "create_schedule", {"project_id": project_id, "schedule": new}
        )
        return decode(response.schedule)

    async def update_schedule(
        self,
        schedule_id: int,
        *,
        title: str | None = None,
        description: str | None = None,
        cron: str | None = None,
        timezone: str | None = None,
        project_id: int | None = None,
        workflow_id: int | None = None,
        stage: str | None = None,
        links: builtins.list[str] | None = None,
        target: str | None = None,
        lands: bool | None = None,
        new_branch: bool | None = None,
        new_from: str | None = None,
        choice: ScheduleChoice | dict[str, Any] | None = None,
        clear: builtins.list[str] | None = None,
        version: int | None = None,
    ) -> Schedule:
        """Change the fields given (None keeps a field; ``links=[]`` clears the
        links). ``clear`` names the fields to empty (``workflow_id``, ``stage``,
        ``target``, ``new_from``, ``choice``). ``project_id`` moves it to another
        project of its workspace. ``version``: the version it was read at
        (``WorkConflict`` when it changed since)."""
        changes = message(
            pb.ScheduleChanges,
            {
                "title": title,
                "description": description,
                "cron": cron,
                "timezone": timezone,
                "project_id": project_id,
                "workflow_id": workflow_id,
                "stage": stage,
                "target": target,
                "lands": lands,
                "new_branch": new_branch,
                "new_from": new_from,
                "choice": choice,
                "clear": clear or [],
            },
        )
        # Set even when empty: an empty list clears the links, None keeps them.
        if links is not None:
            changes.links.SetInParent()
            changes.links.urls.extend(links)
        response = await self._call(
            "update_schedule",
            {"schedule_id": schedule_id, "changes": changes, "version": version},
        )
        return decode(response.schedule)

    async def pause_schedule(self, schedule_id: int) -> Schedule:
        response = await self._call("pause_schedule", {"schedule_id": schedule_id})
        return decode(response.schedule)

    async def resume_schedule(self, schedule_id: int) -> Schedule:
        """``WorkInvalid`` while its owner does not work on its project."""
        response = await self._call("resume_schedule", {"schedule_id": schedule_id})
        return decode(response.schedule)

    async def delete_schedule(self, schedule_id: int) -> None:
        """The tasks it made stay."""
        await self._call("delete_schedule", {"schedule_id": schedule_id})

    async def run_schedule(self, schedule_id: int) -> Schedule:
        """Run now: a task for its owner, under the rules of a due run.
        ``WorkBusy`` (with ``task_id``) while the task of its last run is open."""
        response = await self._call("run_schedule", {"schedule_id": schedule_id})
        return decode(response.schedule)

    async def hand_over_schedule(self, schedule_id: int, owner_id: str) -> Schedule:
        """It and the tasks its runs make from now on belong to ``owner_id``,
        who must be able to create tasks in its project."""
        response = await self._call(
            "hand_over_schedule", {"schedule_id": schedule_id, "owner_id": owner_id}
        )
        return decode(response.schedule)

    async def preview_schedule(
        self,
        workspace_id: str,
        cron: str,
        timezone: str,
        count: int = 3,
        project_id: int | None = None,
    ) -> builtins.list[datetime]:
        """The next ``count`` due times of a cron expression in a zone, for a
        caller who may list the schedules of the workspace, or of
        ``project_id`` (a project of the workspace) when given.
        ``WorkInvalid``, with why, for one that is wrong."""
        response = await self._call(
            "preview_schedule",
            {
                "workspace_id": workspace_id,
                "cron": cron,
                "timezone": timezone,
                "count": count,
                "project_id": project_id,
            },
        )
        return [decode(due) for due in response.due]

    async def add_schedule_file(
        self, schedule_id: int, name: str, content_type: str, data: bytes
    ) -> ScheduleFile:
        """Attach ``data`` (at most 25 MB) to a schedule: each run's task gets a
        copy. Sent again only while no engine opens the upload; once it has
        started, a lost engine is ``WorkResultUnknown``."""
        metadata = pb.AddScheduleFile(
            schedule_id=schedule_id,
            name=name,
            content_type=content_type,
            size=len(data),
        )
        return await self._upload(ADD_SCHEDULE_FILE, metadata, data, pb.ScheduleFile)

    async def remove_schedule_file(
        self, schedule_id: int, file_id: int
    ) -> ScheduleFile:
        response = await self._call(
            "remove_schedule_file", {"schedule_id": schedule_id, "file_id": file_id}
        )
        return decode(response.file)

    async def read_schedule_file(
        self, schedule_id: int, file_id: int
    ) -> ScheduleFileContent:
        """A file of a schedule with its bytes."""
        metadata = pb.ReadScheduleFile(schedule_id=schedule_id, file_id=file_id)
        file, data = await self._download(READ_SCHEDULE_FILE, metadata, pb.ScheduleFile)
        return ScheduleFileContent(file=file, data=data)

    # Coordinators (each the caller's own)

    async def list_coordinators(self, workspace_id: str) -> builtins.list[Coordinator]:
        """The caller's coordinators seen from the workspace: their organisation's,
        the workspace's, then each of its projects', on or off."""
        response = await self._call("list_coordinators", {"workspace_id": workspace_id})
        return [decode(c) for c in response.coordinators]

    async def get_coordinator(self, coordinator: str) -> Coordinator:
        response = await self._call("get_coordinator", {"coordinator": coordinator})
        return decode(response.coordinator)

    async def configure_coordinator(
        self,
        coordinator: str,
        enabled: bool,
        recipe: CoordinatorRecipe | dict[str, Any] | None = None,
    ) -> Coordinator:
        """Switch the caller's coordinator on (their consent that it acts for
        them, given in their own call only) or off, and set its recipe (None:
        the default of its kind)."""
        response = await self._call(
            "configure_coordinator",
            {"coordinator": coordinator, "enabled": enabled, "recipe": recipe},
        )
        return decode(response.coordinator)

    async def read_coordinator_log(
        self,
        coordinator: str,
        thread_id: int | None = None,
        before: int | None = None,
        limit: int = 50,
    ) -> CoordinatorLog:
        """A page of its chat (of one of its threads with ``thread_id``),
        oldest first, before the entry ``before``; and the read mark."""
        response = await self._call(
            "read_coordinator_log",
            {
                "coordinator": coordinator,
                "thread_id": thread_id,
                "before": before,
                "limit": limit,
            },
        )
        return decode(response.log)

    async def mark_coordinator_read(
        self, coordinator: str, up_to: int, thread_id: int | None = None
    ) -> CoordinatorLog:
        response = await self._call(
            "mark_coordinator_read",
            {"coordinator": coordinator, "up_to": up_to, "thread_id": thread_id},
        )
        return decode(response.log)

    async def talk_to_coordinator(
        self, coordinator: str, text: str, thread_id: int | None = None
    ) -> CoordinatorLogEntry:
        response = await self._call(
            "talk_to_coordinator",
            {"coordinator": coordinator, "text": text, "thread_id": thread_id},
        )
        return decode(response.entry)

    async def wake_coordinator(self, coordinator: str) -> Coordinator:
        response = await self._call("wake_coordinator", {"coordinator": coordinator})
        return decode(response.coordinator)

    async def list_coordinator_threads(
        self, coordinator: str
    ) -> builtins.list[CoordinatorThread]:
        response = await self._call(
            "list_coordinator_threads", {"coordinator": coordinator}
        )
        return [decode(t) for t in response.threads]

    async def open_coordinator_thread(
        self,
        coordinator: str,
        title: str,
        text: str,
        project_ids: builtins.list[int] | None = None,
        task_ids: builtins.list[int] | None = None,
    ) -> CoordinatorThread:
        response = await self._call(
            "open_coordinator_thread",
            {
                "coordinator": coordinator,
                "title": title,
                "text": text,
                "project_ids": project_ids or [],
                "task_ids": task_ids or [],
            },
        )
        return decode(response.thread)

    async def close_coordinator_thread(
        self, coordinator: str, thread_id: int
    ) -> CoordinatorThread:
        response = await self._call(
            "close_coordinator_thread",
            {"coordinator": coordinator, "thread_id": thread_id},
        )
        return decode(response.thread)

    async def list_coordinator_proposals(
        self, coordinator: str
    ) -> builtins.list[CoordinatorProposal]:
        response = await self._call(
            "list_coordinator_proposals", {"coordinator": coordinator}
        )
        return [decode(p) for p in response.proposals]

    # Requests

    async def list_coordinator_requests(
        self, workspace_id: str, answered: int = 0
    ) -> builtins.list[CoordinatorRequestEntry]:
        """The open requests the caller settles in the workspace's organisation:
        their own coordinators', and those that name them as an approver. Then the
        ``answered`` requests (50 at most) of their own coordinators answered last,
        the last answered first."""
        response = await self._call(
            "list_coordinator_requests",
            {"workspace_id": workspace_id, "answered": answered},
        )
        return [decode(r) for r in response.requests]

    async def approve_coordinator_request(
        self, workspace_id: str, request_id: int
    ) -> CoordinatorRequestEntry:
        response = await self._call(
            "approve_coordinator_request",
            {"workspace_id": workspace_id, "request_id": request_id},
        )
        return decode(response.request)

    async def decline_coordinator_request(
        self, workspace_id: str, request_id: int, reason: str | None = None
    ) -> CoordinatorRequestEntry:
        response = await self._call(
            "decline_coordinator_request",
            {"workspace_id": workspace_id, "request_id": request_id, "reason": reason},
        )
        return decode(response.request)

    # The caller's Master

    async def get_master(self, workspace_id: str) -> MasterState:
        response = await self._call("get_master", {"workspace_id": workspace_id})
        return decode(response.master)

    async def start_master(self, workspace_id: str) -> MasterState:
        response = await self._call("start_master", {"workspace_id": workspace_id})
        return decode(response.master)

    async def new_master(self, workspace_id: str) -> MasterState:
        response = await self._call("new_master", {"workspace_id": workspace_id})
        return decode(response.master)

    async def stop_master(self, workspace_id: str) -> MasterState:
        response = await self._call("stop_master", {"workspace_id": workspace_id})
        return decode(response.master)

    async def list_master_requests(
        self, workspace_id: str
    ) -> builtins.list[MasterRequestEntry]:
        """The caller's Masters' latest write requests, and the pending ones
        that name them as an approver."""
        response = await self._call(
            "list_master_requests", {"workspace_id": workspace_id}
        )
        return [decode(r) for r in response.requests]

    async def approve_master_request(
        self, workspace_id: str, request_id: int, comment: str | None = None
    ) -> MasterRequestEntry:
        response = await self._call(
            "approve_master_request",
            {
                "workspace_id": workspace_id,
                "request_id": request_id,
                "comment": comment,
            },
        )
        return decode(response.request)

    async def deny_master_request(
        self, workspace_id: str, request_id: int, comment: str | None = None
    ) -> MasterRequestEntry:
        response = await self._call(
            "deny_master_request",
            {
                "workspace_id": workspace_id,
                "request_id": request_id,
                "comment": comment,
            },
        )
        return decode(response.request)

    async def read_master_output(self, workspace_id: str, request_id: int) -> str:
        response = await self._call(
            "read_master_output",
            {"workspace_id": workspace_id, "request_id": request_id},
        )
        return response.output

    # Settings › Coordinators of the organisation

    async def get_coordinator_settings(self, workspace_id: str) -> CoordinatorSettings:
        response = await self._call(
            "get_coordinator_settings", {"workspace_id": workspace_id}
        )
        return decode(response.settings)

    async def update_coordinator_settings(
        self, workspace_id: str, settings: CoordinatorSettings | dict[str, Any]
    ) -> CoordinatorSettings:
        """``settings.version``: the version they were read at
        (``WorkConflict`` when they changed since)."""
        response = await self._call(
            "update_coordinator_settings",
            {"workspace_id": workspace_id, "settings": settings},
        )
        return decode(response.settings)
