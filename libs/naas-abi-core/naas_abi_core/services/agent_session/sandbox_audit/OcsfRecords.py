"""OpenShell's OCSF records: which ones are decisions, and what ABI keeps of them.

A pure module (no adapter, no I/O). ``parse`` reads one record (the JSON body
of an OTLP log record, OCSF 1.8.0), ``classify`` says which activity log event
it is, or why it is dropped, and ``attributes`` gives what the event keeps.
The table of ``classify`` is in ``agent_session/AGENTS.md``, "OpenShell's
records".

Only structured fields are kept: never the record's ``message``, a command
line, a URL path or query, a header, or a setting's value.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from typing import Any

# -- OCSF 1.8.0 ---------------------------------------------------------------------------

CLASS_BASE = 0
CLASS_PROCESS = 1007
CLASS_FINDING = 2004
CLASS_AUTHENTICATION = 3002
CLASS_NETWORK = 4001
CLASS_HTTP = 4002
CLASS_SSH = 4007
CLASS_CONFIG = 5019
CLASS_LIFECYCLE = 6002
CLASS_API = 6003

STATUS_SUCCESS = 1
STATUS_FAILURE = 2
ACTION_ALLOWED = 1
ACTION_DENIED = 2
USER_TYPE_USER = 1  # a person (OIDC), or an mTLS client that is no operator
USER_TYPE_ADMIN = 2  # an mTLS operator of the gateway
#: An ABI identity with this prefix is a plain mTLS client (the gateway names
#: its calls ``User``); without it, an mTLS operator (``Admin``).
USER_IDENTITY_PREFIX = "user:"
ACTIVITY_READ = 2  # API Activity: a read, which changes nothing

PRODUCT_GATEWAY = "OpenShell Gateway"

#: The reasons of the gateway's authorization denials (API Activity).
AUTHORIZATION_REASONS = frozenset(
    {
        "method_not_permitted",
        "unknown_method",
        "missing_role",
        "missing_scope",
        "cross_sandbox",
        "not_workspace_member",
        "insufficient_workspace_role",
        "platform_admin_required",
        "operator_required",
        "extension_service_not_selected",
    }
)
STALE_IDENTITY = "stale_identity"
SANDBOX_JWT = "sandbox_jwt"
#: The ``state`` of the Config records that ABI keeps when they did not fail.
POLICY_LOADED_STATE = "loaded"
SETTING_STATES = frozenset({"updated", "enabled", "disabled"})

# -- the activity log's event types -------------------------------------------------------

NETWORK_DENIED = "sandbox.network.denied"
HTTP_DENIED = "sandbox.http.denied"
POLICY_LOADED = "sandbox.policy.loaded"
SETTING_CHANGED = "sandbox.setting.changed"
CONFIG_FAILED = "sandbox.config.failed"
AUTHENTICATION_FAILED = "sandbox.authentication.failed"
GATEWAY_DENIED = "sandbox.gateway.denied"
GATEWAY_CHANGE = "sandbox.gateway.change_outside_abi"
#: The gateway lost records before this batch (OpenShell's gap record).
AUDIT_GAP = "sandbox.audit.gap"

EVENT_TYPES = (
    NETWORK_DENIED,
    HTTP_DENIED,
    POLICY_LOADED,
    SETTING_CHANGED,
    CONFIG_FAILED,
    AUTHENTICATION_FAILED,
    GATEWAY_DENIED,
    GATEWAY_CHANGE,
    AUDIT_GAP,
)

# -- why a record is dropped ---------------------------------------------------------------

ALLOWED = "allowed"  # an allowed connection or request
NOT_A_DECISION = "not_a_decision"  # a class or a record that is no decision
DELETED_SANDBOX = "deleted_sandbox"  # the retries of a deleted sandbox's supervisor
ABI_IDENTITY = "abi_identity"  # ABI's own call: ABI records it with the person
NO_CHANGE = "no_change"  # a gateway call that failed, read or changed nothing
SANDBOX_CALL = (
    "sandbox_call"  # a supervisor's own gateway call, with its sandbox identity
)

#: The longest text value an event keeps.
MAX_TEXT = 300
#: The most resources of a gateway record that an event names.
MAX_RESOURCES = 8


class InvalidRecordError(ValueError):
    """The body is not an OCSF record: refused (an OTLP partial success)."""


def _text(value: Any) -> str:
    if value is None or isinstance(value, (dict, list)):
        return ""
    return str(value)[:MAX_TEXT]


#: An integer as OCSF writes it: ASCII digits only (no "--1", no "²").
_INTEGER = re.compile(r"-?[0-9]{1,18}")


def _int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and _INTEGER.fullmatch(value.strip()):
        return int(value.strip())
    return None


def _object(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


@dataclass(frozen=True)
class OcsfRecord:
    """One OCSF record, as OpenShell exports it. ``otlp_attributes``: the
    attributes of its OTLP log record and of its resource (``openshell.sandbox.id``)."""

    data: Mapping[str, Any]
    otlp_attributes: Mapping[str, Any] = field(default_factory=dict)

    def _get(self, *path: str) -> Any:
        value: Any = self.data
        for key in path:
            value = _object(value).get(key)
        return value

    @property
    def uid(self) -> str:
        return _text(self._get("metadata", "uid")) or _text(
            self.otlp_attributes.get("ocsf.metadata.uid")
        )

    @property
    def class_uid(self) -> int:
        found = _int(self.data.get("class_uid"))
        return found if found is not None else -1

    @property
    def activity_id(self) -> int | None:
        return _int(self.data.get("activity_id"))

    @property
    def status_id(self) -> int | None:
        return _int(self.data.get("status_id"))

    @property
    def status_detail(self) -> str:
        return _text(self.data.get("status_detail"))

    @property
    def denied(self) -> bool:
        return (
            _int(self.data.get("action_id")) == ACTION_DENIED
            or self.data.get("action") == "Denied"
        )

    @property
    def allowed(self) -> bool:
        return (
            _int(self.data.get("action_id")) == ACTION_ALLOWED
            or self.data.get("action") == "Allowed"
        )

    @property
    def from_gateway(self) -> bool:
        return self._get("metadata", "product", "name") == PRODUCT_GATEWAY

    @property
    def principal(self) -> Mapping[str, Any]:
        """Who acted: ``actor.user`` (API Activity) or ``user`` (Authentication)."""
        if self.class_uid == CLASS_AUTHENTICATION:
            return _object(self.data.get("user"))
        return _object(self._get("actor", "user"))

    @property
    def resources(self) -> list[Mapping[str, Any]]:
        found = self.data.get("resources")
        return [_object(r) for r in found] if isinstance(found, list) else []

    def resource(self, kind: str) -> Mapping[str, Any]:
        for resource in self.resources:
            if resource.get("type") == kind:
                return resource
        return {}

    @property
    def sandbox_uid(self) -> str:
        """The gateway's id of the sandbox the record is about, or ''."""
        for found in (
            self._get("device", "container", "uid"),  # supervisor records
            self._get("unmapped", "sandbox_id"),  # gateway records
            self.otlp_attributes.get("openshell.sandbox.id"),
        ):
            if _text(found):
                return _text(found)
        principal = self.principal
        if principal.get("type") == "Sandbox" and _text(principal.get("uid")):
            return _text(principal.get("uid"))
        return _text(self.resource("sandbox").get("uid"))

    @property
    def sandbox_name(self) -> str:
        """The sandbox's name, when the record names it and not its id."""
        for found in (
            self._get("device", "container", "name"),
            self._get("unmapped", "sandbox_name"),
            self.resource("sandbox").get("name"),
        ):
            if _text(found):
                return _text(found)
        return ""

    @property
    def gateway_workspace(self) -> str:
        """The gateway's workspace of a gateway API record, or ''."""
        return _text(self.resource("workspace").get("name"))


