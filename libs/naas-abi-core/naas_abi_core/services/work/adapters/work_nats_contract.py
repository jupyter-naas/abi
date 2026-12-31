"""The NATS contract of ``work`` that its primary and its client share: subjects, the auth header, the file
transfers, the stream of a run's events, and how each refusal goes on the wire.

Its own module, as ``agent_session_nats_contract`` is: neither adapter imports the other. The messages are
``naas_abi_proto/work/v1/work.proto``.

Codes (``CallError.code``):

- ``NOT_FOUND``: ``WorkNotFound`` (no such resource, or the caller may not see it);
- ``PERMISSION_DENIED``: IAM's ``PermissionDeniedError``;
- ``INVALID_ARGUMENT``: ``WorkInvalid`` (the message says what to change);
- ``VERSION_CONFLICT``: ``WorkConflict``; ``conflict_detail.stored_version`` is its ``version`` when known;
- ``UNAVAILABLE`` (retryable): ``WorkUnavailable``, the engine that answered does not hold the work lease, and did
  nothing;
- ``RESULT_UNKNOWN``: ``WorkUnknown``, the call began and its result is not known; so is any fault of the service
  (``INTERNAL``);
- ``BUSY``: ``WorkBusy``, a schedule's run now while the task of its last run is open; ``busy_detail.task_id`` is
  that task. No other code fits: the request is right, and the same request is right again once the task is closed.
"""

from __future__ import annotations

from typing import NamedTuple, NoReturn

from naas_abi_core.engine.nats_identity import WorkspaceIdRefusedError
from naas_abi_core.services.iam.enforcement import authorization_error_code
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.work.iam_catalog import (
    EVENTS_PREFIX,
    SUBJECT_PREFIX,
    TRANSFER_PREFIX,
)
from naas_abi_core.services.work.WorkPorts import (
    WorkBusy,
    WorkConflict,
    WorkInvalid,
    WorkNotFound,
    WorkRefused,
    WorkUnavailable,
    WorkUnknown,
)

__all__ = [
    "ADD_FILE",
    "ADD_SCHEDULE_FILE",
    "AUTH_HEADER",
    "EVENTS_PREFIX",
    "OPERATIONS",
    "READ_FILE",
    "READ_SCHEDULE_FILE",
    "RUN_EVENTS",
    "SERVICE_NAME",
    "SERVICE_VERSION",
    "SUBJECT_PREFIX",
    "TRANSFER_PREFIX",
    "UPLOADS",
    "Refusal",
    "error_of",
    "raise_for_error",
]

SERVICE_NAME = "work"
SERVICE_VERSION = "1.0.0"

# A file's bytes: transfer/v1 operations on ``TRANSFER_PREFIX``.
ADD_FILE = "add_file"  # an upload; metadata ``AddFile``; one frame back, the ``File``
READ_FILE = "read_file"  # metadata ``ReadFile``; frames: the ``File``, then its bytes
# A schedule's file, on the same stream and with the same limits (25 MB a file).
ADD_SCHEDULE_FILE = "add_schedule_file"  # an upload; metadata ``AddScheduleFile``; one frame back, the ``ScheduleFile``
READ_SCHEDULE_FILE = "read_schedule_file"  # metadata ``ReadScheduleFile``; frames: the ``ScheduleFile``, then its bytes
# The uploads of the transfer stream.
UPLOADS = (ADD_FILE, ADD_SCHEDULE_FILE)

# A run's events: a transfer/v1 operation on ``EVENTS_PREFIX``, metadata ``ReadRunEvents``; frames: agent_session's
# ``FollowFrame`` (events in ``seq`` order, which can skip; ``end`` after the last one of the run's stay).
RUN_EVENTS = "run_events"

# The request and reply operations, each on ``<SUBJECT_PREFIX>.<operation>``: every ``Work``, ``WorkSchedules`` and
# ``WorkCoordinators`` operation but the file ones (their bytes) and the run's events.
OPERATIONS = (
    "list_projects",
    "get_project",
    "create_project",
    "update_project",
    "delete_project",
    "board",
    "get_task",
    "create_task",
    "update_task",
    "move_task",
    "archive_task",
    "unarchive_task",
    "delete_task",
    "add_note",
    "get_changes",
    "list_rounds",
    "send_back",
    "link_tasks",
    "unlink_tasks",
    "remove_file",
    "approve_stage",
    "start_run",
    "stop_run",
    "get_landing",
    "land_task",
    "discard_landing",
    "open_pull_request",
    "check_sandboxes",
    "take_over_work",
    "list_workflows",
    "get_workflow",
    "create_workflow",
    "update_workflow",
    "delete_workflow",
    "set_default_workflow",
    "agent_tools",
    "agent_operation",
    "list_schedules",
    "get_schedule",
    "create_schedule",
    "update_schedule",
    "pause_schedule",
    "resume_schedule",
    "delete_schedule",
    "run_schedule",
    "hand_over_schedule",
    "remove_schedule_file",
    "preview_schedule",
    "list_coordinators",
    "get_coordinator",
    "configure_coordinator",
    "read_coordinator_log",
    "mark_coordinator_read",
    "talk_to_coordinator",
    "wake_coordinator",
    "list_coordinator_threads",
    "open_coordinator_thread",
    "close_coordinator_thread",
    "list_coordinator_proposals",
    "list_coordinator_requests",
    "approve_coordinator_request",
    "decline_coordinator_request",
    "get_master",
    "start_master",
    "new_master",
    "stop_master",
    "list_master_requests",
    "approve_master_request",
    "deny_master_request",
    "read_master_output",
    "get_coordinator_settings",
    "update_coordinator_settings",
)

