"""Admin changes in the event log (#1866): the audit contract over a real
``EventService``, the type of each kind of change, and the refusal when the event
log cannot record one."""

import ast
import asyncio
import json
from pathlib import Path

import pytest
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.adapters.secondary.event_audit_log import (  # noqa: E501
    IAM_PREFIX,
    ORGANIZATION_PREFIX,
    OTHER_CHANGE,
    SETTINGS_PREFIX,
    SYSADMIN_PREFIX,
    EventAdminAuditLog,
    UnknownAdminOperation,
    audit_labels,
    audit_types,
    event_class,
    record_of,
    types_of,
)
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.contracts import AdminAuditLogContract
from naas_abi.apps.nexus.apps.api.app.services.sysadmin.resources import (
    AdminAction,
    AuditRecord,
    AuditUnavailable,
)
from naas_abi_core.services.event.adapters.secondary.EventSQLiteAdapter import (
    EventSQLiteAdapter,
)
from naas_abi_core.services.event.EventService import EventService

ABI = "http://ontology.naas.ai/abi/"
SERVICES = Path(__file__).parents[3]


@pytest.fixture
def events(tmp_path):
    return EventService(adapter=EventSQLiteAdapter(str(tmp_path / "events.sqlite")))


def _names(known: dict[str, tuple[str, str]]):
    async def names(ids: list[str]):
        return {i: known[i] for i in ids if i in known}

    return names


def _stored(events: EventService) -> list[tuple[str, dict]]:
    return [(row.event_type, json.loads(row.payload)) for row in events.query_stored()]


class TestEventAdminAuditLog(AdminAuditLogContract):
    @pytest.fixture
    def audit(self, events):
        return EventAdminAuditLog(lambda: events, names=_names({"u1": ("Ada", "ada@x.test")}))

    @pytest.fixture
    def recorded(self, events):
        return lambda: [record_of(payload) for _, payload in _stored(events)]

    @pytest.fixture
    def broken_audit(self):
        def unreachable():
            raise ConnectionError("event log down")

        return EventAdminAuditLog(unreachable)


def test_each_change_is_recorded_as_its_kind_with_its_administrator(events):
    audit = EventAdminAuditLog(lambda: events, prefix=IAM_PREFIX)
    action = AdminAction("u1", "iam", "attach_policy", "p/u", detail="at abi:acme:-")

    asyncio.run(audit.record(AuditRecord(action, "requested")))
    asyncio.run(audit.record(AuditRecord(action, "failed", error="PermissionDeniedError")))

    (first, first_payload), (second, second_payload) = _stored(events)
    assert first == second == f"{ABI}iam/PolicyAttachmentChange"
    assert first_payload["phase"] == "requested"
    assert (second_payload["phase"], second_payload["error_type"]) == (
        "failed",
        "PermissionDeniedError",
    )
    assert second_payload["actor_id"] == second_payload["actor_user_id"] == "u1"
    assert (second_payload["operation"], second_payload["detail"]) == (
        "attach_policy",
        "at abi:acme:-",
    )


def test_a_system_change_is_recorded_under_the_sysadmin_service(events):
    audit = EventAdminAuditLog(lambda: events)
    action = AdminAction("u1", "jobs", "trigger", "acme.flows/ingest", via="api_key")

    asyncio.run(audit.record(AuditRecord(action, "requested")))

    ((event_type, payload),) = _stored(events)
    assert event_type == f"{ABI}sysadmin/JobChange"
    assert (payload["target_service"], payload["via"]) == ("jobs", "api_key")


def test_without_an_event_log_no_change_is_recorded(events):
    audit = EventAdminAuditLog(lambda: None)
    with pytest.raises(AuditUnavailable, match="no event log"):
        asyncio.run(
            audit.record(AuditRecord(AdminAction("u1", "secret", "reveal", "K"), "requested"))
        )


