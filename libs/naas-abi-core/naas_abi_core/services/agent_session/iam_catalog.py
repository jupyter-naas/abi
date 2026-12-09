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
"""

from __future__ import annotations

from naas_abi_core.services.iam.catalog import ActionCatalog, ActionSpec, ResourceType

SERVICE = "agent_session"
SUBJECT_PREFIX = "abi.svc.agent_session.v1"

MACHINE = "machine"
PROFILE = "profile"
LOGIN = "login"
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
    )


CATALOG = ActionCatalog(
    service=SERVICE,
    version=5,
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
            LOGIN,
            id="path",
            placement="platform",
            personal=True,
            description=(
                "login/<owner principal id>/<login id>: one person's own "
                "credential for one agent kind, stored sealed."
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
        _action("Answer", "write", ("session",), "answer"),
        _action("Cancel", "write", ("session",), "cancel"),
        _action("Resume", "write", ("session",), "resume"),
        _action("CloseSession", "write", ("session",), "close"),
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
            "ListMachines",
            "list",
            (MACHINE,),
            "list_machines",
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