# The header that carries the caller's engine token (``engine.nats_auth``).
AUTH_HEADER = "Nats-Auth-Token"
# The response field that carries the part of a workflow a refusal names (`UpdateWorkflowResponse`).
ELEMENT = "invalid_element"

NOT_FOUND = "NOT_FOUND"
PERMISSION_DENIED = "PERMISSION_DENIED"
INVALID_ARGUMENT = "INVALID_ARGUMENT"
VERSION_CONFLICT = "VERSION_CONFLICT"
UNAVAILABLE = "UNAVAILABLE"
RESULT_UNKNOWN = "RESULT_UNKNOWN"
INTERNAL = "INTERNAL"
BUSY = "BUSY"
# A refusal of IAM whose reason the caller may read (`WorkRefused`).
REFUSED = "WORK_REFUSED"

# Refusals of the transport or of a transfer host, by what the call did: nothing (try again later), nothing (change
# the request).
_DID_NOTHING = frozenset({UNAVAILABLE, "RESOURCE_EXHAUSTED"})
_REFUSED = frozenset({INVALID_ARGUMENT, "PAYLOAD_TOO_LARGE"})
# After a transfer's start, the work service may have done the operation. Only its own refusals prove that it did
# nothing: these codes keep their class. Any other (NOT_FOUND, which the transfer host gives too for a session that is
# gone; CONFLICT, RESOURCE_EXHAUSTED, DEADLINE_EXCEEDED, UNAUTHENTICATED, INTERNAL...) is "result unknown".
NOTHING_DONE_AFTER_START = frozenset(
    {
        PERMISSION_DENIED,
        REFUSED,
        INVALID_ARGUMENT,
        "PAYLOAD_TOO_LARGE",
        VERSION_CONFLICT,
        UNAVAILABLE,
    }
)


class Refusal(NamedTuple):
    """A refusal on the wire: its code, its message, whether it is retryable, and its details (the stored version of
    a conflict, the open task of a busy schedule)."""

    code: str
    message: str
    retryable: bool = False
    stored_version: int | None = None
    task_id: int | None = None


def element_of(exc: BaseException) -> str | None:
    """The part of a workflow a refusal names, sent with it (`invalid_element`, where the response has one)."""
    return exc.element if isinstance(exc, WorkInvalid) else None


def error_of(exc: BaseException) -> Refusal | None:
    """The refusal of an error; None for a fault of the service."""
    if isinstance(exc, WorkUnavailable):
        return Refusal(UNAVAILABLE, str(exc), True)
    if isinstance(exc, WorkUnknown):
        return Refusal(RESULT_UNKNOWN, str(exc))
    if isinstance(exc, WorkNotFound):
        return Refusal(NOT_FOUND, str(exc))
    if isinstance(exc, (WorkInvalid, WorkspaceIdRefusedError)):
        # WorkspaceIdRefusedError: an SDK that names a workspace, not a container.
        return Refusal(INVALID_ARGUMENT, str(exc))
    if isinstance(exc, WorkConflict):
        return Refusal(VERSION_CONFLICT, str(exc), stored_version=exc.version)
    if isinstance(exc, WorkBusy):
        return Refusal(BUSY, str(exc), task_id=exc.task_id)
    if isinstance(exc, WorkRefused):
        return Refusal(REFUSED, str(exc))
    code = authorization_error_code(exc)
    if code is not None:
        return Refusal(code, str(exc))
    return None


def raise_for_error(
    code: str,
    message: str,
    stored_version: int | None = None,
    task_id: int | None = None,
    element: str | None = None,
) -> NoReturn:
    """Raise what the primary encoded, as the service raises it in process. `element`: the part of a workflow a
    refusal names (`WorkInvalid.element`)."""
    if code == NOT_FOUND:
        raise WorkNotFound(message)
    if code == REFUSED:
        raise WorkRefused(message)
    if code in (PERMISSION_DENIED, "UNAUTHENTICATED"):
        raise PermissionDeniedError(message=message)
    if code in _REFUSED:
        raise WorkInvalid(message, element=element)
    if code == VERSION_CONFLICT:
        raise WorkConflict(message, version=stored_version)
    if code == BUSY:
        raise WorkBusy(message, task_id=task_id)
    if code in _DID_NOTHING:
        raise WorkUnavailable(message)
    # RESULT_UNKNOWN, a fault of the service (INTERNAL), a deadline, any other: the call may have been done.
    raise WorkUnknown(message or code)


def raise_after_start(code: str, message: str) -> NoReturn:
    """Raise a refusal that came after a transfer's start (``NOTHING_DONE_AFTER_START``)."""
    if code in NOTHING_DONE_AFTER_START:
        raise_for_error(code, message)
    raise WorkUnknown(
        f"{message or code} (after the start: the operation may be done; read before you send it again)"
    )