def parse(
    body: str | bytes, otlp_attributes: Mapping[str, Any] | None = None
) -> OcsfRecord:
    """The record in an OTLP log record's body (OCSF JSON); ``InvalidRecordError``
    when it is not one (no object, no ``class_uid``, no ``metadata.uid``)."""
    try:
        data = json.loads(body)
    except (TypeError, ValueError, UnicodeDecodeError) as exc:
        raise InvalidRecordError("The body is not JSON") from exc
    if not isinstance(data, dict):
        raise InvalidRecordError("The body is not a JSON object")
    record = OcsfRecord(data=data, otlp_attributes=dict(otlp_attributes or {}))
    if _int(data.get("class_uid")) is None:
        raise InvalidRecordError("The record has no class_uid")
    if not record.uid:
        raise InvalidRecordError("The record has no metadata.uid")
    return record


@dataclass(frozen=True)
class Decision:
    """What ABI does with a record: the activity log event type, or None and
    ``dropped`` (why)."""

    event_type: str | None
    dropped: str = ""

    @property
    def kept(self) -> bool:
        return self.event_type is not None


def _keep(event_type: str) -> Decision:
    return Decision(event_type=event_type)


def _drop(why: str) -> Decision:
    return Decision(event_type=None, dropped=why)


def is_abi(principal: Mapping[str, Any], abi_identities: Collection[str]) -> bool:
    """Whether a gateway record's actor is ABI: an ``Admin`` (an mTLS
    operator) whose ``uid`` is one of ``abi_identities``, or a ``User`` whose
    ``uid`` is one with the ``user:`` prefix (a plain mTLS client: a gateway
    with the Docker driver and no OIDC, where ABI is no operator)."""
    uid = _text(principal.get("uid"))
    if not uid:
        return False
    kind = _int(principal.get("type_id"))
    if kind == USER_TYPE_ADMIN:
        return uid in abi_identities
    if kind == USER_TYPE_USER:
        return USER_IDENTITY_PREFIX + uid in abi_identities
    return False


