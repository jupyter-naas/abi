"""The ``activity_log`` action catalog.

An actor's log is a personal resource: ``actor/<principal id>``. The actor of an
event passed to ``record`` is the call's user (or, for no user, the calling
service account), never a request field; a batch (``record_many``) names each
event's actor, and the caller needs ``Record`` on each. Every user reads and
records their own log through ``builtin.self``.
"""

from __future__ import annotations

from naas_abi_core.services.iam.catalog import ActionCatalog, ActionSpec, ResourceType

SERVICE = "activity_log"
SUBJECT_PREFIX = "abi.svc.activity_log.v1"

# A streamed query's transfer subjects.
STREAM = tuple(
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
    )


CATALOG = ActionCatalog(
    service=SERVICE,
    version=1,
    resource_types=(
        ResourceType(
            "actor",
            id="opaque",
            placement="platform",
            personal=True,
            description="An actor's activity: actor/<principal id>.",
        ),
        ResourceType("service", id="singleton", placement="platform"),
    ),
    actions=(
        _action("ListActors", "list", ("actor",), "list_actors"),
        _action("Query", "read", ("actor",), "query"),
        _action("QueryStream", "read", ("actor",), *STREAM, "aggregate"),
        _action("Record", "write", ("actor",), "record", "record_many"),
        _action("Shutdown", "admin", ("service",), "shutdown"),
    ),
)
