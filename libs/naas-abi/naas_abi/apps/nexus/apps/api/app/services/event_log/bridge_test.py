from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from naas_abi.apps.nexus.apps.api.app.services.event_log.bridge import (
    ACTION_DENIED,
    ACTION_PERFORMED,
    AUTHORIZATION_WINDOW,
    InvalidFrameError,
    actions_of,
    authorization_filter,
    authorization_records,
    authorization_window,
    emits,
    platform_catalogs,
    realizing_actions,
)
from naas_abi_core.services.event.EventFilter import matches
from naas_abi_core.services.iam.catalog import ActionCatalog, ActionSpec, ResourceType

ABI = "http://ontology.naas.ai/abi/"
KV_SET = f"{ABI}keyvalue/KeyValueSet"
KV_ERROR = f"{ABI}keyvalue/KeyValueError"
KV_DELETED = f"{ABI}keyvalue/KeyValueDeleted"

KEYVALUE = ActionCatalog(
    service="keyvalue",
    version=1,
    resource_types=(ResourceType("key", "opaque", "placed"),),
    actions=(
        ActionSpec("Get", "read", ("key",)),
        ActionSpec("Set", "write", ("key",), events=(KV_SET, KV_ERROR)),
        ActionSpec("SetIfNotExists", "write", ("key",), events=(KV_SET, KV_ERROR)),
        ActionSpec("Delete", "write", ("key",), events=(KV_DELETED, KV_ERROR)),
    ),
)
OTHER = ActionCatalog(
    service="cache",
    version=1,
    resource_types=(ResourceType("entry", "opaque", "placed"),),
    actions=(ActionSpec("Set", "write", ("entry",), events=(f"{ABI}cache/CacheSet",)),),
)


def test_the_actions_of_a_service_name_the_events_their_catalog_gives_them() -> None:
    actions = actions_of([OTHER, KEYVALUE], ["keyvalue"])

    assert [a["action"] for a in actions] == [
        "keyvalue:Delete",
        "keyvalue:Get",
        "keyvalue:Set",
        "keyvalue:SetIfNotExists",
    ]
    assert actions[1] == {
        "action": "keyvalue:Get",
        "service": "keyvalue",
        "name": "Get",
        "level": "read",
        "resource_types": ["key"],
        "events": [],
    }
    assert actions[2]["events"] == [KV_SET, KV_ERROR]
    # No service named: every catalog's.
    assert len(actions_of([OTHER, KEYVALUE])) == 5


def test_an_event_type_is_realized_by_every_action_naming_it() -> None:
    realized = realizing_actions([KEYVALUE, OTHER])

    assert realized[KV_SET] == ("keyvalue:Set", "keyvalue:SetIfNotExists")
    assert realized[KV_ERROR] == ("keyvalue:Delete", "keyvalue:Set", "keyvalue:SetIfNotExists")
    assert f"{ABI}keyvalue/KeyValueGot" not in realized


def test_emits_counts_each_type_once_from_the_stored_summaries() -> None:
    stored = [
        SimpleNamespace(
            event_type=KV_SET, count=12, last_seq=40, last_timestamp="2026-12-09T10:00:00+00:00"
        ),
        SimpleNamespace(event_type=f"{ABI}cache/CacheSet", count=3, last_seq=2, last_timestamp="x"),
    ]

    answer = emits([KEYVALUE, OTHER], ["keyvalue"], stored)

    assert answer["counted"] is True
    assert [(t["label"], t["service"], t["count"], t["last_at"]) for t in answer["types"]] == [
        ("KeyValueDeleted", "keyvalue", 0, None),
        ("KeyValueError", "keyvalue", 0, None),
        ("KeyValueSet", "keyvalue", 12, "2026-12-09T10:00:00+00:00"),
    ]
    assert emits([KEYVALUE], None, [], counted=False)["counted"] is False


def test_the_platform_catalogs_are_the_engines_and_nexuss_with_their_events() -> None:
    catalogs = platform_catalogs()
    services = {c.service for c in catalogs}

    assert {"keyvalue", "triple_store", "module", "iam", "nexus"} <= services
    realized = realizing_actions(catalogs)
    assert "keyvalue:Set" in realized[KV_SET]
    assert "module:UseAgent" in realized[f"{ABI}agent/AgentInvocationCompleted"]


