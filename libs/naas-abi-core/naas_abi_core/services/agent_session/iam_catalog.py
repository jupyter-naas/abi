"""The ``agent_session`` action catalog.

A session is personal: ``session/<owner principal id>/<session id>``, placed in
the container of the start call. The owner is the call's, never a request
field. Only the owner acts on a session; a platform admin lists every session
(``ListAllSessions``) and reads them, read only.

A machine is personal too: ``machine/<owner principal id>/<machine id>``, an
enrolled laptop or devbox, at the platform (it is no workspace's). Every user
reaches their own machines through ``builtin.self`` (``MACHINE_SELF_ACTIONS``,
``roles.PLATFORM_TYPES``); a platform admin lists every machine
(``ListAllMachines``) and removes one. ``EnrolMachine`` makes an enrol code for
the caller's next machine; the code itself enrols it (``enrol_machine``, first
party callers only).

A profile is placed, with an opaque id, in a workspace (or a project): how a
session starts one agent. Every profile, built-in or of the workspace, is
named in the container of the call, ``<container>/agent_session:profile/<id>``.
``UseProfile`` (write, a Member's) lets a caller start it; ``StartSession``
checks it too. A Workspace Admin creates, updates and deletes the workspace's
own profiles.

A login is personal too: ``login/<owner principal id>/<login id>``, one
person's own credential for one agent kind (a Claude subscription token), at
the platform. Every user reaches their own logins through ``builtin.self``
(``LOGIN_SELF_ACTIONS``); the service also refuses anyone but the owner, so a
platform admin sees no one else's login. No action gives the token:
``CreateLogin`` and the token's replacement (``UpdateLogin``) are in process
only (no subject carries a token).

``AskUser`` (write, in process only) is a question of a session's agent to its
owner, through ABI's MCP tool ``ask``: the MCP route calls it with the
session's key.

``TakeOver`` (write) is the terminal takeover: the owner takes the agent over in
its own TUI, gives it back, and attaches a browser tab to the TUI's terminal.
``ListAllSessions`` gives no terminal: an admin reads a session, never its TUI.

``StopAllAgents`` (admin, on ``agent_session:service/-`` at the platform) stops
every live agent and lets none start until it is used again to allow them; no
role of a workspace or an organisation reaches it: a platform admin holds it.
``GetAgentsStop`` (read, same resource) tells whether they are stopped.

``EndSessions`` (admin) is on ``<container>/agent_session:live_sessions/-``, not
on a session: a session is its owner's, and a Workspace Admin never reads one of
another person or writes in it. With it, the admin lists the live sessions of the
container (whose, which profile, the state, never a title or a content), and
cancels, stops or closes one (the subjects of ``Cancel`` and ``CloseSession``,
which their owner holds on their own).

A sandbox policy is placed, one for each container (an organisation, a
workspace, a project): ``<container>/agent_session:sandbox_policy/-``.
``GetSandboxPolicy`` (read) reads it and its effective policy;
``UpdateSandboxPolicy`` (admin) changes it, so a workspace's admin changes the
workspace's and not the organisation's (the floor). ``ApproveAccess`` (admin)
answers and lists the access requests of the sandboxes of its container
(``answer_access``, ``list_access_requests``): checked on the sandbox policy of
the session's container. The session's owner rejects one of their session's
requests with ``Answer`` alone (so ``answer_access`` is a subject of both); an
approval for a workspace or a project needs ``UpdateSandboxPolicy`` there too.

``AddFile`` (write) puts a person's file into the session's sandbox (an upload
on the transfer stream, ``add_file``); only the owner does it, as ``Prompt``.
``ReadFile`` (write, in process only) reads a file of the session's sandbox at
a path its agent gives (``read_file``): only the owner, as ``AddFile``; the
session's key carries it for a tool that attaches the file somewhere.
"""

from __future__ import annotations

