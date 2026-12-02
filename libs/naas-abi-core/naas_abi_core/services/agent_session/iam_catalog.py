"""The ``agent_session`` action catalog.

A session is personal: ``session/<owner principal id>/<session id>``, placed in
the container of the start call. The owner is the call's, never a request
field. Only the owner acts on a session; a platform admin lists every session
(``ListAllSessions``) and reads them, read only.
"""

from __future__ import annotations

from naas_abi_core.services.iam.catalog import ActionCatalog, ActionSpec, ResourceType

SERVICE = "agent_session"
SUBJECT_PREFIX = "abi.svc.agent_session.v1"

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
    version=1,
    resource_types=(
        ResourceType(
            "session",
            id="path",
            placement="placed",
            personal=True,
            description="session/<owner principal id>/<session id>: one agent session.",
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
    ),
)
