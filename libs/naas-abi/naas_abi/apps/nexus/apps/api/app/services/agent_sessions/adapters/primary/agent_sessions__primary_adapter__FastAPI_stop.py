"""The stop of all agents, and the live agents of a workspace, over HTTP, under
``/api/agent-sessions``.

* ``GET /agents-stop``: whether all agents are stopped: ``{stopped, by, by_name,
  at, reason, ended}``. ``PUT /agents-stop`` (``{"stopped": bool, "reason":
  str}``): stop them all (each live agent ends before the answer; ``ended``: how
  many), or let people start agents again. A platform administrator's
  (``agent_session:GetAgentsStop``, ``agent_session:StopAllAgents``).
* ``GET /live?workspace_id=``: the sessions of every person in the workspace that
  run an agent now: who, which profile, its state, the task it was started for, and
  since when. Never its title, nor anything it said.
  ``POST /live/{session_id}/stop?workspace_id=``: end its agent, a terminal too. A
  workspace administrator's (``agent_session:EndSessions``): the list of anyone else
  is empty, and the stop of a session they may not end is a 404. The session stays
  ``stopped``: its owner may start it again.

**These do not depend on the feature ``agent_session``**: an administrator who
withdrew it must still see and end what runs. An engine with no service is a 404,
as elsewhere. A call in a view (``view_as``) is refused: the view reads as another
person, and stops nothing in their name.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.concurrency import run_in_threadpool
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import get_current_user_required
from naas_abi.apps.nexus.apps.api.app.services.agent_sessions.adapters.primary.agent_sessions__primary_adapter__FastAPI import (  # noqa: E501
    _call,
    _not_found,
    _service,
)
from naas_abi.apps.nexus.apps.api.app.services.coding_environment.adapters.primary.coding_environment__primary_adapter__guard import (  # noqa: E501
    KernelRoute,
)
from naas_abi.apps.nexus.apps.api.app.services.iam import authz, runtime
from naas_abi.apps.nexus.apps.api.app.services.iam.guards import declares
from naas_abi.apps.nexus.apps.api.app.services.view_as.active import viewing
from naas_abi_core.engine.call_context import (
    as_service_account,
    current_call_context,
    use_call_context,
)
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    AgentSessions,
    AgentsStop,
    Session,
)
from pydantic import BaseModel, ConfigDict, Field

MAX_REASON = 500


def _no_view() -> None:
    if viewing():
        raise HTTPException(status_code=403, detail="You do not have permission to do this")


router = APIRouter(
    dependencies=[Depends(get_current_user_required), Depends(_no_view)],
    route_class=KernelRoute,
)

WorkspaceId = Query(min_length=1, max_length=256)


class AgentsStopRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    stopped: bool
    reason: str = Field(default="", max_length=MAX_REASON)


async def _names(people: set[str]) -> dict[str, str]:
    """The names of these people, as IAM has them: by their principal id, or by the
    Nexus id of a user of the old login. One that is not read is left out: the page
    shows the id."""

    def read() -> dict[str, str]:
        found: dict[str, str] = {}
        iam = runtime.iam()
        with as_service_account("engine"):
            for person in people:
                try:
                    record = iam.resolve_user(person) or iam.get_principal(person)
                    name = record.display_name
                except Exception:  # noqa: BLE001 - a name is only a help
                    continue
                if name:
                    found[person] = name
        return found

    return await run_in_threadpool(read) if people else {}


async def _stop_json(stop: AgentsStop) -> dict[str, Any]:
    names = await _names({stop.by} if stop.by else set())
    return {
        "stopped": stop.stopped,
        "by": stop.by,
        "by_name": names.get(stop.by or ""),
        "at": stop.at.isoformat() if stop.at is not None else None,
        "reason": stop.reason,
        "ended": stop.ended,
    }


def _live_json(session: Session, names: dict[str, str]) -> dict[str, Any]:
    started_for = session.started_for
    return {
        "id": session.id,
        "owner": session.owner,
        "owner_name": names.get(session.owner),
        "workspace_id": session.workspace_id,
        "profile_id": session.profile_id,
        "state": session.state.value,
        "created_at": session.created_at.isoformat(),
        "last_activity_at": session.last_activity_at.isoformat(),
        "task_id": started_for.task_id if started_for is not None else None,
    }


async def _in_workspace(workspace_id: str, call: Any) -> Any:
    """The call in the container of the workspace, as a start's."""
    container = await authz.AUTHZ.container_of(workspace_id)
    if container is None:
        raise _not_found()

    def run() -> Any:
        with use_call_context(replace(current_call_context(), container=container)):
            return call()

    return await _call(run)


@router.get("/agents-stop", dependencies=[declares("agent_session:GetAgentsStop")])
async def get_agents_stop(service: AgentSessions = Depends(_service)) -> dict[str, Any]:
    return await _stop_json(await _call(service.agents_stop))


@router.put("/agents-stop", dependencies=[declares("agent_session:StopAllAgents")])
async def put_agents_stop(
    body: AgentsStopRequest, service: AgentSessions = Depends(_service)
) -> dict[str, Any]:
    """Stop all agents, or let people start agents again. Either one again changes
    nothing that is not so already."""
    change = service.stop_all_agents if body.stopped else service.allow_agents_again
    return await _stop_json(await _call(change, body.reason))


@router.get("/live", dependencies=[declares("agent_session:EndSessions")])
async def list_live(
    workspace_id: str = WorkspaceId, service: AgentSessions = Depends(_service)
) -> dict[str, Any]:
    sessions = await _in_workspace(
        workspace_id, lambda: service.list_live(workspace_id=workspace_id)
    )
    names = await _names({session.owner for session in sessions})
    return {"items": [_live_json(session, names) for session in sessions]}


@router.post("/live/{session_id}/stop", dependencies=[declares("agent_session:EndSessions")])
async def stop_live(
    session_id: str,
    workspace_id: str = WorkspaceId,
    service: AgentSessions = Depends(_service),
) -> dict[str, Any]:
    """Only a session that the caller's list of this workspace names."""

    def stop() -> Session | None:
        listed = service.list_live(workspace_id=workspace_id)
        if all(session.id != session_id for session in listed):
            return None
        return service.stop(session_id)

    session = await _in_workspace(workspace_id, stop)
    if session is None:
        raise _not_found()
    return _live_json(session, await _names({session.owner}))