def classify(
    record: OcsfRecord,
    *,
    abi_identities: Collection[str],
    stale_retry: Callable[[str], bool] = lambda uid: False,
) -> Decision:
    """Keep the decisions: denied connections and requests, policy and
    setting changes, failed configurations, failed authentications, the
    gateway's authorization denials and the changes made through the gateway
    by another identity than ABI's (``abi_identities``: the subjects of ABI's
    mTLS certificates, see ``is_abi``). ``stale_retry(uid)``: whether a
    ``stale_identity`` failure is one of the short retries of a sandbox that
    ABI deleted (``uid``: the sandbox it names, or "" when it names none:
    OpenShell 0.1.10 names no sandbox in the failures of a deleted sandbox's
    token, its principal is ``Unknown``). Asked only for such a failure; it
    counts the retry (see ``SandboxDirectory.stale_retry``)."""
    cls = record.class_uid
    if cls in (CLASS_NETWORK, CLASS_HTTP):
        if record.denied:
            return _keep(NETWORK_DENIED if cls == CLASS_NETWORK else HTTP_DENIED)
        return _drop(ALLOWED if record.allowed else NOT_A_DECISION)
    if cls == CLASS_CONFIG:
        if record.status_id == STATUS_FAILURE:
            return _keep(CONFIG_FAILED)
        state = _text(record.data.get("state")).lower()
        unmapped = _object(record.data.get("unmapped"))
        if state == POLICY_LOADED_STATE and "policy_hash" in unmapped:
            return _keep(POLICY_LOADED)
        if state in SETTING_STATES and "key" in unmapped:
            return _keep(SETTING_CHANGED)
        return _drop(NOT_A_DECISION)
    if cls == CLASS_AUTHENTICATION:
        if record.status_id != STATUS_FAILURE:
            return _drop(NOT_A_DECISION)  # a logon
        principal = record.principal
        if record.status_detail == STALE_IDENTITY:
            if principal.get("type") == "Sandbox" and record.sandbox_uid:
                if stale_retry(record.sandbox_uid):
                    return _drop(DELETED_SANDBOX)
            elif (
                _text(record.data.get("auth_protocol")) == SANDBOX_JWT
                and not record.sandbox_uid
                and not _text(principal.get("uid"))
                and stale_retry("")
            ):
                return _drop(DELETED_SANDBOX)
        return _keep(AUTHENTICATION_FAILED)
    if cls == CLASS_API:
        if not record.from_gateway:
            # A supervisor's API Activity (an inference request): its refusals.
            if record.denied:
                return _keep(HTTP_DENIED)
            return _drop(ALLOWED if record.allowed else NOT_A_DECISION)
        principal = record.principal
        if is_abi(principal, abi_identities):
            return _drop(ABI_IDENTITY)
        if (
            record.status_id == STATUS_FAILURE
            and record.status_detail in AUTHORIZATION_REASONS
        ):
            return _keep(GATEWAY_DENIED)
        if principal.get("type") == "Sandbox":
            # The supervisor's own call (its config, its status): not a change
            # made outside ABI. Its refusals are kept above.
            return _drop(SANDBOX_CALL)
        if record.activity_id == ACTIVITY_READ:
            return _drop(NO_CHANGE)
        if record.status_id == STATUS_SUCCESS and not record.status_detail.startswith(
            "no_op:"
        ):
            return _keep(GATEWAY_CHANGE)
        if record.status_detail == "unknown:cancelled":
            return _keep(GATEWAY_CHANGE)  # it may have applied
        return _drop(NO_CHANGE)
    return _drop(NOT_A_DECISION)


