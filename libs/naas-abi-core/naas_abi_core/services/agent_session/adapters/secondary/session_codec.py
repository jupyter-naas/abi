"""Sessions and events as document values, with ``_schema`` (shared by the
store adapters)."""

from __future__ import annotations

from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any

from naas_abi_core.services.agent_session.adapters.secondary.profile_codec import (
    launch_profile_from_data,
    launch_profile_to_data,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    ORGANISATION_CREDENTIAL,
    SCHEMA,
    SESSION_SCHEMA,
    AgentInfo,
    AgentSettings,
    AgentValue,
    EventKind,
    ImportMark,
    McpKeyRef,
    Session,
    SessionEvent,
    SessionState,
    SessionUsage,
    StartedFor,
    StopReason,
    TerminalLease,
    UsageWait,
)


def event_id(session_id: str, seq: int) -> str:
    # Zero-padded, so that ids sort in ``seq`` order.
    return f"{session_id}#{seq:020d}"


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def session_to_data(session: Session) -> dict[str, Any]:
    agent = session.agent
    return {
        "_schema": SESSION_SCHEMA,
        "id": session.id,
        "owner": session.owner,
        "workspace_id": session.workspace_id,
        "container": session.container,
        "profile_id": session.profile_id,
        "title": session.title,
        "state": session.state.value,
        "acp_session_id": session.acp_session_id,
        "agent": None
        if agent is None
        else {
            "name": agent.name,
            "version": agent.version,
            "protocol_version": agent.protocol_version,
            "load_session": agent.load_session,
        },
        "mode": session.mode,
        "current_turn_id": session.current_turn_id,
        "open_requests": [
            {
                "id": request_id,
                "kind": kind,
                "taken": request_id in session.taken_requests,
            }
            for request_id, kind in session.open_requests
        ],
        "last_seq": session.last_seq,
        "runner": session.runner,
        "created_at": _utc(session.created_at),
        "updated_at": _utc(session.updated_at),
        "last_activity_at": _utc(session.last_activity_at),
        "machine_id": session.machine_id,
        "direct": session.direct,
        # The account that started it for its owner (a work agent's), by id.
        "started_by": session.started_by,
        "started_by_name": session.started_by_name,
        # The key names its launches got (names, never a value); None: not recorded.
        "keys_given": None if session.keys_given is None else list(session.keys_given),
        "environment_id": session.environment_id,
        # When that sandbox was made, at the last start that worked.
        "sandbox_created_at": session.sandbox_created_at,
        "repository": session.repository,
        "branch": session.branch,
        "cut_from": list(session.cut_from),
        # The profile resolved at the start: names of secrets, never values.
        "profile": None
        if session.profile is None
        else launch_profile_to_data(session.profile),
        # The current MCP key: its id and reference, never its value.
        "mcp_key": _mcp_key_to_data(session.mcp_key),
        # A terminal takeover: who holds the TUI (tab ids, times; never a
        # terminal byte), and the history count of the replay import.
        "lease": _lease_to_data(session.lease),
        "import_mark": _mark_to_data(session.import_mark),
        # What its agent runs on: ``organisation`` or a login id, never a value.
        "credential": session.credential,
        # A usage limit: when it continues, and with what prompt. Its time is
        # also a field of its own, the key of the wait check's index (absent
        # when the session does not wait).
        "usage_wait": _wait_to_data(session.usage_wait),
        "wait_until": None
        if session.usage_wait is None
        else _utc(session.usage_wait.until),
        # What its agent works with, as its program reported it.
        "settings": _settings_to_data(session.settings),
        # The last context and cost, how the last turn ended, and the task it
        # was started for.
        "usage": None if session.usage is None else asdict(session.usage),
        "last_stop_reason": None
        if session.last_stop_reason is None
        else session.last_stop_reason.value,
        "started_for": None
        if session.started_for is None
        else asdict(session.started_for),
    }


def _settings_to_data(settings: AgentSettings | None) -> dict[str, Any] | None:
    return None if settings is None else asdict(settings)


def _settings_from_data(data: Any) -> AgentSettings | None:
    if not data:
        return None

    def value(name: str) -> AgentValue:
        given = data.get(name) or {}
        return AgentValue(
            asked=given.get("asked"),
            used=given.get("used"),
            option=given.get("option"),
            refused=bool(given.get("refused")),
        )

    return AgentSettings(
        program=str(data.get("program") or ""),
        model=value("model"),
        effort=value("effort"),
    )


def _usage_from_data(data: Any) -> SessionUsage | None:
    if not data:
        return None
    return SessionUsage(
        context_used=data.get("context_used"),
        context_size=data.get("context_size"),
        cost=data.get("cost"),
        currency=data.get("currency"),
    )


def _started_for_from_data(data: Any) -> StartedFor | None:
    if not data:
        return None
    return StartedFor(
        task_id=int(data["task_id"]),
        stage=str(data.get("stage") or ""),
        agent=str(data.get("agent") or ""),
    )


def _wait_to_data(wait: UsageWait | None) -> dict[str, Any] | None:
    if wait is None:
        return None
    return {
        "until": _utc(wait.until),
        "continue_turn": wait.continue_turn,
        "resend_turn": wait.resend_turn,
        "groups": None if wait.groups is None else list(wait.groups),
    }


def _wait_from_data(data: Any) -> UsageWait | None:
    if not data:
        return None
    return UsageWait(
        until=_utc(data["until"]),
        continue_turn=bool(data.get("continue_turn")),
        resend_turn=data.get("resend_turn"),
        groups=None if data.get("groups") is None else tuple(data["groups"]),
    )


def _lease_to_data(lease: TerminalLease | None) -> dict[str, Any] | None:
    if lease is None:
        return None
    return {
        "holder": lease.holder,
        "since": _utc(lease.since),
        "writer": lease.writer,
        "browser_at": None if lease.browser_at is None else _utc(lease.browser_at),
    }


