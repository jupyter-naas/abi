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
"""

from __future__ import annotations

from naas_abi_core.services.iam.catalog import ActionCatalog, ActionSpec, ResourceType

SERVICE = "agent_session"
SUBJECT_PREFIX = "abi.svc.agent_session.v1"

MACHINE = "machine"
# What every user may do on their own machines (``roles.PLATFORM_TYPES``).
MACHINE_SELF_ACTIONS = ("ListMachines", "GetMachine", "EnrolMachine", "RemoveMachine")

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
    version=2,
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
            "ListAllMachines",
            "admin",
            (MACHINE,),
            "list_all_machines",
            description="Every user's machines, read only.",
        ),
    ),
)
