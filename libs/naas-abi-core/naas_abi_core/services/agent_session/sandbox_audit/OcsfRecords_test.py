"""The filter of OpenShell's OCSF records (the table in ``AGENTS.md``) and what
an event keeps of a record, on synthetic records."""

from __future__ import annotations

import json

import pytest

from naas_abi_core.services.agent_session.sandbox_audit import OcsfRecords
from naas_abi_core.services.agent_session.sandbox_audit.OcsfRecords import (
    ABI_IDENTITY,
    ALLOWED,
    AUTHENTICATION_FAILED,
    CONFIG_FAILED,
    DELETED_SANDBOX,
    GATEWAY_CHANGE,
    GATEWAY_DENIED,
    HTTP_DENIED,
    NETWORK_DENIED,
    NO_CHANGE,
    NOT_A_DECISION,
    POLICY_LOADED,
    SANDBOX_CALL,
    SETTING_CHANGED,
    InvalidRecordError,
    classify,
    parse,
)
from naas_abi_core.services.agent_session.testing import ocsf_samples as samples

SANDBOX = "6b1f2c3d-0000-4000-8000-000000000001"
GONE = "6b1f2c3d-0000-4000-8000-0000000000ff"
ABI = "abi-gateway-client"


def decide(data: dict) -> OcsfRecords.Decision:
    return classify(
        parse(json.dumps(data)),
        abi_identities={ABI},
        stale_retry=lambda uid: uid == GONE,
    )


@pytest.mark.parametrize(
    ("data", "event_type", "dropped"),
    [
        (samples.network(SANDBOX), NETWORK_DENIED, ""),
        (samples.network(SANDBOX, denied=False), None, ALLOWED),
        (samples.http_denied(SANDBOX), HTTP_DENIED, ""),
        (samples.config(SANDBOX), POLICY_LOADED, ""),
        (
            samples.config(SANDBOX, state="updated", key="ocsf_json_enabled"),
            SETTING_CHANGED,
            "",
        ),
        (samples.config(SANDBOX, failed=True, version=3), CONFIG_FAILED, ""),
        (
            samples.config(SANDBOX, state="detected", policy_changed=True),
            None,
            NOT_A_DECISION,
        ),
        (samples.config(SANDBOX, state="enabled"), None, NOT_A_DECISION),  # Landlock
        (samples.authentication_failure(GONE), None, DELETED_SANDBOX),
        (samples.authentication_failure(SANDBOX), AUTHENTICATION_FAILED, ""),
        (
            samples.authentication_failure(GONE, reason="invalid_credential"),
            AUTHENTICATION_FAILED,
            "",
        ),
        (samples.api_call(ABI), None, ABI_IDENTITY),
        (
            samples.api_call(ABI, status_id=2, status_detail="not_workspace_member"),
            None,
            ABI_IDENTITY,
        ),
        (samples.api_call("someone@example.com", admin=False), GATEWAY_CHANGE, ""),
        (
            samples.api_call(ABI, admin=False),
            GATEWAY_CHANGE,
            "",
        ),  # a user, not the operator
        (
            samples.api_call("operator-2", operation="ApproveDraftChunk"),
            GATEWAY_CHANGE,
            "",
        ),
        (
            samples.api_call("operator-2", operation="RejectDraftChunk"),
            GATEWAY_CHANGE,
            "",
        ),
        (
            samples.api_call(ABI, operation="ApproveDraftChunk"),
            None,
            ABI_IDENTITY,
        ),
        (  # a read changes nothing
            samples.api_call("operator-2", operation="GetSandbox", activity_id=2),
            None,
            NO_CHANGE,
        ),
        (  # a supervisor's own call is no change outside ABI
            samples.api_call(SANDBOX, operation="ReportStatus", sandbox_principal=True),
            None,
            SANDBOX_CALL,
        ),
        (  # ... but its refusal is kept
            samples.api_call(
                SANDBOX,
                operation="GetSandboxConfig",
                sandbox_principal=True,
                status_id=2,
                status_detail="cross_sandbox",
            ),
            GATEWAY_DENIED,
            "",
        ),
        (
            samples.api_call(
                "operator-2", status_id=0, status_detail="unknown:cancelled"
            ),
            GATEWAY_CHANGE,
            "",
        ),
        (
            samples.api_call(
                "someone", admin=False, status_id=2, status_detail="cross_sandbox"
            ),
            GATEWAY_DENIED,
            "",
        ),
        (
            samples.api_call("operator-2", status_detail="no_op:unchanged"),
            None,
            NO_CHANGE,
        ),
        (
            samples.api_call(
                "operator-2", status_id=2, status_detail="rejected:aborted"
            ),
            None,
            NO_CHANGE,
        ),
    ],
)
def test_the_filter_table(data, event_type, dropped):
    decision = decide(data)
    assert decision.event_type == event_type
    assert decision.dropped == dropped