from naas_abi_core.services.iam.catalog import (
    ActionCatalog,
    ActionSpec,
    ResourceType,
    event_types,
)

SERVICE = "agent_session"
SUBJECT_PREFIX = "abi.svc.agent_session.v1"
EVENTS = "http://ontology.naas.ai/abi/agent_session/"

# The domain events each action's operation records (``ActionSpec.events``): each
# is emitted by the operation that action authorizes, and its event type names
# the action back (``abi:realizesAction``).
EVENTS_OF: dict[str, tuple[str, ...]] = {
    "StartSession": (
        "AgentSessionStarted",
        "AgentSessionStartedDirectly",
        "AgentSessionOfferRefused",
        "AgentSessionMcpKeyMinted",
    ),
    "UseProfile": (
        "AgentSessionStarted",
        "AgentSessionStartedDirectly",
        "AgentSessionOfferRefused",
    ),
    "Resume": (
        "AgentSessionResumed",
        "AgentSessionStartedDirectly",
        "AgentSessionOfferRefused",
        "AgentSessionMcpKeyMinted",
    ),
    "Prompt": (
        "AgentSessionPrompted",
        "AgentSessionOfferRefused",
        "AgentSessionMcpKeyMinted",
    ),
    "Answer": ("AgentSessionAnswered", "AccessRequestAnswered"),
    "Cancel": ("AgentSessionCancelled",),
    "CloseSession": ("AgentSessionClosed", "AgentSessionMcpKeyRevoked"),
    "AskUser": ("AgentSessionQuestionAsked", "AgentSessionQuestionWithdrawn"),
    "AddFile": ("AgentSessionFileAdded",),
    "ReadFile": ("AgentSessionFileRead",),
    "TakeOver": (
        "AgentSessionTakenOver",
        "AgentSessionGivenBack",
        "AgentSessionTerminalWriterChanged",
    ),
    "CreateProfile": ("AgentSessionProfileCreated",),
    "UpdateProfile": ("AgentSessionProfileUpdated",),
    "DeleteProfile": ("AgentSessionProfileDeleted",),
    "EnrolMachine": ("MachineEnrolled",),
    "RemoveMachine": ("MachineRemoved",),
    "ListAllMachines": ("AllMachinesListed",),
    "StopAllAgents": ("AllAgentsStopped", "AllAgentsAllowedAgain"),
    "EndSessions": ("AgentSessionCancelled", "AgentSessionClosed"),
    "ListAllSessions": ("AllSessionsListed",),
    "ApproveAccess": ("AccessRequestAnswered",),
    "UpdateSandboxPolicy": ("SandboxPolicyUpdated",),
    "CreateLogin": ("LoginCreated",),
    "UpdateLogin": ("LoginUpdated",),
    "DeleteLogin": ("LoginDeleted",),
}

MACHINE = "machine"
PROFILE = "profile"
LOGIN = "login"
SANDBOX_POLICY = "sandbox_policy"
LIVE_SESSIONS = "live_sessions"
# What every user may do on their own machines (``roles.PLATFORM_TYPES``).
MACHINE_SELF_ACTIONS = ("ListMachines", "GetMachine", "EnrolMachine", "RemoveMachine")
# What every user may do on their own logins (``roles.PLATFORM_TYPES``).
LOGIN_SELF_ACTIONS = (
    "ListLogins",
    "GetLogin",
    "CreateLogin",
    "UpdateLogin",
    "DeleteLogin",
)

# The subjects of a ``follow`` (``stream``) transfer: stored events, then live ones.
FOLLOW = tuple(
    f"{SUBJECT_PREFIX}.transfer.{operation}"
    for operation in ("open", "*.start", "*.read", "*.close")
)
# The subjects of an ``add_file`` upload: its bytes, then the link to the file.
ADD_FILE = tuple(
    f"{SUBJECT_PREFIX}.transfer.{operation}"
    for operation in ("open", "*.write", "*.start", "*.read", "*.close")
)


