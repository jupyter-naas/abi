"""Workspace profiles, and the profile copy of a session, as document values
with ``_schema`` (shared by the store adapters)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from naas_abi_core.services.agent_session.AgentSessionPorts import Profile
from naas_abi_core.services.agent_session.ProfilePorts import (
    PROFILE_SCHEMA,
    AgentProfile,
    ProfileSpec,
)


def profile_id_of(workspace_id: str, profile_id: str) -> str:
    """The document id: a profile id is unique in its workspace."""
    return f"{workspace_id}:{profile_id}"


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def spec_to_data(spec: ProfileSpec) -> dict[str, Any]:
    return {
        "name": spec.name,
        "description": spec.description,
        "program": spec.program,
        "model": spec.model,
        "tools": list(spec.tools),
        "prompt": spec.prompt,
        "mode": spec.mode,
        "runs": spec.runs,
        "secrets": dict(spec.secrets),
        "env": dict(spec.env),
        "effort": spec.effort,
    }


def spec_from_data(data: dict[str, Any]) -> ProfileSpec:
    return ProfileSpec(
        name=data.get("name") or "",
        description=data.get("description") or "",
        program=data.get("program") or "",
        model=data.get("model") or "",
        tools=tuple(data.get("tools") or ()),
        prompt=data.get("prompt") or "",
        mode=data.get("mode"),
        runs=data.get("runs") or "sandbox",
        secrets=dict(data.get("secrets") or {}),
        env=dict(data.get("env") or {}),
        # Absent in a profile stored before efforts: none.
        effort=data.get("effort"),
    )


def agent_profile_to_data(profile: AgentProfile) -> dict[str, Any]:
    return {
        "_schema": PROFILE_SCHEMA,
        "id": profile.id,
        "workspace_id": profile.workspace_id,
        "container": profile.container,
        "created_by": profile.created_by,
        "created_at": _utc(profile.created_at),
        "updated_at": _utc(profile.updated_at),
        **spec_to_data(profile.spec),
    }


def agent_profile_from_data(data: dict[str, Any], version: int) -> AgentProfile:
    # ``_schema`` 1 is the only shape so far: upcast older shapes here.
    return AgentProfile(
        id=data["id"],
        spec=spec_from_data(data),
        workspace_id=data.get("workspace_id"),
        container=data.get("container"),
        created_by=data.get("created_by"),
        created_at=_utc(data.get("created_at")),
        updated_at=_utc(data.get("updated_at")),
        version=version,
    )


def launch_profile_to_data(profile: Profile) -> dict[str, Any]:
    """A session's copy of its resolved profile: secret key names, never values."""
    return {
        "id": profile.id,
        "command": profile.command,
        "args": list(profile.args),
        "env": dict(profile.env),
        "cwd": profile.cwd,
        "mode": profile.mode,
        "placement": dict(profile.placement),
        "name": profile.name,
        "program": profile.program,
        "model": profile.model,
        "tools": list(profile.tools),
        "prompt": profile.prompt,
        "prompt_method": profile.prompt_method,
        "runs": profile.runs,
        "secrets": [
            {"env": env, "provider": provider, "key": key}
            for env, provider, key in profile.secrets
        ],
        # The people's own logins its program takes (kinds and names, no value).
        "logins": [
            {"kind": kind, "env": env, "provider": provider, "replaces": replaces}
            for kind, env, provider, replaces in profile.logins
        ],
        "builtin": profile.builtin,
        "version": profile.version,
        # The program's TUI command, for a takeover (no secret: checked at load).
        "terminal": list(profile.terminal),
        "terminal_env": dict(profile.terminal_env),
        "meta": dict(profile.meta),
        "task_meta": dict(profile.task_meta),
        "effort": profile.effort,
        "own_effort": profile.own_effort,
        "program_name": profile.program_name,
        "model_id": profile.model_id,
    }


def launch_profile_from_data(data: dict[str, Any] | None) -> Profile | None:
    if not data:
        return None
    return Profile(
        id=data["id"],
        command=data["command"],
        args=tuple(data.get("args") or ()),
        env=dict(data.get("env") or {}),
        cwd=data.get("cwd"),
        mode=data.get("mode"),
        placement=dict(data.get("placement") or {}),
        name=data.get("name") or "",
        program=data.get("program") or "",
        model=data.get("model"),
        tools=tuple(data.get("tools") or ()),
        prompt=data.get("prompt") or "",
        prompt_method=data.get("prompt_method") or "first_prompt",
        runs=data.get("runs") or "sandbox",
        secrets=tuple(
            (str(s["env"]), str(s["provider"]), str(s["key"]))
            for s in data.get("secrets") or ()
        ),
        # Absent in a copy stored before own logins: no login is used.
        logins=tuple(
            (str(x["kind"]), str(x["env"]), str(x["provider"]), str(x["replaces"]))
            for x in data.get("logins") or ()
        ),
        builtin=bool(data.get("builtin", True)),
        version=int(data.get("version") or 0),
        # Absent in a copy stored before takeovers: no takeover.
        terminal=tuple(str(arg) for arg in data.get("terminal") or ()),
        terminal_env={
            str(k): str(v) for k, v in (data.get("terminal_env") or {}).items()
        },
        # Absent in a copy stored before the work tools: none.
        meta=dict(data.get("meta") or {}),
        task_meta=dict(data.get("task_meta") or {}),
        # Absent in a copy stored before efforts: none was asked for.
        effort=data.get("effort"),
        own_effort=data.get("own_effort"),
        program_name=data.get("program_name") or "",
        model_id=data.get("model_id"),
    )
