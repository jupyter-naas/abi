"""The NATS contract of ``agent_session`` that its primary and its client share:
subjects, the auth header, the follow stream and how a refusal goes on the wire.

Its own module, as ``activity_log_nats_contract`` is: neither adapter imports
the other. The messages are ``naas_abi_proto/agent_session/v1/agent_session.proto``.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from naas_abi_core.services.agent_session.AgentSessionPorts import (
    ERRORS_BY_CODE,
    AccessRequestNotFoundError,
    SessionNotFoundError,
)
from naas_abi_core.services.agent_session.LoginPorts import (
    LOGIN_ERRORS_BY_CODE,
    LoginNotFoundError,
    login_not_found_message,
)
from naas_abi_core.services.agent_session.MachinePorts import (
    MACHINE_ERRORS_BY_CODE,
    MachineNotFoundError,
    machine_not_found_message,
)
from naas_abi_core.services.iam.guard import raise_authorization_error

SERVICE_NAME = "agent_session"
SERVICE_VERSION = "1.0.0"
SUBJECT_PREFIX = "abi.svc.agent_session.v1"
# Follow: a transfer/v1 stream, operation ``follow`` (``FOLLOW``). Add a file:
# an upload on the same subject, operation ``add_file`` (``ADD_FILE``).
TRANSFER_PREFIX = f"{SUBJECT_PREFIX}.transfer"
FOLLOW = "follow"
ADD_FILE = "add_file"

# The request and reply operations, each on ``<SUBJECT_PREFIX>.<operation>``.
OPERATIONS = (
    "start",
    "prompt",
    "answer",
    "cancel",
    "stop",
    "resume",
    "close",
    "list",
    "list_all",
    "list_live",
    # The stop of all agents of the platform.
    "stop_all_agents",
    "allow_agents_again",
    "agents_stop",
    "get",
    "events",
    # Enrolled machines.
    "create_enrol_code",
    "enrol_machine",
    "list_machines",
    "list_all_machines",
    "get_machine",
    "remove_machine",
    # Agent profiles.
    "list_profiles",
    "get_profile",
    "create_profile",
    "update_profile",
    "delete_profile",
    # Direct mode on enrolled machines (the organisation's switch).
    "direct_mode",
    # Terminal takeover.
    "take_over",
    "give_back",
    "attach_terminal",
    # Sandbox policies.
    "get_sandbox_policy",
    "update_sandbox_policy",
    "effective_sandbox_policy",
    # Access requests.
    "answer_access",
    "list_access_requests",
    # Own logins: never a token (adding one and replacing its token are in
    # process only).
    "list_logins",
    "get_login",
    "rename_login",
    "remove_login",
    "set_login_order",
    "refresh_login_usage",
)

# The header that carries the caller's engine token (``engine.nats_auth``).
AUTH_HEADER = "Nats-Auth-Token"

# A terminal tab's control messages: one JSON object in a text frame
# (``agent_session.proto``, "Terminal takeover").
TERMINAL_RESIZE = "resize"
TERMINAL_TAKE_KEYBOARD = "take_keyboard"
TERMINAL_GIVE_BACK = "give_back"
TERMINAL_STATUS = "status"
TERMINAL_ENDED = "ended"
# The most a control message may hold: they are small.
TERMINAL_CONTROL_BYTES = 4096


def terminal_control(kind: str, **fields: Any) -> bytes:
    """One control message of a terminal tab, as a text frame's data."""
    return json.dumps({"type": kind, **fields}, separators=(",", ":")).encode()


def read_terminal_control(data: bytes) -> dict[str, Any] | None:
    """A text frame's control message; None when it is not one (too large,
    not a JSON object, no ``type``)."""
    if len(data) > TERMINAL_CONTROL_BYTES:
        return None
    try:
        value = json.loads(data)
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(value, dict) or not isinstance(value.get("type"), str):
        return None
    return value


