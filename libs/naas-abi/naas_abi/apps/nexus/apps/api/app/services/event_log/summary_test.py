from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest
from naas_abi.apps.nexus.apps.api.app.services.event_log.summary import (
    ABI_NAMESPACE,
    MAX_FACET_CHOICES,
    MAX_SUMMARY_EVENTS,
    InvalidFrameError,
    actor_of,
    bucket_seconds,
    frame_of,
    is_error_type,
    label_of,
    service_of,
    summarize,
    type_rows,
)

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
BUS_ERROR = "http://ontology.naas.ai/abi/bus/BusError"
KV_SET = "http://ontology.naas.ai/abi/keyvalue/KeyValueSet"
LOG = "http://ontology.naas.ai/abi/LogProcess"


@dataclass(frozen=True)
class Row:
    event_type: str
    timestamp: str
    payload: bytes


@dataclass(frozen=True)
class TypeSummary:
    event_type: str
    count: int
    last_seq: int
    last_timestamp: str


def row(event_type: str, at: datetime, **payload: str) -> Row:
    return Row(event_type, at.isoformat(), json.dumps(payload).encode())


def test_a_frame_ends_now_and_spans_a_day_by_default():
    frame = frame_of(None, None, now=NOW)
    assert (frame.since, frame.until) == (NOW - timedelta(hours=24), NOW)


def test_a_frame_reads_z_and_offsets_as_utc_and_is_capped_to_a_week():
    frame = frame_of("2026-12-08T10:00:00Z", "2026-12-08T13:00:00+01:00")
    assert frame.since_iso == "2026-12-08T10:00:00+00:00"
    assert frame.until_iso == "2026-12-08T12:00:00+00:00"
    wide = frame_of("2026-11-01T00:00:00Z", "2026-12-08T00:00:00Z")
    assert wide.until - wide.since == timedelta(days=7)


@pytest.mark.parametrize(
    ("since", "until"),
    [("yesterday", None), ("2026-12-08T12:00:00Z", "2026-12-08T11:00:00Z")],
)
def test_an_unreadable_or_reversed_frame_is_refused(since, until):
    with pytest.raises(InvalidFrameError):
        frame_of(since, until, now=NOW)


@pytest.mark.parametrize(("hours", "step"), [(1, 300), (6, 600), (12, 900), (24, 1800), (48, 3600)])
def test_the_timeline_keeps_to_48_buckets(hours, step):
    frame = frame_of((NOW - timedelta(hours=hours)).isoformat(), NOW.isoformat())
    assert bucket_seconds(frame) == step
    assert (frame.until - frame.since).total_seconds() / step <= 48


def test_a_type_names_its_service_and_errors_by_its_name():
    assert service_of(BUS_ERROR) == "bus"
    assert service_of(LOG) == "platform"
    assert service_of("urn:other:Thing") == "platform"
    # #1865: IAM's action records are iam's, though their IRI has no service segment.
    assert service_of(ABI_NAMESPACE + "ActionPerformed") == "iam"
    assert service_of(ABI_NAMESPACE + "ActionDenied") == "iam"
    assert not is_error_type(ABI_NAMESPACE + "ActionDenied")
    assert label_of(KV_SET) == "KeyValueSet"
    assert is_error_type(BUS_ERROR) and not is_error_type(KV_SET)


def test_the_actor_is_the_user_it_happened_for():
    assert actor_of({"actor_user_id": "usr_1", "user_id": "usr_2"}) == "usr_1"
    assert actor_of({"user_id": "usr_2"}) == "usr_2"
    assert actor_of({"actor_user_id": "  "}) is None


def test_the_actor_is_the_principal_id_when_the_event_names_it():
    """#1864: ``actor_id``, the call's principal id (as the activity log names
    actors), wins; a service account is an actor too."""
    assert actor_of({"actor_id": "usr_1", "actor_user_id": "usr_1", "user_id": "usr_2"}) == "usr_1"
    assert actor_of({"actor_id": "engine"}) == "engine"
    assert actor_of({"actor_id": "", "actor_user_id": "usr_3"}) == "usr_3"