def _mark_to_data(mark: ImportMark | None) -> dict[str, Any] | None:
    if mark is None:
        return None
    return {
        "count": mark.count,
        "digest": mark.digest,
        "reason": mark.reason,
        "by": mark.by,
    }


def _mcp_key_to_data(key: McpKeyRef | None) -> dict[str, Any] | None:
    if key is None:
        return None
    return {
        "key_id": key.key_id,
        "ref": key.ref,
        "expires_at": _utc(key.expires_at),
        "previous": _mcp_key_to_data(key.previous),
    }


def _upcast(data: dict[str, Any]) -> dict[str, Any]:
    """A stored session in the shape of ``SESSION_SCHEMA``. 1 -> 2: before own
    logins, a session on ABI that had started ran on the organisation's key;
    one on a machine, or one that never started, has no credential."""
    if int(data.get("_schema") or 1) < 2:
        data = dict(data)
        started = bool(data.get("acp_session_id"))
        data["credential"] = (
            ORGANISATION_CREDENTIAL if started and not data.get("machine_id") else None
        )
        data["_schema"] = 2
    return data


def session_from_data(data: dict[str, Any], version: int) -> Session:
    data = _upcast(data)
    agent = data.get("agent")
    return Session(
        id=data["id"],
        owner=data["owner"],
        workspace_id=data["workspace_id"],
        container=data.get("container"),
        profile_id=data["profile_id"],
        title=data.get("title") or "",
        state=SessionState(data["state"]),
        acp_session_id=data.get("acp_session_id"),
        agent=None
        if not agent
        else AgentInfo(
            name=agent.get("name") or "",
            version=agent.get("version") or "",
            protocol_version=int(agent.get("protocol_version") or 0),
            load_session=bool(agent.get("load_session")),
        ),
        mode=data.get("mode"),
        current_turn_id=data.get("current_turn_id"),
        open_requests=tuple(
            (str(r["id"]), str(r["kind"])) for r in data.get("open_requests") or ()
        ),
        taken_requests=tuple(
            str(r["id"]) for r in data.get("open_requests") or () if r.get("taken")
        ),
        last_seq=int(data.get("last_seq") or 0),
        runner=data.get("runner"),
        created_at=_utc(data["created_at"]),
        updated_at=_utc(data["updated_at"]),
        last_activity_at=_utc(data["last_activity_at"]),
        # Absent in a session stored before machines: ABI (hosted).
        machine_id=data.get("machine_id"),
        direct=bool(data.get("direct")),
        # Absent in a session stored before it was recorded: its owner's.
        started_by=data.get("started_by"),
        started_by_name=data.get("started_by_name"),
        # Absent in a session stored before it was recorded: not known.
        keys_given=None
        if data.get("keys_given") is None
        else tuple(str(k) for k in data["keys_given"]),
        # Absent in a session stored before sandboxes: none.
        environment_id=data.get("environment_id"),
        sandbox_created_at=data.get("sandbox_created_at"),
        repository=data.get("repository"),
        branch=data.get("branch"),
        # Absent in a session stored before branches were cut: the default.
        cut_from=tuple(data.get("cut_from") or ()),
        # Absent in a session stored before profile copies: resolved again.
        profile=launch_profile_from_data(data.get("profile")),
        # Absent in a session stored before MCP keys: none.
        mcp_key=_mcp_key_from_data(data.get("mcp_key")),
        # Absent in a session stored before terminal takeover: none.
        lease=_lease_from_data(data.get("lease")),
        import_mark=_mark_from_data(data.get("import_mark")),
        credential=data.get("credential"),
        # Absent in a session stored before usage waits: none.
        usage_wait=_wait_from_data(data.get("usage_wait")),
        # Absent in a session stored before they were recorded: as asked for.
        settings=_settings_from_data(data.get("settings")),
        # Absent in a session stored before they were recorded: not known.
        usage=_usage_from_data(data.get("usage")),
        last_stop_reason=None
        if not data.get("last_stop_reason")
        else StopReason(data["last_stop_reason"]),
        started_for=_started_for_from_data(data.get("started_for")),
        version=version,
    )


def _lease_from_data(data: Any) -> TerminalLease | None:
    if not data:
        return None
    browser_at = data.get("browser_at")
    return TerminalLease(
        holder=str(data["holder"]),
        since=_utc(data["since"]),
        writer=data.get("writer"),
        browser_at=None if browser_at is None else _utc(browser_at),
    )


def _mark_from_data(data: Any) -> ImportMark | None:
    if not data:
        return None
    return ImportMark(
        count=int(data["count"]),
        digest=data.get("digest"),
        reason=data.get("reason"),
        by=data.get("by"),
    )


def _mcp_key_from_data(data: Any) -> McpKeyRef | None:
    if not data:
        return None
    return McpKeyRef(
        key_id=str(data["key_id"]),
        ref=str(data["ref"]),
        expires_at=_utc(data["expires_at"]),
        previous=_mcp_key_from_data(data.get("previous")),
    )


def event_to_data(event: SessionEvent) -> dict[str, Any]:
    return {
        "_schema": SCHEMA,
        "session_id": event.session_id,
        "seq": event.seq,
        "at": _utc(event.at),
        "turn_id": event.turn_id,
        "kind": event.kind.value,
        "data": event.data,
    }


def event_from_data(data: dict[str, Any]) -> SessionEvent:
    return SessionEvent(
        session_id=data["session_id"],
        seq=int(data["seq"]),
        at=_utc(data["at"]),
        turn_id=data.get("turn_id"),
        kind=EventKind(data["kind"]),
        data=dict(data.get("data") or {}),
    )
