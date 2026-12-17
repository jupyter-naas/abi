"""OrchestrationsAgent tools for Nexus Orchestrations (the modules' jobs, workflows and
pipelines in a workspace).

Every tool calls the route of ``/api/workspaces/{workspace_id}/orchestrations`` it
stands for (``orchestrations__primary_adapter__FastAPI``), as the signed-in user, in
the turn's workspace, over the same ``OrchestrationsService``: the access rules are the
routes' own, not a copy of them (ADR ``20261130_workspace_orchestrations``):

- the workspace's users reach them (``nexus:GetWorkspace``, the router's guard, asked
  here first);
- an orchestration's start action (``RunJob``, ``RunWorkflow``, ``RunPipeline``) lists
  it, starts it and shows the status of every run of it; its every-run action
  (``ReadJobRuns``, ``ReadAll*Runs``) reads its runs whole; a run the caller started
  here is theirs to read whole; anyone else reads a run ``restricted``;
- cancelling needs the start action and a run read whole; pausing a schedule is a
  platform admin's.

A refusal comes back as ``{"error": ..., "status": ...}`` with the route's reason. The
service runs on the tool's own DB session (tools run on another event loop than the
API, so they must not use its pool).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

from langchain_core.tools import BaseTool, tool
from naas_abi_core.services.agent.confirmation import needs_confirmation

from naas_abi.agents.feature.runtime import (
    clip,
    guarded,
    matches,
    require_action,
    run_db,
    tool_context,
)

_FEATURE = "Orchestrations"
TYPES = ("job", "workflow", "pipeline")
_MAX_RUNS = 100
_MAX_LOG_LINES = 50
_MAX_TEXT = 2000
# What a call through the chat says of how the user signed in (the routes audit a
# personal API key's calls as such; a chat turn is the user's session).
_CHAT_REQUEST = SimpleNamespace(state=SimpleNamespace())


# ---------------------------------------------------------------------------
# The routes, as the caller
# ---------------------------------------------------------------------------


def _routes() -> Any:
    from naas_abi.apps.nexus.apps.api.app.services.orchestrations.adapters.primary import (
        orchestrations__primary_adapter__FastAPI as routes,
    )

    return routes


def _shared_session(db: Any) -> Callable[[], Any]:
    """A session factory that hands out the tool's one session (left open)."""

    @asynccontextmanager
    async def factory() -> Any:
        yield db

    return factory


def _service(db: Any) -> Any:
    """The orchestrations service on the tool's session: its run owners there, its
    audit on the session's engine."""
    from naas_abi.apps.nexus.apps.api.app.services.orchestrations.factory import (
        build_orchestrations_service,
    )

    return build_orchestrations_service(lambda: db.bind, _shared_session(db))


def _caller(user_id: str) -> Any:
    from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__schemas import (
        User,
    )

    return User.model_construct(id=user_id)


def _refusal(exc: Exception) -> dict[str, Any] | None:
    """A route's refusal (403, 404, 409, 422, 503) as the model reads it."""
    from fastapi import HTTPException

    if not isinstance(exc, HTTPException):
        return None
    detail = exc.detail
    if isinstance(detail, dict):
        out: dict[str, Any] = {
            "error": str(detail.get("reason") or detail),
            "status": exc.status_code,
        }
        if detail.get("errors"):
            out["errors"] = detail["errors"]
        return out
    return {"error": str(detail), "status": exc.status_code}


class _Unknown(Exception):
    """The model named something the caller does not see."""


Op = Callable[[Any, Any, str], Awaitable[Any]]


def _execute(op: Op) -> Any:
    """Run ``op(service, user, workspace_id)`` for this turn's user in this turn's
    workspace, once they may reach it (the router's ``GetWorkspace``)."""
    ctx = tool_context()
    if isinstance(ctx, dict):
        return ctx
    user_id, workspace_id = ctx

    async def _run(db: Any) -> Any:
        denied = await require_action(user_id, workspace_id, "GetWorkspace", id=())
        if denied is not None:
            return denied
        try:
            return await op(_service(db), _caller(user_id), workspace_id)
        except _Unknown as exc:
            return {"error": str(exc)}
        except Exception as exc:
            known = _refusal(exc)
            if known is None:
                raise
            return known

    return run_db(_run)