def _action(
    name: str,
    level: str,
    types: tuple[str, ...],
    *subjects: str,
    creates: bool = False,
    description: str = "",
) -> ActionSpec:
    return ActionSpec(
        name=name,
        level=level,  # type: ignore[arg-type]
        resource_types=types,
        creates=creates,
        subjects=tuple(
            s if s.startswith("abi.") else f"{SUBJECT_PREFIX}.{s}" for s in subjects
        ),
        description=description,
        events=event_types(EVENTS, *EVENTS_OF.get(name, ())),
    )


CATALOG = ActionCatalog(
    service=SERVICE,
    version=13,
    resource_types=(
        ResourceType(
            "session",
            id="path",
            placement="placed",
            personal=True,
            description="session/<owner principal id>/<session id>: one agent session.",
        ),
        ResourceType(
            MACHINE,
            id="path",
            placement="platform",
            personal=True,
            description=(
                "machine/<owner principal id>/<machine id>: one enrolled machine "
                "of its owner."
            ),
        ),
        ResourceType(
            PROFILE,
            id="opaque",
            placement="placed",
            description=(
                "profile/<id>: how a session starts one agent (a program, a model, "
                "its tools, a prompt, where it runs), named in the container of "
                "the call: built in, or a workspace's own."
            ),
        ),
        ResourceType(
            SANDBOX_POLICY,
            id="singleton",
            placement="placed",
            description=(
                "sandbox_policy/-: the hosts the agents' sandboxes of a container "
                "(an organisation, a workspace, a project) may reach."
            ),
        ),
        ResourceType(
            LOGIN,
            id="path",
            placement="platform",
            personal=True,
            description=(
                "login/<owner principal id>/<login id>: one person's own "
                "credential for one agent kind, stored sealed."
            ),
        ),
        ResourceType(
            LIVE_SESSIONS,
            id="singleton",
            placement="placed",
            description=(
                "live_sessions/-: the live sessions of every person in a container "
                "(an organisation, a workspace, a project), to end them."
            ),
        ),
        ResourceType("service", id="singleton", placement="platform"),
    ),
    actions=(
        _action("ListSessions", "list", ("session",), "list"),
        _action("GetSession", "read", ("session",), "get"),
        _action(
            "ReadEvents",
            "read",
            ("session",),
            "events",
            *FOLLOW,
            description="Read a session's events: a page, or a stream.",
        ),
        _action("StartSession", "write", ("session",), "start", creates=True),
        _action("Prompt", "write", ("session",), "prompt"),
        _action("Answer", "write", ("session",), "answer", "answer_access"),
        _action("Cancel", "write", ("session",), "cancel", "stop"),
        _action("Resume", "write", ("session",), "resume"),
        _action("CloseSession", "write", ("session",), "close"),
        _action(
            "TakeOver",
            "write",
            ("session",),
            "take_over",
            "give_back",
            "attach_terminal",
            description=(
                "Take the agent over in its own terminal screen, give it back, "
                "and attach a tab to that terminal (the owner only)."
            ),
        ),
        _action(
            "AddFile",
            "write",
            ("session",),
            *ADD_FILE,
            description="Put a file into a session's sandbox, for its next prompt.",
        ),
        _action(
            "ReadFile",
            "write",
            ("session",),
            description=(
                "Read a file of a session's sandbox, at a path its agent gives "
                "(in process only)."
            ),
        ),
        _action(
            "AskUser",
            "write",
            ("session",),
            description=(
                "A question of the session's agent to its owner (the MCP tool "
                "ask; in process only)."
            ),
        ),
        _action(
            "ListAllSessions",
            "admin",
            ("session",),
            "list_all",
            description="Every user's sessions, read only.",
        ),
        _action(
            "EndSessions",
            "admin",
            (LIVE_SESSIONS,),
            "list_live",
            "cancel",
            "stop",
            "close",
            description=(
                "List the live sessions of every person in a container, without "
                "their titles and contents, and cancel, stop or close one."
            ),
        ),
        _action(
            "StopAllAgents",
            "admin",
            ("service",),
            "stop_all_agents",
            "allow_agents_again",
            description=(
                "Stop every live agent and let none start, and allow them again."
            ),
        ),
        _action(
            "GetAgentsStop",
            "read",
            ("service",),
            "agents_stop",
            description="Read whether all agents are stopped, by whom and why.",
        ),
        _action(
            "ListMachines",
            "list",
            (MACHINE,),
            "list_machines",
            # Whether the organisation of a workspace allows direct mode on
            # one's machines; the service checks the workspace's offer too.
            "direct_mode",
            description="List one's enrolled machines.",
        ),
        _action(
            "GetMachine",
            "read",
            (MACHINE,),
            "get_machine",
            description="Read one enrolled machine.",
        ),
        _action(
            "EnrolMachine",
            "write",
            (MACHINE,),
            "create_enrol_code",
            "enrol_machine",
            creates=True,
            description="Make a one-time code that enrols one's next machine.",
        ),
        _action(
            "RemoveMachine",
            "write",
            (MACHINE,),
            "remove_machine",
            description="Remove a machine: revoke its keys and cut its node off.",
        ),
        _action(
            "ListProfiles",
            "list",
            (PROFILE,),
            "list_profiles",
            description="List the agent profiles of a workspace.",
        ),
        _action(
            "GetProfile",
            "read",
            (PROFILE,),
            "get_profile",
            description="Read one agent profile.",
        ),
        _action(
            "UseProfile",
            "write",
            (PROFILE,),
            description="Start a session with a profile (StartSession checks it too).",
        ),
        _action(
            "CreateProfile",
            "admin",
            (PROFILE,),
            "create_profile",
            creates=True,
            description="Create a workspace profile.",
        ),
        _action(
            "UpdateProfile",
            "admin",
            (PROFILE,),
            "update_profile",
            description="Change a workspace profile.",
        ),
        _action(
            "DeleteProfile",
            "admin",
            (PROFILE,),
            "delete_profile",
            description="Delete a workspace profile.",
        ),
        _action(
            "GetSandboxPolicy",
            "read",
            (SANDBOX_POLICY,),
            "get_sandbox_policy",
            "effective_sandbox_policy",
            description="Read a container's sandbox policy and its effective policy.",
        ),
        _action(
            "UpdateSandboxPolicy",
            "admin",
            (SANDBOX_POLICY,),
            "update_sandbox_policy",
            description="Change a container's sandbox policy.",
        ),
        _action(
            "ApproveAccess",
            "admin",
            (SANDBOX_POLICY,),
            "answer_access",
            "list_access_requests",
            description=(
                "Approve or reject the access requests of the sandboxes of a container."
            ),
        ),
        _action(
            "ListLogins",
            "list",
            (LOGIN,),
            "list_logins",
            description="List one's own logins and their order (never a token).",
        ),
        _action(
            "GetLogin",
            "read",
            (LOGIN,),
            "get_login",
            description="Read one of one's logins and its usage (never its token).",
        ),
        _action(
            "CreateLogin",
            "write",
            (LOGIN,),
            creates=True,
            description="Add one's own login (in process only: no subject carries a token).",
        ),
        _action(
            "UpdateLogin",
            "write",
            (LOGIN,),
            "rename_login",
            "set_login_order",
            "refresh_login_usage",
            description=(
                "Rename a login, replace its token (in process only), set the order, "
                "read its usage again (a write of the reading)."
            ),
        ),
        _action(
            "DeleteLogin",
            "write",
            (LOGIN,),
            "remove_login",
            description="Remove one of one's logins and its sealed token.",
        ),
        _action(
            "ListAllMachines",
            "admin",
            (MACHINE,),
            "list_all_machines",
            description="Every user's machines, read only.",
        ),
    ),
)
