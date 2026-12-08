"""Synthetic OCSF 1.8.0 records in the shapes that OpenShell exports, for the
tests: no record of a real run. Each call makes a new ``metadata.uid``
unless one is given."""

from __future__ import annotations

import uuid
from typing import Any

SUPERVISOR = {"name": "OpenShell Sandbox Supervisor", "vendor_name": "OpenShell"}
GATEWAY = {"name": "OpenShell Gateway", "vendor_name": "OpenShell"}


def _metadata(product: dict[str, str], uid: str | None, **more: Any) -> dict[str, Any]:
    return {
        "version": "1.8.0",
        "product": {**product, "version": "0.1.10"},
        "uid": uid or str(uuid.uuid4()),
        **more,
    }


def _device(sandbox_uid: str, sandbox_name: str) -> dict[str, Any]:
    return {
        "hostname": "sandbox-host",
        "type_id": 99,
        "type": "Sandbox",
        "os": {"name": "Linux", "type_id": 200, "type": "Linux"},
        "container": {"name": sandbox_name, "uid": sandbox_uid},
    }


def network(
    sandbox_uid: str,
    *,
    denied: bool = True,
    host: str = "denied.example.com",
    port: int = 443,
    binary: str = "/usr/bin/curl",
    uid: str | None = None,
    sandbox_name: str = "agent-1",
) -> dict[str, Any]:
    """A Network Activity: Open, denied by the policy or allowed by a rule."""
    record: dict[str, Any] = {
        "class_uid": 4001,
        "class_name": "Network Activity",
        "category_uid": 4,
        "activity_id": 1,
        "activity_name": "Open",
        "type_uid": 400101,
        "time": 1796000000000,
        "metadata": _metadata(SUPERVISOR, uid, profiles=["container", "host"]),
        "device": _device(sandbox_uid, sandbox_name),
        "dst_endpoint": {"domain": host, "ip": "198.51.100.7", "port": port},
        "actor": {
            "process": {
                "name": binary,
                "pid": 4242,
                "cmd_line": f"{binary} -H 'x-api-key: k'",
            }
        },
    }
    if denied:
        record.update(
            severity_id=3,
            severity="Medium",
            status_id=2,
            status="Failure",
            status_detail="transparent_tcp_policy_denied",
            message="Transparent TCP denied before relay",
            action_id=2,
            action="Denied",
            disposition_id=2,
            disposition="Blocked",
        )
    else:
        record.update(
            severity_id=1,
            severity="Informational",
            status_id=1,
            status="Success",
            message=f"CONNECT allowed {host}:{port}",
            action_id=1,
            action="Allowed",
            disposition_id=1,
            disposition="Allowed",
            firewall_rule={"name": "abi_org_0123456789abcdef", "type": "opa"},
        )
    return record


def http_denied(sandbox_uid: str, *, uid: str | None = None) -> dict[str, Any]:
    """An HTTP Activity refused by an L7 rule."""
    return {
        "class_uid": 4002,
        "class_name": "HTTP Activity",
        "activity_id": 3,
        "time": 1796000000000,
        "severity_id": 3,
        "severity": "Medium",
        "status_id": 2,
        "status_detail": "l7_policy_denied",
        "action_id": 2,
        "action": "Denied",
        "metadata": _metadata(SUPERVISOR, uid, correlation_uid=str(uuid.uuid4())),
        "device": _device(sandbox_uid, "agent-1"),
        "http_request": {
            "http_method": "POST",
            "url": {
                "scheme": "https",
                "hostname": "api.example.com",
                "path": "/v1/items",
                "query_string": "token=abc",
                "port": 443,
            },
        },
        "actor": {"process": {"name": "/usr/bin/python3", "pid": 77}},
        "firewall_rule": {"name": "abi_ws_00112233aabbccdd", "type": "opa"},
    }


