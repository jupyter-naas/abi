"""The session key of an agent's ABI tools (MCP).

A running agent calls ABI's tools (``list_agents``, ``ask_agent``, ``ask``, a
work agent the tools of its group, ``coordinator`` or ``master``, and the agent
of a session in a ``work:project`` the Work tools on its own task,
``WORK_TOOLS``) on ABI's MCP route with a **session key**: a personal key of the session's
owner (audience ``abi:delegated:agent-session``), bound to the session by its
``resource`` and narrowed by its ``abi_scope`` to the session's workspace (also
for a session in a project of that workspace) and to what the profile's tools
need. The runner mints a key at each start of the agent, renews it at half its
life, and revokes it when the agent stops. The session records the key's id and
the reference its ``resource`` binds, never its value; the MCP route takes only
the session's current key.
"""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from naas_abi_core.services.agent_session.AgentSessionPorts import (
    McpKeyRef,
    Profile,
    Session,
)
from naas_abi_core.services.iam.names import (
    PLATFORM,
    ancestors,
    anywhere,
    below,
    encode_segment,
    parse_container,
    resource_name,
)

# The tools a profile may give its agent (``ProfilePorts.TOOLS``).
LIST_AGENTS, ASK_AGENT, ASK = "list_agents", "ask_agent", "ask"
# The tool groups of the work agents: the work service's tools of a
# coordinator's (a thread's too) or a Master's session. The work service
# answers a session's owner only, for a live agent session of the group, once
# the owner's call holds ``WORK_ACTIONS`` on that coordinator or Master
# (``work_resources``), and runs each call as the agent's account.
COORDINATOR, MASTER = "coordinator", "master"
WORK_ACTIONS = ("work:GetCoordinator", "work:TalkToCoordinator")
# The Work tools of a session in a ``work:project`` (a run's agent), in
# addition to its profile's tools, also with a profile with no tools
# (``session_tools``): the operations on the task linked to the session
# (``WorkService.agent_task``). MCP names: a model API refuses a dot, so the
# operation ``task.move`` is the tool ``task_move`` of the server ``abi``.
WORK_TOOLS = (
    "task_show",
    "task_note",
    "task_move",
    "task_approve",
    "task_describe",
    "task_summary",
    "task_family",
    "task_files",
    "task_attach",
    "task_new",
    "task_subtask",
    "task_split",
    "task_workflow",
)
# What the work service checks, as the session's owner, before a Work tool:
# on the session's project and below it (its tasks, and a new task there).
TASK_ACTIONS = (
    "work:GetTask",
    "work:AddNote",
    "work:UpdateTask",
    "work:MoveTask",
    "work:AddFile",
    "work:CreateTask",
)
# What a Work tool does on the session itself: ``task_files`` puts the task's
# files into its sandbox, ``task_attach`` reads a file from it.
SESSION_FILE_ACTIONS = ("agent_session:AddFile", "agent_session:ReadFile")
# The name of ABI's MCP server in ``session/new`` and ``session/load``.
MCP_SERVER_NAME = "abi"
# A key's ``resource``: ``agent_session/<session id>/<reference>``. The
# reference is new at each mint, so a replaced key names another one.
RESOURCE_PREFIX = "agent_session/"
_PART = r"[A-Za-z0-9_-]{1,128}"
_RESOURCE = re.compile(rf"agent_session/({_PART})/({_PART})")
# What the MCP route does on the bound session (``iam_catalog``).
SESSION_ACTIONS = (
    "agent_session:GetSession",
    "agent_session:ReadEvents",
    "agent_session:AskUser",
)
# The route's check of the workspace's feature switch (Nexus's names).
USE_FEATURE = "nexus:UseFeature"
FEATURE = "agent_session"
# The work service's check of the workspace's ``work`` feature, before a Work tool.
WORK_FEATURE = "work"
_WORKSPACE_STEP = ("nexus", "workspace")
_PROJECT_STEP = ("work", "project")