# Refusals a caller can try again later: no runner here, no room for an agent, or
# an offer or a git name that could not be read.
RETRYABLE = frozenset(
    {
        "CAPACITY",
        "UNAVAILABLE",
        "OFFER_NOT_READ",
        "GIT_IDENTITY_NOT_READ",
        "AGENTS_STOP_NOT_READ",
    }
)


def raise_for_error(code: str, message: str, session_id: str | None) -> None:
    """Raise what the primary encoded: the service's own refusal by its code,
    ``SessionNotFoundError`` for ``NOT_FOUND`` on a session (IAM's
    ``ResourceNotFoundError`` for a call that names none: a start, a list),
    IAM's ``PermissionDeniedError``, else ``RuntimeError``."""
    if code == "NOT_FOUND" and session_id:
        error = SessionNotFoundError(session_id)
        error.args = (message,)
        raise error
    raise_authorization_error(code, message)
    # A session on a machine refuses with the machines' codes too
    # (``MACHINE_OFFLINE``, ``MACHINE_REMOVED``), and a start or a resume that
    # names a credential with the logins' (``LOGIN_NOT_IN_PERSON``, ...).
    cls = (
        ERRORS_BY_CODE.get(code)
        or MACHINE_ERRORS_BY_CODE.get(code)
        or LOGIN_ERRORS_BY_CODE.get(code)
    )
    if cls is not None:
        raise cls.from_wire(message)
    raise RuntimeError(f"agent_session NATS RPC failed ({code}): {message}")


def credential_errors(
    credential: str | None,
    then: Callable[[str, str, str | None], None],
) -> Callable[[str, str, str | None], None]:
    """``then``, except that a ``NOT_FOUND`` with the message of the login
    ``credential`` raises ``LoginNotFoundError`` (another user's login id: not
    found, as one that does not exist)."""

    def raise_error(code: str, message: str, ref: str | None) -> None:
        if (
            code == "NOT_FOUND"
            and credential
            and message == login_not_found_message(credential)
        ):
            error = LoginNotFoundError(credential)
            error.args = (message,)
            raise error
        then(code, message, ref)

    return raise_error


def raise_for_start_on_machine(code: str, message: str, machine_id: str | None) -> None:
    """A start that names a machine: ``MachineNotFoundError`` only for the
    machine's own ``NOT_FOUND`` (its message), not for another one of the call
    (a workspace the caller cannot see); else as ``raise_for_error``."""
    if (
        code == "NOT_FOUND"
        and machine_id
        and message == machine_not_found_message(machine_id)
    ):
        error = MachineNotFoundError(machine_id)
        error.args = (message,)
        raise error
    raise_for_error(code, message, None)


def raise_for_access_error(code: str, message: str, request_id: str | None) -> None:
    """As ``raise_for_error``, for an answer to an access request:
    ``AccessRequestNotFoundError`` for the request's own ``NOT_FOUND`` (its
    message), not for another one of the call."""
    if code == "NOT_FOUND" and request_id:
        error = AccessRequestNotFoundError(request_id)
        if message == str(error):
            raise error
    raise_for_error(code, message, None)


def raise_for_machine_error(code: str, message: str, machine_id: str | None) -> None:
    """As ``raise_for_error``, for a machine: ``MachineNotFoundError`` for
    ``NOT_FOUND`` on a machine, the machines' own refusals by their code."""
    if code == "NOT_FOUND" and machine_id:
        error = MachineNotFoundError(machine_id)
        error.args = (message,)
        raise error
    cls = MACHINE_ERRORS_BY_CODE.get(code)
    if cls is not None:
        raise cls.from_wire(message)
    raise_for_error(code, message, None)


def raise_for_login_error(code: str, message: str, login_id: str | None) -> None:
    """As ``raise_for_error``, for a login: ``LoginNotFoundError`` for
    ``NOT_FOUND`` on a login, the logins' own refusals by their code."""
    if code == "NOT_FOUND" and login_id:
        error = LoginNotFoundError(login_id)
        error.args = (message,)
        raise error
    cls = LOGIN_ERRORS_BY_CODE.get(code)
    if cls is not None:
        raise cls.from_wire(message)
    raise_for_error(code, message, None)