def config(
    sandbox_uid: str,
    *,
    state: str = "loaded",
    failed: bool = False,
    uid: str | None = None,
    **unmapped: Any,
) -> dict[str, Any]:
    """A Device Config State Change of a supervisor."""
    if state == "loaded" and not unmapped and not failed:
        unmapped = {"policy_hash": "0cc0c2b525573c07"}
    return {
        "class_uid": 5019,
        "class_name": "Device Config State Change",
        "activity_id": 1,
        "time": 1796000000000,
        "severity_id": 3 if failed else 1,
        "status_id": 2 if failed else 1,
        "state_id": 99 if failed else 2,
        "state": "failed" if failed else state,
        "metadata": _metadata(SUPERVISOR, uid),
        "device": _device(sandbox_uid, "agent-1"),
        "unmapped": unmapped,
        "message": "Policy reloaded successfully",
    }


def authentication_failure(
    sandbox_uid: str, *, reason: str = "stale_identity", uid: str | None = None
) -> dict[str, Any]:
    """The gateway refused a sandbox's credential (Authentication, Failure)."""
    return {
        "class_uid": 3002,
        "class_name": "Authentication",
        "activity_id": 1,
        "time": 1796000000000,
        "severity_id": 3,
        "status_id": 2,
        "status": "Failure",
        "status_detail": reason,
        "auth_protocol_id": 99,
        "auth_protocol": "sandbox_jwt",
        "action_id": 2,
        "action": "Denied",
        "metadata": _metadata(GATEWAY, uid),
        "user": {
            "type_id": 99,
            "type": "Sandbox",
            "uid": sandbox_uid,
            "name": "agent-1",
        },
        "service": {"name": "openshell-gateway"},
    }


def stale_token_failure(*, uid: str | None = None) -> dict[str, Any]:
    """The gateway refused a token whose sandbox it has no more (the
    supervisor of a deleted sandbox retries for a short time). OpenShell
    0.1.10 names no sandbox then: the principal is ``Unknown``."""
    record = authentication_failure("", uid=uid)
    record["user"] = {"name": "unknown", "type": "Unknown", "type_id": 0}
    record["http_request"] = {
        "http_method": "POST",
        "url": {"path": "/openshell.v1.OpenShell/SubmitPolicyAnalysis"},
    }
    return record


def api_call(
    identity: str,
    *,
    operation: str = "UpdateConfig",
    sandbox_uid: str | None = None,
    sandbox_name: str = "agent-1",
    workspace: str = "w-org-ws",
    admin: bool = True,
    status_id: int = 1,
    status_detail: str | None = None,
    uid: str | None = None,
    activity_id: int = 3,
    sandbox_principal: bool = False,
) -> dict[str, Any]:
    """A gateway API Activity: a change (a mutation record), or a refusal.
    ``sandbox_principal``: the call of a sandbox's supervisor, with its
    sandbox identity (``identity`` is then the sandbox id)."""
    sandbox: dict[str, Any] = {"type": "sandbox", "name": sandbox_name}
    if sandbox_uid:
        sandbox = {"type": "sandbox", "uid": sandbox_uid}
    record: dict[str, Any] = {
        "class_uid": 6003,
        "class_name": "API Activity",
        "activity_id": activity_id,
        "time": 1796000000000,
        "severity_id": 1,
        "status_id": status_id,
        "metadata": _metadata(GATEWAY, uid),
        "api": {"operation": operation, "service": {"name": "openshell.v1.OpenShell"}},
        "actor": {
            "user": (
                {"type_id": 99, "type": "Sandbox", "uid": identity}
                if sandbox_principal
                else {
                    "type_id": 2 if admin else 1,
                    "type": "Admin" if admin else "User",
                    "uid": identity,
                }
            )
        },
        "src_endpoint": {"ip": "192.0.2.10", "port": 50000},
        "resources": [{"type": "workspace", "name": workspace}, sandbox],
        "message": "mutation succeeded",
    }
    if status_detail is not None:
        record["status_detail"] = status_detail
    if status_id == 2 and status_detail is not None and ":" not in status_detail:
        record.update(action_id=2, action="Denied")
    return record
