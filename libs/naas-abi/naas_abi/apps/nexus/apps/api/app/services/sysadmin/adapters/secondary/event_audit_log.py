"""Admin changes in the event log (#1866): the ``AdminAuditLog`` of the System app,
the IAM admin, the accounts, the views as someone and the access pages.

Each record is an ``abi:AdminChange`` of the kind of change it is (``event_class``):
``abi:iam/PolicyChange``, ``abi:iam/GroupMembershipChange``... for an IAM change
(prefix ``iam.``), ``abi:sysadmin/ResourceChange``, ``abi:sysadmin/JobChange``... for
the System app's (``sysadmin.``), ``abi:organization/DomainChange`` for an
organization's domains (``organization.``) and ``abi:settings/ConfigurationChange``
for the settings' configuration (``settings.``, #1868). Each type realizes the IAM
actions it records (``abi:realizesAction``, ADR
docs/adr/20261209_activity_permissions_bridge.md, S4 and S6).

Written **synchronously**, outside IAM's batched action log (#1865): a change is
recorded ``requested`` before it runs, and when the event log cannot record it
(no event log, an operation no type names, a store that refuses) ``record`` raises
``AuditUnavailable`` and the domain refuses the change, as the ``audit_logs`` table
did. The records are appended as Nexus's ``api`` account (whoever asked may not hold
``event:Append``), named after the administrator who asked (``actor_id``).

A record the one-time copy could not type (an earlier release's operation no type
names any more) is an ``abi:AdminChange`` itself, its operation kept as data
(``OTHER_CHANGE``, "Other change").

``history`` reads the records of its prefix's types (and the other changes) back,
newest first, or of the ``types`` asked among every administration change type
(``audit_types``: what Activity's Administration filter shows), the administrators named from Nexus's
users (``names``). The ``audit_logs`` table is read
only by the one-time copy (``audit_logs_migration``) and is dropped in a later release.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.accounts.ontologies.modules.AccountEventOntology import (  # noqa: E501
    AccountChange,
)
from naas_abi.apps.nexus.apps.api.app.services.organizations.ontologies.modules.OrganizationEventOntology import (  # noqa: E501
    DomainChange,
)
from naas_abi.apps.nexus.apps.api.app.services.settings.ontologies.modules.SettingsEventOntology import (  # noqa: E501
    ConfigurationChange,
)
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.ontologies.modules.SysadminEventOntology import (  # noqa: E501
    AgentRunChange,
    JobChange,
    ResourceChange,
    ResourceReveal,
)
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.resources import (
    AdminAction,
    AuditEntry,
    AuditRecord,
    AuditUnavailable,
)
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam.ontologies.modules.IAMChangeEventOntology import (
    AdminChange,
    GroupChange,
    GroupMembershipChange,
    ManifestApproval,
    PolicyAttachmentChange,
    PolicyChange,
    PrincipalChange,
    ServiceAccountChange,
    ViewAsSession,
)
from naas_abi_core.services.iam.ontologies.modules.IAMEventOntology import (
    ManifestSubmitted,
    TokenRevocation,
)

IAM_PREFIX = "iam."
SYSADMIN_PREFIX = "sysadmin."
# Nexus's own administration changes (#1868): an organization's domains, and the
# configuration a workspace or the platform keeps in its settings.
ORGANIZATION_PREFIX = "organization."
SETTINGS_PREFIX = "settings."
ACTION_PREFIX = SYSADMIN_PREFIX
# What history shows as the actor of a record an older release wrote for the
# deployment's ABI_API_KEY, which had no user. Every record now names its user.
API_KEY_ACTOR = "ABI API key"
# Who appends the records: Nexus's own account.
APPENDER = "api"
HISTORY_MAX = 500

ChangeClass = type[AdminChange]
# Nexus's users by id: (name, email) (``activity_log_resources.sql_actor_names``).
NamesOf = Callable[[list[str]], Awaitable[Mapping[str, tuple[str, str]]]]

# The IAM changes, by the operation the page that makes them names.
IAM_OPERATIONS: dict[str, ChangeClass] = {
    "create_policy": PolicyChange,
    "update_policy": PolicyChange,
    "delete_policy": PolicyChange,
    "attach_policy": PolicyAttachmentChange,
    "detach_policy": PolicyAttachmentChange,
    "create_group": GroupChange,
    "update_group": GroupChange,
    "delete_group": GroupChange,
    # A capability group made at its level (``iam_admin.ensure_capability``).
    "ensure_capability": GroupChange,
    "add_group_member": GroupMembershipChange,
    "remove_group_member": GroupMembershipChange,
    "map_idp_group": GroupMembershipChange,
    "unmap_idp_group": GroupMembershipChange,
    "create_service_account": ServiceAccountChange,
    "create_key": ServiceAccountChange,
    "rotate_key": ServiceAccountChange,
    "revoke_key": ServiceAccountChange,
    "suspend_principal": PrincipalChange,
    "resume_principal": PrincipalChange,
    "delete_principal": PrincipalChange,
    "approve_manifest": ManifestApproval,
    "reject_manifest": ManifestApproval,
    "view_as_start": ViewAsSession,
    "view_as_stop": ViewAsSession,
    "view_as_open_app": ViewAsSession,
    # Platform › Users (``services/accounts``).
    "invite_user": AccountChange,
    "rename_user": AccountChange,
    "grant_platform_admin": AccountChange,
    "revoke_platform_admin": AccountChange,
    "suspend_user": AccountChange,
    "resume_user": AccountChange,
    "delete_user": AccountChange,
}
# The sections of an access policy a workspace's or organization's pages edit
# (``feature_access``): ``feature-access.<choice>``, ``workspace-offer.<section>``,
# ``organization-offer.<section>``, ``access-levels.<mode>``. Each is an edit of that policy.
IAM_OPERATION_PREFIXES: tuple[tuple[str, ChangeClass], ...] = (
    ("feature-access.", PolicyChange),
    ("workspace-offer.", PolicyChange),
    ("organization-offer.", PolicyChange),
    ("access-levels.", PolicyChange),
)
# The System app's: by the service the change is about, else by operation.
SYSADMIN_SERVICES: dict[str, ChangeClass] = {"jobs": JobChange, "agents": AgentRunChange}
SYSADMIN_OPERATIONS: dict[str, ChangeClass] = {
    "create": ResourceChange,
    "replace": ResourceChange,
    "delete": ResourceChange,
    "reveal": ResourceReveal,
}

# An organization's administration (``services/organizations``), by operation.
ORGANIZATION_OPERATIONS: dict[str, ChangeClass] = {
    "add_domain": DomainChange,
    "verify_domain": DomainChange,
    "update_domain": DomainChange,
    "remove_domain": DomainChange,
}
# The settings' configuration changes (secrets, servers, provider models, the
# default repository, the platform's colors, its languages and texts, announcements), by operation. The
# ABI server operations are on records made
# before those routes were removed (#1458): they keep their type.
SETTINGS_OPERATIONS: dict[str, ChangeClass] = dict.fromkeys(
    (
        "create_secret",
        "update_secret",
        "delete_secret",
        "import_secrets",
        "create_server",
        "update_server",
        "delete_server",
        "create_abi_server",
        "update_abi_server",
        "delete_abi_server",
        "update_provider_model",
        "set_default_repo",
        "set_platform_colors",
        "reset_platform_colors",
        "add_platform_language",
        "rename_platform_language",
        "remove_platform_language",
        "save_platform_texts",
        "create_announcement",
        "edit_announcement",
        "publish_announcement",
        "withdraw_announcement",
        "delete_announcement",
    ),
    ConfigurationChange,
)

IAM_TYPES: tuple[ChangeClass, ...] = (
    PolicyChange,
    PolicyAttachmentChange,
    GroupChange,
    GroupMembershipChange,
    ServiceAccountChange,
    PrincipalChange,
    ManifestApproval,
    ViewAsSession,
    AccountChange,
)
SYSADMIN_TYPES: tuple[ChangeClass, ...] = (
    ResourceChange,
    ResourceReveal,
    JobChange,
    AgentRunChange,
)
# The type of a copied record whose operation no type names (an earlier release's):
# the generic parent, its operation kept as data.
OTHER_CHANGE = str(AdminChange._class_uri)
OTHER_CHANGE_LABEL = "Other change"


class UnknownAdminOperation(ValueError):
    """No event type records this operation: it is not recorded, so not made."""

    def __init__(self, prefix: str, service: str, operation: str) -> None:
        super().__init__(f"no event type records {prefix}{operation} on {service}")
        self.prefix = prefix
        self.service = service
        self.operation = operation


def event_class(prefix: str, service: str, operation: str) -> ChangeClass:
    """The type that records ``operation`` (on ``service``) of the ``prefix`` history."""
    if prefix == IAM_PREFIX:
        found = IAM_OPERATIONS.get(operation)
        if found is not None:
            return found
        for start, kind in IAM_OPERATION_PREFIXES:
            if operation.startswith(start):
                return kind
    elif prefix == ORGANIZATION_PREFIX:
        found = ORGANIZATION_OPERATIONS.get(operation)
        if found is not None:
            return found
    elif prefix == SETTINGS_PREFIX:
        found = SETTINGS_OPERATIONS.get(operation)
        if found is not None:
            return found
    elif prefix == SYSADMIN_PREFIX:
        by_service = SYSADMIN_SERVICES.get(service)
        if by_service is not None:
            return by_service
        by_operation = SYSADMIN_OPERATIONS.get(operation)
        if by_operation is not None:
            return by_operation
    raise UnknownAdminOperation(prefix, service, operation)


ORGANIZATION_TYPES: tuple[ChangeClass, ...] = (DomainChange,)
SETTINGS_TYPES: tuple[ChangeClass, ...] = (ConfigurationChange,)
_TYPES_OF: dict[str, tuple[ChangeClass, ...]] = {
    IAM_PREFIX: IAM_TYPES,
    SYSADMIN_PREFIX: SYSADMIN_TYPES,
    ORGANIZATION_PREFIX: ORGANIZATION_TYPES,
    SETTINGS_PREFIX: SETTINGS_TYPES,
}


def types_of(prefix: str) -> tuple[str, ...]:
    """The type IRIs of a history: the IAM changes, the System app's, an
    organization's or the settings'."""
    return tuple(str(kind._class_uri) for kind in _TYPES_OF[prefix])


def audit_types() -> tuple[str, ...]:
    """Every administration change type, as Activity's Administration filter lists them: the IAM
    changes, the System app's, the organizations', the settings', then the other
    changes (``OTHER_CHANGE``)."""
    return (
        *types_of(IAM_PREFIX),
        *types_of(SYSADMIN_PREFIX),
        *types_of(ORGANIZATION_PREFIX),
        *types_of(SETTINGS_PREFIX),
        OTHER_CHANGE,
    )


# IAM's own records Activity's Administration filter shows beside the changes (#1868): a principal
# signed out everywhere (IAMService.revoke_tokens) and a module's permission
# manifest submitted (IAMService.submit_manifest). Core publishes them, not
# through an audit log: no operation and no phase, so the change history
# (EventAdminAuditLog.history) does not read them; the Administration filter's view of the
# event log (audit_event_types) lists them.
IAM_EVENT_TYPES: tuple[type, ...] = (TokenRevocation, ManifestSubmitted)


def audit_event_types() -> tuple[str, ...]:
    """What the Administration filter's view of the event log shows: the IAM changes and IAM's
    own records, the System app's, the organizations', the settings', then the
    other changes."""
    changes = audit_types()
    iam = types_of(IAM_PREFIX)
    return (
        *iam,
        *(str(kind._class_uri) for kind in IAM_EVENT_TYPES),
        *changes[len(iam) :],
    )


def audit_event_labels() -> dict[str, str]:
    """The name Activity's Administration filter gives each type of its view of the event log."""
    return {
        **{uri: uri.rstrip("/").rsplit("/", 1)[-1] for uri in audit_event_types()},
        OTHER_CHANGE: OTHER_CHANGE_LABEL,
    }