def test_an_operation_no_type_records_is_refused(events):
    audit = EventAdminAuditLog(lambda: events, prefix=IAM_PREFIX)
    with pytest.raises(AuditUnavailable, match="no event type"):
        asyncio.run(
            audit.record(AuditRecord(AdminAction("u1", "iam", "frobnicate", "x"), "requested"))
        )
    assert _stored(events) == []


def test_a_store_that_refuses_the_record_refuses_the_change(events, monkeypatch):
    def refuse(*_args, **_kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(events, "publish", refuse)
    audit = EventAdminAuditLog(lambda: events)
    with pytest.raises(AuditUnavailable, match="RuntimeError"):
        asyncio.run(
            audit.record(AuditRecord(AdminAction("u1", "secret", "reveal", "K"), "requested"))
        )


def test_each_history_reads_its_own_types_and_names_the_actor(events):
    system = EventAdminAuditLog(lambda: events, names=_names({"u1": ("", "ada@x.test")}))
    iam = EventAdminAuditLog(lambda: events, prefix=IAM_PREFIX)
    asyncio.run(
        system.record(AuditRecord(AdminAction("u1", "keyvalue", "delete", "k"), "succeeded"))
    )
    asyncio.run(
        iam.record(AuditRecord(AdminAction("u1", "iam", "create_key", "sa/k1"), "succeeded"))
    )

    (entry,) = asyncio.run(system.history())
    assert (entry.operation, entry.actor, entry.type) == (
        "delete",
        "ada@x.test",
        f"{ABI}sysadmin/ResourceChange",
    )
    assert entry.at.endswith("+00:00")
    (key,) = asyncio.run(iam.history(service="iam"))
    assert (key.operation, key.resource_id, key.actor) == ("create_key", "sa/k1", "u1")
    assert asyncio.run(iam.history(types=(f"{ABI}iam/PolicyChange",))) == []
    assert len(asyncio.run(iam.history(types=(f"{ABI}iam/ServiceAccountChange",)))) == 1


def test_the_audit_reads_both_families_and_the_other_changes(events):
    system = EventAdminAuditLog(lambda: events)
    iam = EventAdminAuditLog(lambda: events, prefix=IAM_PREFIX)
    asyncio.run(
        system.record(AuditRecord(AdminAction("u1", "secret", "reveal", "KEY"), "succeeded"))
    )
    asyncio.run(
        iam.record(AuditRecord(AdminAction("u1", "iam", "create_key", "sa/k1"), "succeeded"))
    )

    both = asyncio.run(iam.history(types=audit_types()))
    assert sorted(e.type.rsplit("/", 1)[-1] for e in both) == [
        "ResourceReveal",
        "ServiceAccountChange",
    ]
    (reveal,) = asyncio.run(iam.history(types=(f"{ABI}sysadmin/ResourceReveal",)))
    assert (reveal.service, reveal.resource_id) == ("secret", "KEY")
    # A type that is not an administration change reads nothing.
    assert asyncio.run(iam.history(types=(f"{ABI}ActionPerformed",))) == []


def test_the_audit_types_are_every_family_then_the_other_changes():
    types = audit_types()
    assert types == (
        *types_of(IAM_PREFIX),
        *types_of(SYSADMIN_PREFIX),
        *types_of(ORGANIZATION_PREFIX),
        *types_of(SETTINGS_PREFIX),
        OTHER_CHANGE,
    )
    assert f"{ABI}organization/DomainChange" in types
    assert f"{ABI}settings/ConfigurationChange" in types
    assert OTHER_CHANGE == f"{ABI}AdminChange"
    labels = audit_labels()
    assert set(labels) == set(types)
    assert labels[OTHER_CHANGE] == "Other change"
    assert labels[f"{ABI}sysadmin/JobChange"] == "JobChange"


# --- the type of each operation ----------------------------------------------------------


def test_the_iam_operations_map_to_their_change_types():
    def iri(operation: str) -> str:
        return str(event_class(IAM_PREFIX, "iam", operation)._class_uri)

    assert iri("create_policy") == f"{ABI}iam/PolicyChange"
    assert iri("workspace-offer.files") == f"{ABI}iam/PolicyChange"
    assert iri("access-levels.cap") == f"{ABI}iam/PolicyChange"
    assert iri("detach_policy") == f"{ABI}iam/PolicyAttachmentChange"
    assert iri("ensure_capability") == f"{ABI}iam/GroupChange"
    assert iri("map_idp_group") == f"{ABI}iam/GroupMembershipChange"
    assert iri("rotate_key") == f"{ABI}iam/ServiceAccountChange"
    assert iri("approve_manifest") == f"{ABI}iam/ManifestApproval"
    assert iri("view_as_open_app") == f"{ABI}iam/ViewAsSession"
    assert iri("grant_platform_admin") == f"{ABI}iam/AccountChange"
    with pytest.raises(UnknownAdminOperation):
        event_class(IAM_PREFIX, "iam", "reveal")


def test_the_system_operations_map_by_service_then_operation():
    def iri(service: str, operation: str) -> str:
        return str(event_class(SYSADMIN_PREFIX, service, operation)._class_uri)

    assert iri("secret", "reveal") == f"{ABI}sysadmin/ResourceReveal"
    assert iri("object_storage", "delete") == f"{ABI}sysadmin/ResourceChange"
    assert iri("jobs", "pause") == f"{ABI}sysadmin/JobChange"
    assert iri("agents", "cancel") == f"{ABI}sysadmin/AgentRunChange"
    with pytest.raises(UnknownAdminOperation):
        event_class(SYSADMIN_PREFIX, "secret", "attach_policy")
    assert set(types_of(SYSADMIN_PREFIX)).isdisjoint(types_of(IAM_PREFIX))


def test_the_audits_view_of_the_log_adds_iams_own_records_to_the_changes():
    """#1868: a sign-out everywhere and a manifest submitted are the Administration filter's, after
    the IAM changes; the change history keeps to the changes."""
    from naas_abi.apps.nexus.apps.api.app.services.sysadmin.adapters.secondary.event_audit_log import (  # noqa: E501
        audit_event_labels,
        audit_event_types,
    )

    iam = types_of(IAM_PREFIX)
    shown = audit_event_types()
    assert shown[: len(iam) + 2] == (
        *iam,
        f"{ABI}iam/TokenRevocation",
        f"{ABI}iam/ManifestSubmitted",
    )
    assert [t for t in shown if t not in audit_types()] == [
        f"{ABI}iam/TokenRevocation",
        f"{ABI}iam/ManifestSubmitted",
    ]
    assert set(audit_types()) < set(shown)
    labels = audit_event_labels()
    assert labels[f"{ABI}iam/TokenRevocation"] == "TokenRevocation"
    assert labels[OTHER_CHANGE] == "Other change"


def test_the_organization_and_settings_operations_map_to_their_change_types():
    """#1868: an organization's domains and the settings' configuration."""

    def iri(prefix: str, operation: str) -> str:
        return str(event_class(prefix, "any", operation)._class_uri)

    for operation in ("add_domain", "verify_domain", "update_domain", "remove_domain"):
        assert iri(ORGANIZATION_PREFIX, operation) == f"{ABI}organization/DomainChange"
    for operation in ("create_secret", "import_secrets", "delete_abi_server", "set_default_repo"):
        assert iri(SETTINGS_PREFIX, operation) == f"{ABI}settings/ConfigurationChange"
    with pytest.raises(UnknownAdminOperation):
        event_class(SETTINGS_PREFIX, "secrets", "add_domain")
    with pytest.raises(UnknownAdminOperation):
        event_class(ORGANIZATION_PREFIX, "organizations", "update_billing")


def test_a_configuration_change_is_recorded_and_read_back_in_the_audit(events):
    settings = EventAdminAuditLog(lambda: events, prefix=SETTINGS_PREFIX)
    organization = EventAdminAuditLog(lambda: events, prefix=ORGANIZATION_PREFIX)
    asyncio.run(
        settings.record(
            AuditRecord(
                AdminAction("u1", "secrets", "create_secret", "OPENAI_KEY", detail="in ws1"),
                "succeeded",
            )
        )
    )
    asyncio.run(
        organization.record(
            AuditRecord(AdminAction("u1", "organizations", "add_domain", "o1"), "requested")
        )
    )
    stored = _stored(events)
    assert [t.rsplit("/", 2)[-2:] for t, _ in stored] == [
        ["settings", "ConfigurationChange"],
        ["organization", "DomainChange"],
    ]
    (change,) = asyncio.run(settings.history())
    assert (change.operation, change.resource_id, change.detail) == (
        "create_secret",
        "OPENAI_KEY",
        "in ws1",
    )
    assert len(asyncio.run(settings.history(types=audit_types()))) == 2


# The calls that name an audited operation, and the position of the operation in them.
_OPERATION_ARGUMENT = {
    "_change": 1,
    "_audited": 1,
    "_set_offer": 3,
    "AdminAction": 2,
    "audited_change": 2,
}
_SOURCES = {
    IAM_PREFIX: (
        "iam_admin/service.py",
        "accounts/service.py",
        "feature_access/service.py",
        "view_as/service.py",
    ),
    SYSADMIN_PREFIX: (
        "sysadmin/resources_service.py",
        "sysadmin/jobs_service.py",
        "sysadmin/agents_service.py",
    ),
    ORGANIZATION_PREFIX: (
        "organizations/adapters/primary/organizations__primary_adapter__FastAPI.py",
    ),
    SETTINGS_PREFIX: (
        "secrets/adapters/primary/secrets__primary_adapter__FastAPI.py",
        "workspaces/adapters/primary/workspaces__primary_adapter__FastAPI.py",
        "providers/adapters/primary/providers__primary_adapter__FastAPI.py",
        "coding_environment/adapters/primary/coding_environment__primary_adapter__repositories.py",
        "tenant/adapters/primary/tenant__primary_adapter__FastAPI.py",
        "languages/adapters/primary/languages__primary_adapter__FastAPI.py",
    ),
}
_AT_LEAST = {IAM_PREFIX: 20, SYSADMIN_PREFIX: 8, ORGANIZATION_PREFIX: 4, SETTINGS_PREFIX: 15}


def _strings(node: ast.AST, constants: dict[str, str]) -> list[str]:
    """The operations an argument can be: a literal, a module constant, either branch
    of a conditional, or the literal head of an f-string (``feature-access.``)."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.Name) and node.id in constants:
        return [constants[node.id]]
    if isinstance(node, ast.IfExp):
        return _strings(node.body, constants) + _strings(node.orelse, constants)
    if isinstance(node, ast.JoinedStr) and node.values:
        head = node.values[0]
        if isinstance(head, ast.Constant) and isinstance(head.value, str):
            return [head.value + "x"]
    return []


def _operations(path: Path) -> list[tuple[str, str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    constants = {
        target.id: node.value.value
        for node in tree.body
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)
        for target in node.targets
        if isinstance(target, ast.Name) and isinstance(node.value.value, str)
    }
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = (
            node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
        )
        position = _OPERATION_ARGUMENT.get(name)
        if position is None or len(node.args) <= position:
            continue
        service = node.args[1] if name == "AdminAction" else None
        services = _strings(service, constants) if service is not None else []
        for operation in _strings(node.args[position], constants):
            found.append((services[0] if services else "secret", operation))
    return found


@pytest.mark.parametrize("prefix", list(_SOURCES))
def test_every_operation_the_code_audits_has_its_type(prefix):
    operations = [op for source in _SOURCES[prefix] for op in _operations(SERVICES / source)]
    assert len(operations) >= _AT_LEAST[prefix]
    for service, operation in operations:
        event_class(prefix, service, operation)
