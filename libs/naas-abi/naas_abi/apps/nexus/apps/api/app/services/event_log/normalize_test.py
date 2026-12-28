"""The shared reading of a stored event (#2136): type, label, category, outcome, time,
scope and, above all, whom it is attributed to."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime

import pytest
from naas_abi.apps.nexus.apps.api.app.services.event_log.normalize import (
    ACTION_DENIED,
    ACTION_PERFORMED,
    NEXUS_NAMESPACE,
    OPEN_SESSION,
    SIGN_IN,
    SIGN_OUT,
    TRACKER_TYPE,
    attribute,
    humanize,
    normalize,
    split_type_key,
    type_key,
)

ABI = "http://ontology.naas.ai/abi/"
ALICE = "usr_alice"
BOB = "usr_bob"


@dataclass
class Stored:
    event_type: str
    payload: bytes
    id: str = "http://ontology.naas.ai/abi/rec-1"
    seq: int = 7
    timestamp: str = "2026-12-21T10:15:00.123456+00:00"


def stored(event_type: str, **payload) -> Stored:
    return Stored(event_type=event_type, payload=json.dumps(payload).encode())


def tracker(**fields) -> Stored:
    inner = {"event_id": "e-1", "event_name": "page_viewed", **fields.pop("inner", {})}
    return stored(
        TRACKER_TYPE,
        actor_id="api",
        actor_user_id=None,
        triggered_via="api",
        payload_json=json.dumps(inner),
        **fields,
    )


def test_tracker_event_is_the_ingested_users_ui_fact() -> None:
    event = normalize(
        tracker(
            event_name="page_viewed",
            user_id=ALICE,
            workspace_id="ws-1",
            organization_id="org-1",
            page_path="/workspace/ws-1/home",
        )
    )
    assert event is not None
    assert (event.user_id, event.attribution) == (ALICE, "telemetry")
    assert (event.category, event.kind, event.label) == (
        "interaction",
        "page_viewed",
        "Page viewed",
    )
    assert (event.workspace_id, event.organization_id) == ("ws-1", "org-1")
    assert event.page_path == "/workspace/ws-1/home"
    assert event.type_key == f"{TRACKER_TYPE}|page_viewed"
    # The log's publication time, not the browser's.
    assert event.timestamp == datetime(2026, 12, 21, 10, 15, 0, 123456)


def test_tracker_properties_cannot_name_a_scope_or_an_actor() -> None:
    """A browser may send any property: none of them moves the event elsewhere."""
    event = normalize(
        tracker(
            user_id=ALICE,
            workspace_id="ws-1",
            inner={
                "target_workspace_id": "ws-other",
                "actor_container": "abi:nexus:organization/org-x/nexus:workspace/ws-x",
                "target_organization_id": "org-x",
                "actor_id": BOB,
                "actor_user_id": BOB,
            },
        )
    )
    assert event is not None
    assert (event.user_id, event.workspace_id, event.organization_id) == (ALICE, "ws-1", None)


def test_tracker_event_recorded_before_its_columns_reads_its_payload() -> None:
    event = normalize(
        tracker(inner={"user_id": ALICE, "workspace_id": "ws-2", "event_name": "login"})
    )
    assert event is not None
    assert (event.user_id, event.workspace_id, event.kind) == (ALICE, "ws-2", "login")


def test_tracker_event_with_no_user_is_attributed_to_no_one() -> None:
    event = normalize(tracker())
    assert event is not None and event.user_id is None


def test_identity_sign_in_appended_by_nexus_is_the_signed_in_person() -> None:
    event = normalize(
        stored(SIGN_IN, actor_id="api", user_id=ALICE, subject="u_idp", outcome="signed_in")
    )
    assert event is not None
    assert (event.user_id, event.attribution) == (ALICE, "identity")
    assert (event.category, event.outcome, event.service) == ("activity", "success", "identity")
    assert event.label == "Sign-in"


def test_identity_failed_sign_in_is_a_failure() -> None:
    event = normalize(stored(SIGN_IN, actor_id="api", user_id=ALICE, outcome="failed"))
    assert event is not None and event.outcome == "failure"


def test_identity_event_another_person_appended_is_not_attributed() -> None:
    """Only a first-party account, or the person themself, says who signed in."""
    assert attribute(SIGN_IN, {"actor_id": BOB, "user_id": ALICE}) == (None, "none")
    assert attribute(SIGN_OUT, {"actor_id": ALICE, "user_id": ALICE}) == (ALICE, "identity")


def test_nexus_session_is_its_own_fact_beside_the_identity_exchange() -> None:
    """The identity exchange and the Nexus session it may open are two records, each
    attributed to the person, with their own type."""
    exchange = normalize(stored(SIGN_IN, actor_id="api", user_id=ALICE, outcome="signed_in"))
    session = normalize(
        stored(OPEN_SESSION, actor_id="api", user_id=ALICE, provider="builtin", method="code")
    )
    assert exchange is not None and session is not None
    assert (session.user_id, session.service, session.label) == (ALICE, "nexus", "Session opened")
    assert exchange.event_type != session.event_type


def test_call_made_for_a_person_is_theirs() -> None:
    event = normalize(
        stored(
            f"{ABI}object_storage/ObjectPut",
            actor_id=ALICE,
            actor_user_id=ALICE,
            actor_container="abi:nexus:organization/org-1/nexus:workspace/ws-1",
        )
    )
    assert event is not None
    assert (event.user_id, event.attribution) == (ALICE, "actor")
    assert (event.workspace_id, event.organization_id) == ("ws-1", "org-1")
    assert (event.service, event.category, event.label) == (
        "object_storage",
        "activity",
        "Object put",
    )


def test_admin_changing_another_account_is_the_admins_not_the_subjects() -> None:
    event = normalize(
        stored(
            f"{NEXUS_NAMESPACE}UpdateUser",
            actor_id=BOB,
            actor_user_id=BOB,
            target_user_id=ALICE,
            created_for=[f"{NEXUS_NAMESPACE}person/{ALICE}"],
        )
    )
    assert event is not None and event.user_id == BOB


def test_change_with_no_actor_is_attributed_to_no_one_even_with_a_subject() -> None:
    event = normalize(stored(f"{NEXUS_NAMESPACE}UpdateUser", actor_id=None, target_user_id=ALICE))
    assert event is not None and event.user_id is None


@pytest.mark.parametrize(
    "payload",
    [
        # A service account's own work.
        {"actor_id": "sa_01module", "actor_user_id": ""},
        # Nexus's account at boot or for configuration.
        {"actor_id": "api", "actor_user_id": None, "triggered_via": "configuration"},
        # An author label with no user (a module's job): the principal differs.
        {"actor_id": "sa_01module", "actor_user_id": "florent"},
        {"actor_id": "api", "actor_user_id": "api"},
        {},
    ],
)
def test_service_and_system_work_is_attributed_to_no_one(payload: dict) -> None:
    event = normalize(stored(f"{ABI}triple_store/TriplesInserted", **payload))
    assert event is not None and event.user_id is None


def test_iam_decision_for_a_delegated_user_is_an_access_record() -> None:
    denied = normalize(
        stored(
            ACTION_DENIED,
            actor_id=ALICE,
            actor_user_id=ALICE,
            principal_id="api",
            action_name="nexus:GetOrganization",
            resource_name="abi:nexus:organization/org-1",
            outcome="not_found",
        )
    )
    performed = normalize(
        stored(
            ACTION_PERFORMED,
            actor_id=ALICE,
            actor_user_id=ALICE,
            principal_id="api",
            action_name="nexus:CreateConversation",
            resource_name="abi:nexus:organization/org-1/nexus:workspace/ws-1/nexus:conversation/c-1",
            outcome="performed",
        )
    )
    assert denied is not None and performed is not None
    # No container on IAM's records: the resource they decided on names the scope.
    assert (denied.workspace_id, denied.organization_id) == (None, "org-1")
    assert (performed.workspace_id, performed.organization_id) == ("ws-1", "org-1")
    assert (denied.user_id, denied.category, denied.outcome) == (ALICE, "access", "denied")
    assert (denied.kind, denied.label) == ("nexus:GetOrganization", "Get organization")
    assert (performed.outcome, performed.label) == ("success", "Create conversation")


def test_kernel_effects_are_system_and_errors_are_failures() -> None:
    schema = normalize(stored(f"{ABI}triple_store/SchemaLoaded"))
    error = normalize(stored(f"{ABI}bus/BusError", actor_id=ALICE, actor_user_id=ALICE))
    assert schema is not None and schema.category == "system"
    assert error is not None and (error.category, error.outcome) == ("system", "failure")


def test_unknown_module_type_is_activity_with_its_own_label() -> None:
    event = normalize(
        stored(
            "http://example.com/modules/billing/InvoiceIssued",
            actor_id=ALICE,
            actor_user_id=ALICE,
        )
    )
    assert event is not None
    assert (event.category, event.label, event.service) == (
        "activity",
        "Invoice issued",
        "platform",
    )


def test_another_organizations_workspace_is_kept_as_recorded() -> None:
    event = normalize(
        stored(
            f"{NEXUS_NAMESPACE}CreateWorkspace",
            actor_id=ALICE,
            actor_user_id=ALICE,
            target_workspace_id="ws-9",
            target_organization_id="org-9",
        )
    )
    assert event is not None and (event.workspace_id, event.organization_id) == ("ws-9", "org-9")


@pytest.mark.parametrize(
    "record",
    [
        Stored(event_type="", payload=b"{}"),
        Stored(event_type=TRACKER_TYPE, payload=b"{}", id=""),
        Stored(event_type=TRACKER_TYPE, payload=b"{}", timestamp="not a time"),
    ],
)
def test_unreadable_records_are_none(record: Stored) -> None:
    assert normalize(record) is None


def test_unreadable_payload_is_an_empty_one() -> None:
    event = normalize(Stored(event_type=f"{ABI}email/EmailSent", payload=b"\xff not json"))
    assert event is not None and event.user_id is None


def test_type_keys_round_trip() -> None:
    assert type_key(TRACKER_TYPE, "page_viewed") == f"{TRACKER_TYPE}|page_viewed"
    assert split_type_key(f"{TRACKER_TYPE}|page_viewed") == (TRACKER_TYPE, "page_viewed")
    assert split_type_key(SIGN_IN) == (SIGN_IN, "")


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("CreateWorkspace", "Create workspace"),
        ("page_viewed", "Page viewed"),
        ("SignIn", "Sign in"),
        ("ObjectPut", "Object put"),
    ],
)
def test_humanize(name: str, expected: str) -> None:
    assert humanize(name) == expected


def test_only_iam_records_take_their_scope_from_a_resource_name() -> None:
    event = normalize(
        stored(
            f"{ABI}object_storage/ObjectPut",
            actor_id=ALICE,
            actor_user_id=ALICE,
            resource_name="abi:nexus:organization/org-9/nexus:workspace/ws-9",
        )
    )
    assert event is not None and (event.workspace_id, event.organization_id) == (None, None)