def audit_labels() -> dict[str, str]:
    """The name Activity's Administration filter gives each type: its own, "Other change" for the
    records of an operation no type names."""
    return {
        **{uri: uri.rstrip("/").rsplit("/", 1)[-1] for uri in audit_types()},
        OTHER_CHANGE: OTHER_CHANGE_LABEL,
    }


def change_event(
    record: AuditRecord,
    prefix: str,
    *,
    kind: ChangeClass | None = None,
    at: datetime | None = None,
    uri: str | None = None,
    audit_log_id: str | None = None,
) -> AdminChange:
    """The event of ``record``: its type (``event_class`` unless ``kind``), what it
    changed, and its administrator as the event's actor."""
    action = record.action
    cls = kind or event_class(prefix, action.service, action.operation)
    fields: dict[str, Any] = {
        "label": f"{action.operation} {record.phase}",
        "operation": action.operation,
        "phase": record.phase,
        "target_service": action.service,
        "resource_id": action.resource_id,
        "detail": action.detail or None,
        "error_type": record.error or None,
        "via": action.via,
        "actor_id": action.actor_id or None,
        "actor_user_id": action.actor_id or None,
        "audit_log_id": audit_log_id,
    }
    if at is not None:
        fields["created_at"] = at
    if uri is not None:
        fields["_uri"] = uri
    return cls(**fields)


