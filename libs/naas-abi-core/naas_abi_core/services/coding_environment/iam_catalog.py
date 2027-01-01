"""The ``coding_environment`` action catalog.

An environment is personal: ``environment/<owner principal id>/<id>``, placed
in the container of the call when it is provisioned. The owner and the user
come from the call and the service's own records, never ``request.user_id``.
"""

from __future__ import annotations

from naas_abi_core.services.iam.catalog import (
    ActionCatalog,
    ActionSpec,
    ResourceType,
    event_types,
)

SERVICE = "coding_environment"
SUBJECT_PREFIX = "abi.svc.coding_environment.v1"
# The namespace of its event types (``ActionSpec.events``); each names the actions
# it realizes (``abi:realizesAction``) in ``ontologies/modules/*EventOntology.ttl``.
EVENTS = "http://ontology.naas.ai/abi/coding_environment/"


def _action(
    name: str,
    level: str,
    types: tuple[str, ...],
    *subjects: str,
    creates: bool = False,
    description: str = "",
    events: tuple[str, ...] = (),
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
        events=events,
    )


CATALOG = ActionCatalog(
    service=SERVICE,
    # 3: Code's workspaces are gone: no caller reads the build log of an environment
    #    (``GetLogs``, deprecated, kept so a policy that names it still loads).
    version=3,
    resource_types=(
        ResourceType(
            "environment",
            id="path",
            placement="placed",
            personal=True,
            description="environment/<owner principal id>/<environment id>.",
        ),
        ResourceType("template", id="opaque", placement="platform"),
        ResourceType(
            "coder_user",
            id="opaque",
            placement="platform",
            personal=True,
            description="The orchestrator account of a principal.",
        ),
    ),
    actions=(
        _action("ListTemplates", "list", ("template",), "list_templates"),
        _action("ListEnvironments", "list", ("environment",), "list_environments"),
        _action(
            "ListAllEnvironments", "admin", ("environment",), "list_all_environments"
        ),
        _action("GetStatus", "read", ("environment",), "get_status"),
        _action(
            "GetLogs",
            "read",
            ("environment",),
            "get_logs",
            description="Deprecated: no page or agent reads the log of an environment.",
        ),
        _action(
            "GetAccess",
            "write",
            ("environment",),
            "get_access",
            events=event_types(EVENTS, "WorkspaceAccessGranted"),
        ),
        _action(
            "Provision",
            "write",
            ("environment",),
            "provision",
            creates=True,
            events=event_types(
                EVENTS, "WorkspaceProvisioned", "WorkspaceProvisionFailed"
            ),
        ),
        _action(
            "Start",
            "write",
            ("environment",),
            "start",
            events=event_types(EVENTS, "WorkspaceStarted"),
        ),
        _action(
            "Stop",
            "write",
            ("environment",),
            "stop",
            events=event_types(EVENTS, "WorkspaceStopped"),
        ),
        _action(
            "Delete",
            "write",
            ("environment",),
            "delete",
            events=event_types(EVENTS, "WorkspaceDeleted"),
        ),
        # In process only (no subject): a process stream into a sandbox, and a
        # secret given to one sandbox as a credential.
        _action(
            "Exec",
            "write",
            ("environment",),
            description="Run a process in a sandbox and stream its input and output.",
            events=event_types(EVENTS, "SandboxProcessOpened"),
        ),
        _action(
            "GrantSecret",
            "write",
            ("environment",),
            description="Give a secret to one sandbox as a credential, unread.",
            events=event_types(
                EVENTS, "CredentialGranted", "CredentialRotated", "CredentialRevoked"
            ),
        ),
        _action("EnsureUser", "admin", ("coder_user",), "ensure_user"),
    ),
)
