"""The work agents' tools (`runs.domain.agent_tools`) in the host: which tools an agent session gets, and one call of
a tool, run as the agent's account on behalf of its person.

**The gate.** A session is a coordinator's, a thread's or a Master's while one of the organisations composed here has
it live (`Coordinators.live_sessions`, `MasterAgent.sessions`). Only the call of the agent's own person reaches it:
`caller` is the call's subject (`call_subject()`), and an agent of another person, like a session that is none of
them, gets no tool and each call answers `NOT_ONE`. A tool of another group (a `master_*` tool from a coordinator's
session) answers the same. Before it asks the host, the work service checks the caller's own right on the agent
(`found`: `WorkService.agent_tools`, `agent_operation`).

**Who acts.** The call runs as the agent's account for its person (`AgentActing`: a coordinator's from its person's
consent, a thread's from its coordinator's, a Master's from its start), never as the caller: IAM checks the account's
narrow policy and the person's own rights on each read and write the operation makes. A coordinator's writes on the
board run on the domains in process, so they ask IAM first, in this call's context, as the person's own action is
asked (`CheckedTaskAgents`, and the proposals' `ActionRights`): a move, a create, a run start, a note or a link that
its person may not make is refused, saying which right. An agent that may no longer act
(its consent revoked, its person suspended) is refused, saying why. Each call of a tool that writes is recorded
(`work.agent_tool_called`) with the account, the person, the tool and the session.

**What the tools list.** A coordinator's main session gets every `coordinator_*` tool but those of a thread
(`follow`, `unfollow`, `wrap-up`); a thread's agent gets those, and not what a thread never does (`NOT_IN_THREAD`). A
Master gets every `master_*` tool. The domain refuses what a kind of coordinator does not do, saying why.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from naas_abi_core.engine.call_context import CallContext, use_call_context
from naas_abi_core.services.work.coordinators.domain.models import (
    CoordinatorError,
    CoordinatorKey,
    CoordinatorSession,
    Kind,
)
from naas_abi_core.services.work.coordinators.domain.ops import NOT_IN_THREAD
from naas_abi_core.services.work.host.agent_acting import CANT_ACT, CANT_MINT, _why
from naas_abi_core.services.work.host.organisation import OrganisationWork
from naas_abi_core.services.work.master.domain.models import (
    MasterError,
    MasterKind,
    MasterSession,
)
from naas_abi_core.services.work.runs.domain.agent_tools import (
    COORDINATOR,
    MASTER,
    TOOLS,
    AgentTool,
    group_tools,
)
from naas_abi_core.services.work.WorkPorts import WorkInvalid, WorkNotFound

log = logging.getLogger(__name__)

NOT_ONE = (
    "This agent session isn't a live coordinator's, thread's or Master's: the work tools answer their own agent "
    "sessions only, while they run."
)
# What only a thread's agent does.
THREAD_ONLY = frozenset({"follow", "unfollow", "wrap-up"})


@dataclass(frozen=True)
class SessionAgent:
    """The agent a live session is: its organisation, its group, its person, and its coordinator's or Master's
    session record."""

    organisation: OrganisationWork
    group: str
    person: str
    coordinator: CoordinatorSession | None = None
    master: MasterSession | None = None

    def offers(self, tool: AgentTool) -> bool:
        """Whether its tool list holds the tool."""
        if tool.group != self.group:
            return False
        if self.coordinator is None:
            return True
        if self.coordinator.thread_id is None:
            return tool.verb not in THREAD_ONLY
        return tool.verb not in NOT_IN_THREAD


def agent_of(
    organisations: Iterable[OrganisationWork], session_id: str
) -> SessionAgent | None:
    """The live coordinator, thread or Master whose agent session it is, in the organisations composed now."""
    for org in organisations:
        coordinator = org.coordinators.live_sessions().get(session_id)
        if coordinator is not None:
            return SessionAgent(
                org, COORDINATOR, coordinator.key.person, coordinator=coordinator
            )
        master = org.master_agent.sessions().get(session_id)
        if master is not None:
            return SessionAgent(org, MASTER, master.key.person, master=master)
    return None


@dataclass(frozen=True)
class AgentFound:
    """What the work service checks before a session's tools: the agent's organisation, its group and its person, and
    the coordinator that answers for it (its own; a coordinator's Master's, that coordinator), None for a person's own
    Master."""

    organisation: str
    group: str
    person: str
    coordinator: CoordinatorKey | None


def found(
    organisations: Iterable[OrganisationWork], session_id: str
) -> AgentFound | None:
    """The live agent whose session it is, as the work service checks it; None for any other session."""
    agent = agent_of(organisations, session_id)
    if agent is None:
        return None
    key: CoordinatorKey | None
    if agent.coordinator is not None:
        key = agent.coordinator.key
    elif agent.master is None:
        return None
    else:
        master = agent.master.key
        key = (
            None
            if master.kind is MasterKind.PERSON
            else CoordinatorKey(Kind(master.kind.value), master.id, master.person)
        )
    return AgentFound(agent.organisation.organisation, agent.group, agent.person, key)


def tools_of(
    organisations: Iterable[OrganisationWork], session_id: str, caller: str | None
) -> list[str]:
    """The names of the tools the session gets now: none for a session that is no live agent of the caller's."""
    found = agent_of(organisations, session_id)
    if found is None or caller is None or found.person != caller:
        return []
    return [tool.name for tool in group_tools(found.group) if found.offers(tool)]