def test_the_filter_keeps_the_action_records_of_one_trace() -> None:
    wanted = authorization_filter("t1")

    assert matches({"trace_id": "t1"}, wanted, event_type=ACTION_PERFORMED)
    assert matches({"trace_id": "t1"}, wanted, event_type=ACTION_DENIED)
    assert not matches({"trace_id": "t2"}, wanted, event_type=ACTION_PERFORMED)
    assert not matches({"trace_id": "t1"}, wanted, event_type=KV_SET)


def test_the_window_is_an_hour_either_side_of_the_event() -> None:
    since, until = authorization_window("2026-12-09T10:00:00Z")

    assert AUTHORIZATION_WINDOW.total_seconds() == 3600
    assert (since, until) == ("2026-12-09T09:00:00+00:00", "2026-12-09T11:00:00+00:00")
    assert authorization_window(None) == (None, None)
    with pytest.raises(InvalidFrameError):
        authorization_window("soon")


def _row(seq: int, event_type: str = ACTION_PERFORMED, **fields) -> SimpleNamespace:
    payload = {"trace_id": "t1", "created_at": f"2026-12-09T10:00:0{seq}+00:00", **fields}
    return SimpleNamespace(
        id=f"{ABI}event/{seq}",
        event_type=event_type,
        seq=seq,
        timestamp=f"2026-12-09T10:00:0{seq}+00:00",
        payload=json.dumps(payload).encode(),
    )


def test_the_record_of_an_action_the_type_realizes_comes_first() -> None:
    rows = [
        _row(1, action_name="nexus:PutSecret", span_id="s0", policy_id="p-nexus"),
        _row(
            2,
            action_name="keyvalue:Set",
            span_id="s9",
            resource_name="abi:keyvalue:key/a",
            outcome="performed",
            decision_reason="allow",
            policy_id="p-kv",
            statement_index=2,
            statement_sid="KvWrite",
            decided_by="user",
            policy_scope="abi:nexus:organization/o1",
            principal_id="usr_a",
            actor_id="usr_a",
            access_level="write",
            action_class=f"{ABI}action/keyvalue/Set",
        ),
        _row(3, action_name="nexus:Other", span_id="s1"),
        # A record without an action is not one of IAM's.
        _row(4, other="x"),
    ]

    records = authorization_records(rows, ["keyvalue:Set", "keyvalue:SetIfNotExists"], "s1")

    assert [(r["action"], r["match"]) for r in records] == [
        ("keyvalue:Set", "action"),
        ("nexus:Other", "span"),
        ("nexus:PutSecret", "trace"),
    ]
    assert records[0] == {
        "uri": f"{ABI}event/2",
        "type": ACTION_PERFORMED,
        "decision": "allowed",
        "action": "keyvalue:Set",
        "action_class": f"{ABI}action/keyvalue/Set",
        "access_level": "write",
        "resource": "abi:keyvalue:key/a",
        "outcome": "performed",
        "reason": "allow",
        "policy_id": "p-kv",
        "statement_index": 2,
        "statement_sid": "KvWrite",
        "decided_by": "user",
        "policy_scope": "abi:nexus:organization/o1",
        "principal_id": "usr_a",
        "actor_id": "usr_a",
        "trace_id": "t1",
        "span_id": "s9",
        "at": "2026-12-09T10:00:02+00:00",
        "match": "action",
    }


def test_a_denial_is_a_denied_decision_and_the_newest_comes_first_among_equals() -> None:
    rows = [
        _row(1, action_name="nexus:A"),
        _row(
            2,
            ACTION_DENIED,
            action_name="nexus:B",
            outcome="denied",
            decision_reason="explicit_deny",
        ),
    ]

    records = authorization_records(rows, [], None)

    assert [(r["action"], r["decision"], r["match"]) for r in records] == [
        ("nexus:B", "denied", "trace"),
        ("nexus:A", "allowed", "trace"),
    ]
    assert authorization_records(rows, [], None, limit=1)[0]["action"] == "nexus:B"