def test_a_frame_sums_its_events_services_actors_errors_and_timeline():
    frame = frame_of((NOW - timedelta(hours=1)).isoformat(), NOW.isoformat())
    rows = [
        row(KV_SET, NOW - timedelta(minutes=50), actor_user_id="usr_a"),
        row(KV_SET, NOW - timedelta(minutes=49), actor_user_id="usr_a"),
        row(BUS_ERROR, NOW - timedelta(minutes=10), user_id="usr_b"),
        row(LOG, NOW - timedelta(minutes=5)),
        # Outside the frame: not counted.
        row(KV_SET, NOW - timedelta(hours=2), actor_user_id="usr_c"),
    ]
    summary = summarize(rows, frame)

    assert (summary["total"], summary["actors"], summary["errors"]) == (4, 2, 1)
    assert summary["truncated"] is False
    assert summary["bucket_seconds"] == 300
    assert summary["services"] == [
        {"service": "keyvalue", "count": 2},
        {"service": "bus", "count": 1},
        {"service": "platform", "count": 1},
    ]
    assert len(summary["timeline"]) == 12
    assert summary["timeline"][0] == {"at": frame.since_iso, "counts": {}}
    assert summary["timeline"][2]["counts"] == {"keyvalue": 2}
    assert summary["timeline"][10]["counts"] == {"bus": 1}
    assert [a["actor"] for a in summary["top_actors"]] == ["usr_a", "usr_b"]
    assert summary["top_actors"][0]["count"] == 2
    assert summary["types"][0] == {
        "event_type": KV_SET,
        "label": "KeyValueSet",
        "service": "keyvalue",
        "count": 2,
        "last_at": (NOW - timedelta(minutes=49)).isoformat(),
    }


def test_a_frame_past_the_cap_says_it_is_partial_and_bad_payloads_count_without_an_actor():
    frame = frame_of((NOW - timedelta(hours=1)).isoformat(), NOW.isoformat())
    rows = [Row(KV_SET, (NOW - timedelta(minutes=1)).isoformat(), b"not json")] * 3
    summary = summarize(rows, frame, limit=2)
    assert (summary["total"], summary["actors"], summary["truncated"]) == (2, 0, True)
    assert MAX_SUMMARY_EVENTS >= 10_000


def test_a_frame_lists_every_actor_and_workspace_it_holds_for_the_filters():
    at = NOW - timedelta(hours=1)
    rows = [
        row(
            KV_SET,
            at,
            actor_user_id=f"usr_{i % 3}",
            actor_container=f"abi:nexus:workspace/w{i % 2}",
        )
        for i in range(30)
    ]
    rows += [row(LOG, at, user_id="usr_9", target_workspace_id="w7"), row(LOG, at)]
    rows += [row(BUS_ERROR, at, actor_user_id=f"many_{i}") for i in range(MAX_FACET_CHOICES + 5)]

    facets = summarize(rows, frame_of(None, None, now=NOW))["facets"]

    assert facets["actors"][:4] == [
        {"actor": "usr_0", "count": 10},
        {"actor": "usr_1", "count": 10},
        {"actor": "usr_2", "count": 10},
        {"actor": "many_0", "count": 1},
    ]
    assert len(facets["actors"]) == MAX_FACET_CHOICES
    assert facets["workspaces"] == [
        {"workspace": "w0", "count": 15},
        {"workspace": "w1", "count": 15},
        {"workspace": "w7", "count": 1},
    ]


def test_types_join_the_registered_and_the_stored():
    rows = type_rows(
        {KV_SET: "Key value set", BUS_ERROR: "Bus error"},
        [
            TypeSummary(KV_SET, 4, 9, "2026-12-08T11:00:00+00:00"),
            TypeSummary("http://ontology.naas.ai/abi/old/Gone", 1, 2, ""),
        ],
    )
    assert [(r["label"], r["count"], r["registered"]) for r in rows] == [
        ("Bus error", 0, True),
        ("Gone", 1, False),
        ("Key value set", 4, True),
    ]
    assert rows[0]["last_at"] is None and rows[1]["last_at"] is None
    assert rows[2]["service"] == "keyvalue" and rows[2]["last_at"] == "2026-12-08T11:00:00+00:00"


def test_the_administration_changes_are_iam_s_and_the_system_app_s():
    # The records of #1866: IAM's changes under iam, the System app's under sysadmin.
    assert service_of("http://ontology.naas.ai/abi/iam/PolicyAttachmentChange") == "iam"
    assert service_of("http://ontology.naas.ai/abi/iam/AccountChange") == "iam"
    assert service_of("http://ontology.naas.ai/abi/sysadmin/ResourceReveal") == "sysadmin"