async def call_tool(
    organisations: Iterable[OrganisationWork],
    session_id: str,
    name: str,
    arguments: Mapping[str, Any],
    caller: str | None,
) -> dict[str, Any]:
    """One call of a tool, as the agent's account for its person. Raises `WorkNotFound` (`NOT_ONE`) for a session that
    is no live agent of the caller's, or a tool of another group; `WorkInvalid` for a tool that does not exist, an
    agent that may no longer act, and every refusal of the domain (its message says why); IAM's
    `PermissionDeniedError` for a read or a write its account or its person may not make."""
    tool = TOOLS.get(name)
    if tool is None:
        raise WorkInvalid(f"No work tool {name!r}.")
    found = agent_of(organisations, session_id)
    if (
        found is None
        or caller is None
        or found.person != caller
        or tool.group != found.group
    ):
        raise WorkNotFound(NOT_ONE)
    org = found.organisation
    try:
        given = tool.arguments(arguments)
    except ValueError as wrong:
        raise WorkInvalid(f"{tool.name}: {wrong}") from None
    try:
        context = await _context(found)
    except CANT_MINT as refused:
        raise WorkInvalid(CANT_ACT.format(why=_why(refused))) from None
    with use_call_context(context):
        try:
            if found.coordinator is not None:
                result = await org.ops.handle(session_id, tool.verb, given)
            else:
                result = await org.master.handle(session_id, tool.verb, given)
        except (CoordinatorError, MasterError) as refused:
            raise WorkInvalid(str(refused) or type(refused).__name__) from None
    if not tool.reads:
        org.acting.record(
            "agent_tool_called",
            context,
            tool=tool.name,
            session_id=session_id,
            coordinator=str(found.coordinator.key) if found.coordinator else None,
            thread=found.coordinator.thread_id if found.coordinator else None,
            master=str(found.master.key) if found.master else None,
        )
    return result


async def _context(found: SessionAgent) -> CallContext:
    acting = found.organisation.acting
    if found.coordinator is not None:
        session = found.coordinator
        if session.thread_id is None:
            return await acting.coordinator(session.key)
        return await acting.thread(session.key, session.thread_id)
    assert found.master is not None
    master = found.master
    by = master.by.id if master.by is not None else None
    return await acting.master(master.key, by, False)