def _call(op: Op) -> Any:
    return guarded(_FEATURE, lambda: _execute(op))


# ---------------------------------------------------------------------------
# Lookups and rows
# ---------------------------------------------------------------------------


async def _overview(service: Any, user: Any, workspace_id: str) -> dict[str, Any]:
    return await _routes().overview(workspace_id, user=user, service=service)


def _pick(jobs: list[dict[str, Any]], wanted: str) -> dict[str, Any]:
    """One orchestration of those the caller sees, by key (``module/name``) or name."""
    needle = (wanted or "").strip().lower()
    if not needle:
        raise _Unknown("Name the orchestration (see list_orchestrations).")
    exact = [j for j in jobs if needle in (j["key"].lower(), j["name"].lower())]
    found = exact or [j for j in jobs if needle in j["key"].lower()]
    if len(found) == 1:
        return found[0]
    if found:
        keys = ", ".join(sorted(j["key"] for j in found))
        raise _Unknown(f"{wanted!r} names several orchestrations: {keys}.")
    raise _Unknown(
        f"No orchestration {wanted!r} that you may see in this workspace. "
        "See list_orchestrations."
    )


def _run_ref(run: str, module_id: str = "") -> tuple[str, str]:
    """``(module_id, run_id)`` from a run key (``<module>/<run id>``) or a run id and
    its module."""
    text = (run or "").strip()
    if module_id.strip():
        return module_id.strip(), text
    module, separator, run_id = text.partition("/")
    if not separator or not module or not run_id:
        raise _Unknown(
            f"{run!r} is not a run key: pass '<module>/<run id>' as list_orchestration_runs "
            "shows it in `key`."
        )
    return module, run_id


def _run_row(run: dict[str, Any] | None) -> dict[str, Any] | None:
    """A run summary, without the empty fields a restricted reader gets."""
    if not run:
        return None
    row = {
        "key": run.get("key"),
        "orchestration": f"{run.get('module_id')}/{run.get('job')}",
        "status": run.get("status"),
        "trigger": (run.get("trigger") or {}).get("kind"),
        "attempt": run.get("attempt"),
        "started_at": run.get("started_at"),
        "finished_at": run.get("finished_at"),
        "duration_ms": run.get("duration_ms"),
    }
    for field in ("error", "skip_reason"):
        if run.get(field):
            row[field] = clip(run[field], 500)
    return row


def _step_row(step: dict[str, Any]) -> dict[str, Any]:
    """A workflow step; a call step names the child run it started (its ``key``)."""
    row: dict[str, Any] = {
        "key": step.get("key"),
        "kind": step.get("kind"),
        "status": step.get("status"),
        "duration_ms": step.get("duration_ms"),
    }
    if step.get("error"):
        row["error"] = clip(step["error"], 500)
    if isinstance(step.get("child"), dict):
        row["child_run"] = step["child"].get("key")
    return row


def _orchestration_row(job: dict[str, Any]) -> dict[str, Any]:
    return {
        "key": job["key"],
        "type": job.get("type"),
        "description": clip(job.get("description"), 300),
        "schedules": [
            t.get("summary") or t.get("spec") for t in job.get("triggers") or ()
        ],
        "next_at": job.get("next_at"),
        "paused": job.get("paused"),
        "running": job.get("running"),
        "queued": job.get("queued"),
        "last_run": _run_row(job.get("last_run")),
        "can_run": job.get("can_run"),
        "can_read_runs": job.get("can_read_runs"),
        "can_pause": job.get("can_pause"),
    }


def _unavailable(found: dict[str, Any]) -> dict[str, str]:
    return {
        name: source.get("reason") or "unavailable"
        for name, source in (found.get("sources") or {}).items()
        if not source.get("available")
    }


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------


def _input_line(payload: dict[str, Any]) -> str:
    """The run's input as the confirmation shows it: JSON, cut to a line."""
    import json

    text = json.dumps(payload, default=str, sort_keys=True)
    return text if len(text) <= 300 else f"{text[:300]}…"