def test_abi_as_a_plain_mtls_client_is_a_user():
    """On a gateway with the Docker driver and no OIDC, ABI's certificate is
    no operator: the gateway names its calls ``User``. ``user:<subject>``
    names that identity; the same subject as an ``Admin`` is not it."""
    identities = {f"user:{ABI}"}

    def as_user(data: dict) -> OcsfRecords.Decision:
        return classify(
            parse(json.dumps(data)), abi_identities=identities, stale_retry=bool
        )

    assert as_user(samples.api_call(ABI, admin=False)).dropped == ABI_IDENTITY
    assert as_user(samples.api_call(ABI)).event_type == GATEWAY_CHANGE
    assert (
        as_user(samples.api_call("someone", admin=False)).event_type == GATEWAY_CHANGE
    )
    assert as_user(samples.api_call("", admin=False)).event_type == GATEWAY_CHANGE


def test_a_deleted_sandbox_s_stale_token_names_no_sandbox():
    """OpenShell 0.1.10 names no sandbox in these failures: they are dropped
    when a sandbox that ABI had went a short time ago, else kept."""

    def decided(data: dict, went: bool) -> OcsfRecords.Decision:
        return classify(
            parse(json.dumps(data)),
            abi_identities={ABI},
            # A sandbox that went, and accounts for more: only for "".
            stale_retry=lambda uid: went and not uid,
        )

    stale = samples.stale_token_failure()
    assert decided(stale, True).dropped == DELETED_SANDBOX
    assert decided(stale, False).event_type == AUTHENTICATION_FAILED
    mtls = {**stale, "auth_protocol": "mtls"}
    assert decided(mtls, True).event_type == AUTHENTICATION_FAILED
    other = samples.stale_token_failure()
    other["status_detail"] = "invalid_credential"
    assert decided(other, True).event_type == AUTHENTICATION_FAILED
    named = samples.stale_token_failure()
    named["user"] = {"type": "Unknown", "type_id": 0, "uid": "someone"}
    assert decided(named, True).event_type == AUTHENTICATION_FAILED
    # A sandbox it names that is live: kept, whatever went.
    assert decided(samples.authentication_failure(SANDBOX), True).event_type == (
        AUTHENTICATION_FAILED
    )


def test_classes_that_are_no_decision_are_dropped():
    for class_uid in (0, 1007, 2004, 4007, 6002):
        data = samples.network(SANDBOX) | {"class_uid": class_uid}
        assert decide(data).dropped == NOT_A_DECISION


def test_an_authentication_success_is_dropped():
    data = samples.authentication_failure(SANDBOX) | {
        "status_id": 1,
        "status_detail": None,
    }
    assert decide(data).dropped == NOT_A_DECISION


def test_a_supervisor_api_activity_is_kept_only_when_denied():
    data = samples.api_call("x") | {"metadata": samples.network(SANDBOX)["metadata"]}
    assert decide(data).dropped == NOT_A_DECISION
    assert decide(data | {"action_id": 1, "action": "Allowed"}).dropped == ALLOWED
    assert decide(data | {"action_id": 2, "action": "Denied"}).event_type == HTTP_DENIED


def test_not_a_record_is_refused():
    for body in ("not json", "[1, 2]", json.dumps({"metadata": {"uid": "u"}})):
        with pytest.raises(InvalidRecordError):
            parse(body)
    with pytest.raises(InvalidRecordError):
        parse(json.dumps({"class_uid": 4001}))  # no metadata.uid