def mcp_resource(session_id: str, ref: str) -> str:
    """What a session key is bound to."""
    resource = f"{RESOURCE_PREFIX}{session_id}/{ref}"
    if _RESOURCE.fullmatch(resource) is None:
        raise ValueError("A session id and a key reference are plain ids")
    return resource


def parse_mcp_resource(resource: str | None) -> tuple[str, str] | None:
    """``(session id, reference)`` of a key's ``resource``, or None."""
    if not resource:
        return None
    match = _RESOURCE.fullmatch(resource)
    return (match.group(1), match.group(2)) if match else None


def session_resource_name(session: Session) -> str:
    """The IAM name of the session (placed in the container of its start)."""
    return resource_name(
        "agent_session",
        "session",
        [session.owner, session.id],
        kind="path",
        container=session.container or PLATFORM,
    )


def workspace_of(container: str | None) -> str | None:
    """The workspace container that is ``container`` or holds it, the nearest
    one (``.../nexus:workspace/W/work:project/P`` is in workspace ``W``). None
    for a container in no workspace (the platform, an organization) and for a
    name that does not parse."""
    return _nearest(container, _WORKSPACE_STEP)


def project_of(container: str | None) -> str | None:
    """The ``work:project`` container that is ``container`` or holds it, the
    nearest one: where the work service starts the session of a run. None for a
    container in no project and for a name that does not parse."""
    return _nearest(container, _PROJECT_STEP)


def _nearest(container: str | None, step: tuple[str, str]) -> str | None:
    if not container or container == PLATFORM:
        return None
    try:
        path = [container, *ancestors(container)]
        for name in path:
            if name == PLATFORM:
                break
            last = parse_container(name)[-1]
            if (last.service, last.type) == step:
                return name
    except ValueError:
        return None
    return None


def feature_switch(workspace: str, feature: str = FEATURE) -> str:
    """The IAM name of a workspace's feature switch (``agent_session`` unless
    named), as Nexus writes it: ``<workspace>/nexus:feature/agent_session``."""
    return resource_name("nexus", "feature", feature, container=workspace)


def session_tools(session: Session, profile: Profile | None) -> tuple[str, ...]:
    """The ABI tools of a session's agent: its profile's, and ``WORK_TOOLS``
    for a session in a ``work:project``, also with a profile with no tools. A
    work agent (a profile with the ``coordinator`` or ``master`` group) has the
    tools of its group only: it has no task of its own."""
    tools = tuple(profile.tools) if profile is not None else ()
    if project_of(session.container) is None or any(
        group in tools for group in (COORDINATOR, MASTER)
    ):
        return tools
    return (*tools, *(tool for tool in WORK_TOOLS if tool not in tools))