def orchestrations_tools() -> list[BaseTool]:
    @tool
    def list_orchestrations(query: str = "", type: str = "") -> Any:
        """The orchestrations (module jobs, workflows, pipelines) you may see in this
        workspace. Filter by query (key, description) or type: job, workflow or
        pipeline. Each row: key (<module>/<name>), type, schedules, next_at, paused,
        running, last_run, and what you may do: can_run (start it, see its runs'
        status), can_read_runs (read every run whole), can_pause (platform admins)."""
        wanted = (type or "").strip().lower()
        if wanted and wanted not in TYPES:
            return {"error": f"Unknown type {type!r}. Use one of: {', '.join(TYPES)}."}

        async def op(service: Any, user: Any, workspace_id: str) -> Any:
            found = await _overview(service, user, workspace_id)
            rows = [
                _orchestration_row(job)
                for job in found["jobs"]
                if (not wanted or job.get("type") == wanted)
                and matches(query, job["key"], job.get("description"))
            ]
            out: dict[str, Any] = {"count": len(rows), "orchestrations": rows}
            unavailable = _unavailable(found)
            if unavailable:
                out["unavailable_sources"] = unavailable
            return out

        return _call(op)

    @tool
    def get_orchestration(orchestration: str) -> Any:
        """One orchestration, by key (<module>/<name>) or name: its description,
        schedules (cron, every, event) with their next time, input and output schema
        (a workflow's), limits (attempts, timeout, concurrency), its recent runs, and
        what you may do with it."""

        async def op(service: Any, user: Any, workspace_id: str) -> Any:
            job = _pick(
                (await _overview(service, user, workspace_id))["jobs"], orchestration
            )
            return {
                **_orchestration_row(job),
                "description": clip(job.get("description"), _MAX_TEXT),
                "schedules": [
                    {
                        "kind": t.get("kind"),
                        "spec": t.get("spec"),
                        "time_zone": t.get("time_zone"),
                        "summary": t.get("summary"),
                        "next_at": t.get("next_at"),
                    }
                    for t in job.get("triggers") or ()
                ],
                "input_schema": job.get("input_schema"),
                "output_schema": job.get("output_schema"),
                "location": job.get("location"),
                "max_attempts": job.get("max_attempts"),
                "timeout_seconds": job.get("timeout_seconds"),
                "max_concurrency": job.get("max_concurrency"),
                "in_flight": job.get("in_flight"),
                "recent_runs": [_run_row(r) for r in job.get("recent") or ()],
                "last_skipped": _run_row(job.get("last_skipped")),
            }

        return _call(op)

    @tool
    def list_orchestration_runs(
        orchestration: str = "",
        status: str = "",
        trigger: str = "",
        limit: int = 20,
        include_skipped: bool = False,
    ) -> Any:
        """Runs of the orchestrations you may see here, newest first. Narrow to one
        orchestration (key or name), status (comma-separated: QUEUED, RUNNING,
        SUCCEEDED, FAILED, TIMED_OUT, CANCELLED, SKIPPED) or trigger (schedule, manual,
        event). Errors show only where you read the runs whole. `key` opens a run in
        get_orchestration_run. `next` is set when older runs remain."""
        size = max(1, min(int(limit or 20), _MAX_RUNS))

        async def op(service: Any, user: Any, workspace_id: str) -> Any:
            module = job = None
            if orchestration.strip():
                jobs = (await _overview(service, user, workspace_id))["jobs"]
                picked = _pick(jobs, orchestration)
                module, job = picked["module_id"], picked["name"]
            page = await _routes().runs(
                workspace_id,
                module=module,
                job=job,
                status=status.strip() or None,
                trigger=trigger.strip() or None,
                before=None,
                limit=size,
                include_skipped=include_skipped,
                user=user,
                service=service,
            )
            runs = [_run_row(r) for r in page["runs"]]
            return {"count": len(runs), "runs": runs, "next": page["next"]}

        return _call(op)

    @tool
    def list_orchestration_failures(since: str = "") -> Any:
        """Runs of the orchestrations you may see here that failed or timed out since
        `since` (ISO time; default: the last day). The workspace's failures badge."""

        async def op(service: Any, user: Any, workspace_id: str) -> Any:
            found = await _routes().failures(
                workspace_id, since=since.strip() or None, user=user, service=service
            )
            return {
                "since": found["since"],
                "count": found["count"],
                "more": found["more"],
                "runs": [_run_row(r) for r in found["runs"]],
            }

        return _call(op)

    @tool
    def get_orchestration_run(run: str, module_id: str = "") -> Any:
        """One run, by key (<module>/<run id>, as the run lists show it). Whole (input,
        result, logs, error, a workflow's steps) when you started it here or read every
        run of its orchestration; else `restricted`: its status and times alone."""

        async def op(service: Any, user: Any, workspace_id: str) -> Any:
            module, run_id = _run_ref(run, module_id)
            detail = await _routes().run(
                workspace_id, module, run_id, user=user, service=service
            )
            logs = list(detail.get("logs") or ())
            out = {
                **(_run_row(detail) or {}),
                "restricted": bool(detail.get("restricted")),
                "input": detail.get("payload"),
                "result": detail.get("result"),
                "logs": [clip(line, 500) for line in logs[-_MAX_LOG_LINES:]],
                "logs_truncated": len(logs) > _MAX_LOG_LINES,
            }
            workflow = detail.get("workflow")
            if isinstance(workflow, dict):
                out["steps"] = [_step_row(s) for s in workflow.get("steps") or ()]
            return out

        return _call(op)

    # Starting, cancelling and pausing change what runs (#908, C3): a turn that read
    # untrusted content waits for the user.
    @tool
    @needs_confirmation(
        lambda orchestration, payload: (
            f"Start the orchestration {orchestration} now"
            + (f" with the input {_input_line(payload)}" if payload else "")
        )
    )
    def run_orchestration(
        orchestration: str, payload: dict[str, Any] | None = None
    ) -> Any:
        """Start a run now ("Run now"), by key (<module>/<name>) or name. `payload` is
        the run's input: a workflow's is checked against its input schema (see
        get_orchestration). Needs its start action (can_run). The run is recorded as
        yours, so you read it whole. Returns its run key."""

        async def op(service: Any, user: Any, workspace_id: str) -> Any:
            from naas_abi.apps.nexus.apps.api.app.services.sysadmin.adapters.primary.sysadmin__primary_adapter__jobs import (
                TriggerRequest,
            )

            picked = _pick(
                (await _overview(service, user, workspace_id))["jobs"], orchestration
            )
            started = await _routes().trigger(
                workspace_id,
                picked["module_id"],
                picked["name"],
                request=_CHAT_REQUEST,
                body=TriggerRequest(payload=payload or {}),
                user=user,
                service=service,
            )
            return {"started": picked["key"], "run": started["key"]}

        return _call(op)

    @tool
    @needs_confirmation(lambda run, module_id: f"Cancel the orchestration run {run}")
    def cancel_orchestration_run(run: str, module_id: str = "") -> Any:
        """Cancel a queued or running run, by key (<module>/<run id>). Needs the start
        action of its orchestration, and the run must be yours or one you read whole
        here."""

        async def op(service: Any, user: Any, workspace_id: str) -> Any:
            module, run_id = _run_ref(run, module_id)
            await _routes().cancel(
                workspace_id,
                module,
                run_id,
                request=_CHAT_REQUEST,
                user=user,
                service=service,
            )
            return {"cancelled": f"{module}/{run_id}"}

        return _call(op)

    @tool
    @needs_confirmation(
        lambda orchestration, paused: (
            f"{'Pause' if paused else 'Resume'} the schedules of {orchestration}"
        )
    )
    def pause_orchestration(orchestration: str, paused: bool = True) -> Any:
        """Pause (paused=True) or resume (paused=False) an orchestration's schedules.
        A schedule runs for the whole platform: platform admins alone may (can_pause)."""

        async def op(service: Any, user: Any, workspace_id: str) -> Any:
            from naas_abi.apps.nexus.apps.api.app.services.sysadmin.adapters.primary.sysadmin__primary_adapter__jobs import (
                PauseRequest,
            )

            picked = _pick(
                (await _overview(service, user, workspace_id))["jobs"], orchestration
            )
            done = await _routes().pause(
                workspace_id,
                picked["module_id"],
                picked["name"],
                body=PauseRequest(paused=paused),
                request=_CHAT_REQUEST,
                user=user,
                service=service,
            )
            return {"orchestration": picked["key"], "paused": done["paused"]}

        return _call(op)

    return [
        list_orchestrations,
        get_orchestration,
        list_orchestration_runs,
        list_orchestration_failures,
        get_orchestration_run,
        run_orchestration,
        cancel_orchestration_run,
        pause_orchestration,
    ]