@pytest.mark.parametrize("bad", ["--1", "\u00b2", "1_000", " ", "1e3", "0x10"])
def test_a_bad_number_is_no_number(bad):
    # A class_uid that is no integer: the record is refused, never a ValueError.
    with pytest.raises(InvalidRecordError):
        parse(json.dumps({"class_uid": bad, "metadata": {"uid": "u"}}))
    # A port that is no integer: the record is kept, with no port.
    data = samples.network(SANDBOX)
    data["dst_endpoint"]["port"] = bad
    decision = decide(data)
    assert decision.event_type == NETWORK_DENIED
    assert OcsfRecords.attributes(parse(json.dumps(data)), decision)["port"] is None


def test_the_otlp_attribute_names_the_uid_and_the_sandbox():
    data = samples.network(SANDBOX)
    del data["device"]
    uid = data["metadata"].pop("uid")
    record = parse(
        json.dumps(data),
        {"ocsf.metadata.uid": uid, "openshell.sandbox.id": SANDBOX},
    )
    assert record.uid == uid
    assert record.sandbox_uid == SANDBOX


def test_the_sandbox_of_each_kind_of_record():
    assert parse(json.dumps(samples.network(SANDBOX))).sandbox_uid == SANDBOX
    assert (
        parse(json.dumps(samples.authentication_failure(SANDBOX))).sandbox_uid
        == SANDBOX
    )
    gateway = samples.api_call("u", sandbox_uid=SANDBOX)
    assert parse(json.dumps(gateway)).sandbox_uid == SANDBOX
    by_name = parse(json.dumps(samples.api_call("u", sandbox_name="agent-9")))
    assert (by_name.sandbox_uid, by_name.sandbox_name, by_name.gateway_workspace) == (
        "",
        "agent-9",
        "w-org-ws",
    )
    unmapped = samples.config(SANDBOX)
    del unmapped["device"]
    unmapped["unmapped"]["sandbox_id"] = SANDBOX
    assert parse(json.dumps(unmapped)).sandbox_uid == SANDBOX


def test_an_event_keeps_no_message_command_line_path_or_value():
    network = parse(json.dumps(samples.network(SANDBOX)))
    kept = OcsfRecords.attributes(network, decide(samples.network(SANDBOX)))
    assert kept["host"] == "denied.example.com"
    assert kept["port"] == 443
    assert kept["binary"] == "/usr/bin/curl"
    assert kept["ocsf_class"] == 4001
    assert kept["ocsf_uid"] == network.uid
    text = json.dumps(kept)
    assert "x-api-key" not in text
    assert "Transparent" not in text  # the message

    http = samples.http_denied(SANDBOX)
    kept = OcsfRecords.attributes(parse(json.dumps(http)), decide(http))
    assert (kept["host"], kept["port"], kept["http_method"]) == (
        "api.example.com",
        443,
        "POST",
    )
    assert kept["rule"] == "abi_ws_00112233aabbccdd"
    assert "token=abc" not in json.dumps(kept)
    assert "/v1/items" not in json.dumps(kept)

    setting = samples.config(
        SANDBOX, state="updated", key="k", old="secret-old", new="secret-new"
    )
    kept = OcsfRecords.attributes(parse(json.dumps(setting)), decide(setting))
    assert kept["setting"] == "k"
    assert "secret-old" not in json.dumps(kept)
    assert "secret-new" not in json.dumps(kept)


def test_a_change_outside_abi_names_its_identity_and_operation():
    data = samples.api_call(
        "operator-2", operation="ApproveDraftChunk", sandbox_uid=SANDBOX
    )
    kept = OcsfRecords.attributes(parse(json.dumps(data)), decide(data))
    assert kept["identity"] == "operator-2"
    assert kept["identity_type"] == "Admin"
    assert kept["operation"] == "ApproveDraftChunk"
    assert kept["resources"] == ["workspace:w-org-ws", f"sandbox:{SANDBOX}"]