def mcp_scope(session: Session, tools: Sequence[str]) -> tuple[dict[str, Any], ...]:
    """The ``abi_scope`` of a session key:

    * the session itself (read it, follow its events, ask its user), named in
      its own container;
    * with ``list_agents`` or ``ask_agent``, what an agent of the session's
      workspace may do there, and the platform's models and agents;
    * with ``coordinator`` or ``master``, ``WORK_ACTIONS`` on the owner's
      own coordinators and Masters (``work_resources``), which the work
      service checks before a tool of the group;
    * the check of the ``agent_session`` feature switch of the session's
      workspace (``nexus:UseFeature`` on it only), which the MCP route makes
      for every request, whatever the tools;
    * with ``WORK_TOOLS``, for a session in a ``work:project``: ``TASK_ACTIONS``
      on the project and below it, which the work service checks as the owner
      before a Work tool; the check of the workspace's ``work`` feature switch
      (``nexus:UseFeature`` on it only); and ``SESSION_FILE_ACTIONS`` on the
      session itself (the task's files into its sandbox, a file from it).

    The session's workspace is its container, or the workspace that holds it:
    a session that the work service starts in a project
    (``.../nexus:workspace/W/work:project/P``) reaches what a session started
    in ``W`` reaches. A session in no workspace keeps its own container (and
    gets no feature statement). The user's own policy
    still decides: a scope only narrows."""
    statements: list[dict[str, Any]] = [
        {
            "effect": "Allow",
            "actions": list(SESSION_ACTIONS),
            "resources": [session_resource_name(session)],
        }
    ]
    container = session.container
    workspace = workspace_of(container)
    if LIST_AGENTS in tools or ASK_AGENT in tools:
        resources = [f"{PLATFORM}model_registry:*", f"{PLATFORM}discovery:*"]
        reach = workspace or container
        if reach and reach != PLATFORM:
            resources[:0] = [reach, below(reach)]
        statements.append({"effect": "Allow", "actions": ["*"], "resources": resources})
    groups = [group for group in (COORDINATOR, MASTER) if group in tools]
    if groups:
        statements.append(
            {
                "effect": "Allow",
                "actions": list(WORK_ACTIONS),
                "resources": work_resources(session.owner, groups),
            }
        )
    project = project_of(container)
    work = project is not None and any(tool in tools for tool in WORK_TOOLS)
    if work and project is not None:
        statements.append(
            {
                "effect": "Allow",
                "actions": list(TASK_ACTIONS),
                "resources": [project, below(project)],
            }
        )
        statements.append(
            {
                "effect": "Allow",
                "actions": list(SESSION_FILE_ACTIONS),
                "resources": [session_resource_name(session)],
            }
        )
    if workspace is not None:
        switches = [feature_switch(workspace)]
        if work:
            switches.append(feature_switch(workspace, WORK_FEATURE))
        statements.append(
            {"effect": "Allow", "actions": [USE_FEATURE], "resources": switches}
        )
    return tuple(statements)


def work_resources(owner: str, groups: Sequence[str]) -> list[str]:
    """The work service's names of ``owner``'s own coordinators (in any
    place: ``.../work:coordinator/<owner>/<kind>:<id>``) and, for ``master``,
    of their own Master too (``.../work:master/<owner>``). A coordinator's
    Master answers for its coordinator, so both groups get the coordinators."""
    person = encode_segment(owner)
    resources = anywhere(f"work:coordinator/{person}/*")
    if MASTER in groups:
        resources += anywhere(f"work:master/{person}")
    return resources


@dataclass(frozen=True)
class McpKey:
    """A minted session key. ``value`` is given once, to ``CredentialDelivery``:
    never in a ``repr``, a log, an event or a stored document."""

    key_id: str
    ref: str
    expires_at: datetime
    value: str = field(repr=False)

    @property
    def record(self) -> McpKeyRef:
        return McpKeyRef(key_id=self.key_id, ref=self.ref, expires_at=self.expires_at)


class McpSessionKey(ABC):
    """Mint and revoke the session keys of agents (the session's owner's)."""

    @abstractmethod
    def mint(
        self,
        session: Session,
        *,
        ref: str,
        tools: Sequence[str],
        expires_at: datetime,
    ) -> McpKey:
        """A new key of ``session.owner``, bound to ``mcp_resource(session.id,
        ref)`` and narrowed by ``mcp_scope(session, tools)``."""

    @abstractmethod
    def revoke(self, session: Session, key_id: str) -> None:
        """The key stops working. Can be done again; a key that is gone is no
        error."""


__all__ = [
    "ASK",
    "ASK_AGENT",
    "COORDINATOR",
    "LIST_AGENTS",
    "MASTER",
    "MCP_SERVER_NAME",
    "SESSION_FILE_ACTIONS",
    "TASK_ACTIONS",
    "WORK_ACTIONS",
    "WORK_TOOLS",
    "McpKey",
    "McpSessionKey",
    "feature_switch",
    "mcp_resource",
    "mcp_scope",
    "parse_mcp_resource",
    "project_of",
    "session_resource_name",
    "session_tools",
    "work_resources",
    "workspace_of",
]