def _iso(value: str) -> str:
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return value
    return (parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)).isoformat()


def record_of(payload: dict[str, Any]) -> AuditRecord:
    """The ``AuditRecord`` an event's payload holds."""
    via = payload.get("via") or "user"
    return AuditRecord(
        AdminAction(
            payload.get("actor_id") or "",
            payload.get("target_service") or "",
            payload.get("operation") or "",
            payload.get("resource_id") or "",
            detail=payload.get("detail") or "",
            via="api_key" if via == "api_key" else "user",
        ),
        payload.get("phase") or "",  # type: ignore[arg-type]
        error=payload.get("error_type") or "",
    )


class EventAdminAuditLog:
    """``AdminAuditLog`` over the platform's event log (``IEventService``)."""

    def __init__(
        self,
        events: Callable[[], Any | None],
        *,
        prefix: str = ACTION_PREFIX,
        names: NamesOf | None = None,
    ) -> None:
        # A callable: the engine's event log, None when it has none (every change is
        # then refused).
        self._events = events
        self._prefix = prefix
        self._names = names

    def _log(self) -> Any:
        try:
            events = self._events()
        except Exception as exc:  # noqa: BLE001 - no event log: no record, no change
            raise AuditUnavailable(type(exc).__name__) from exc
        if events is None:
            raise AuditUnavailable("no event log")
        return events

    async def record(self, record: AuditRecord) -> None:
        try:
            event = change_event(record, self._prefix)
        except UnknownAdminOperation as exc:
            raise AuditUnavailable(str(exc)) from exc
        events = self._log()

        def publish() -> None:
            with as_service_account(APPENDER):
                events.publish(event)

        try:
            await asyncio.to_thread(publish)
        except Exception as exc:  # noqa: BLE001 - any storage failure refuses the change
            raise AuditUnavailable(type(exc).__name__) from exc

    async def history(
        self,
        *,
        service: str | None = None,
        resource_id: str | None = None,
        limit: int = 50,
        types: Sequence[str] | None = None,
    ) -> list[AuditEntry]:
        if types is None:
            wanted = [*types_of(self._prefix), OTHER_CHANGE]
        else:
            known = set(audit_types())
            wanted = [t for t in dict.fromkeys(types) if t in known]
        if not wanted:
            return []
        query: dict[str, Any] = {"$type": wanted}
        if service is not None:
            query["target_service"] = service
        if resource_id is not None:
            query["resource_id"] = resource_id
        size = max(1, min(limit, HISTORY_MAX))
        events = self._log()

        def read() -> list[Any]:
            with as_service_account(APPENDER):
                return events.query_stored(filter=query, newest_first=True, limit=size)

        try:
            rows = await asyncio.to_thread(read)
        except Exception as exc:  # noqa: BLE001 - reported as an unavailable source
            raise AuditUnavailable(type(exc).__name__) from exc
        found = [(row, json.loads(row.payload)) for row in rows]
        # Newest first by time: a record copied from audit_logs came in after newer ones.
        found.sort(key=lambda item: _iso(item[0].timestamp), reverse=True)
        names = await self._named({p.get("actor_id") for _, p in found} - {None, ""})
        entries = []
        for row, payload in found:
            record = record_of(payload)
            action = record.action
            entries.append(
                AuditEntry(
                    at=_iso(row.timestamp),
                    actor_id=action.actor_id,
                    actor=names.get(action.actor_id)
                    or action.actor_id
                    or (API_KEY_ACTOR if action.via == "api_key" else ""),
                    service=action.service,
                    operation=action.operation,
                    resource_id=action.resource_id,
                    phase=record.phase,
                    error=record.error,
                    detail=action.detail,
                    type=row.event_type,
                )
            )
        return entries

    async def _named(self, ids: set[str]) -> dict[str, str]:
        if not ids or self._names is None:
            return {}
        try:
            found = await self._names(sorted(ids))
        except Exception:  # noqa: BLE001 - the ids are shown instead
            return {}
        return {user_id: name or email for user_id, (name, email) in found.items()}


def engine_events() -> Any | None:
    """The engine's event log, or None when the engine has none."""
    try:
        from naas_abi import ABIModule

        services = ABIModule.get_instance().engine.services
    except Exception:  # noqa: BLE001 - no engine (a standalone Nexus): no event log
        return None
    return services.events if services.events_available() else None


def default_audit_log(prefix: str = ACTION_PREFIX) -> EventAdminAuditLog:
    """The audit of the ``prefix`` history in the engine's event log, the
    administrators named from Nexus's database."""
    from naas_abi.apps.nexus.apps.api.app.core import database
    from naas_abi.apps.nexus.apps.api.app.services.sysadmin.adapters.secondary.activity_log_resources import (  # noqa: E501
        sql_actor_names,
    )

    return EventAdminAuditLog(
        engine_events, prefix=prefix, names=sql_actor_names(lambda: database.async_engine)
    )