def _endpoint(record: OcsfRecord) -> tuple[str, int | None]:
    """The host and port a connection or a request went to."""
    endpoint = _object(record.data.get("dst_endpoint"))
    host = _text(endpoint.get("domain")) or _text(endpoint.get("hostname"))
    port = _int(endpoint.get("port"))
    url = _object(_object(record.data.get("http_request")).get("url"))
    if not host:
        host = _text(url.get("hostname"))
    if port is None:
        port = _int(url.get("port"))
    if not host:
        host = _text(endpoint.get("ip"))
    return host, port


def attributes(record: OcsfRecord, decision: Decision) -> dict[str, Any]:
    """What the activity log event keeps of the record (no sandbox or owner:
    the receiver adds them). No credential, header, message or value."""
    data = record.data
    found: dict[str, Any] = {
        "ocsf_uid": record.uid,
        "ocsf_class": record.class_uid,
        "ocsf_class_name": _text(data.get("class_name")),
        "ocsf_activity": record.activity_id,
        "severity": _text(data.get("severity")),
    }
    if record.status_detail:
        found["status_detail"] = record.status_detail
    correlation = _text(_object(data.get("metadata")).get("correlation_uid"))
    if correlation:
        found["correlation_uid"] = correlation
    if decision.event_type in (NETWORK_DENIED, HTTP_DENIED):
        host, port = _endpoint(record)
        found["host"] = host
        found["port"] = port
        process = _object(_object(data.get("actor")).get("process"))
        found["binary"] = _text(process.get("name")) or _text(
            _object(process.get("file")).get("path")
        )
        rule = _object(data.get("firewall_rule"))
        if rule:
            found["rule"] = _text(rule.get("name"))
        method = _object(data.get("http_request")).get("http_method")
        if method:
            found["http_method"] = _text(method)
    elif decision.event_type in (POLICY_LOADED, SETTING_CHANGED, CONFIG_FAILED):
        unmapped = _object(data.get("unmapped"))
        found["state"] = _text(data.get("state"))
        for key, name in (
            ("policy_hash", "policy_hash"),
            ("global_version", "global_policy_version"),
            ("version", "policy_version"),
            ("key", "setting"),
        ):
            if key in unmapped:
                found[name] = _text(unmapped.get(key))
    elif decision.event_type in (AUTHENTICATION_FAILED, GATEWAY_DENIED, GATEWAY_CHANGE):
        principal = record.principal
        found["identity"] = _text(principal.get("uid"))
        found["identity_type"] = _text(principal.get("type"))
        if decision.event_type == AUTHENTICATION_FAILED:
            found["auth_protocol"] = _text(data.get("auth_protocol"))
        else:
            found["operation"] = _text(_object(data.get("api")).get("operation"))
            found["resources"] = [
                f"{_text(r.get('type'))}:{_text(r.get('name')) or _text(r.get('uid'))}"
                for r in record.resources[:MAX_RESOURCES]
            ]
    return found
