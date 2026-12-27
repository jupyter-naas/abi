from datetime import UTC, datetime

from google.protobuf import json_format
from naas_abi_core.services.activity_log.ActivityLogPort import ActivityEvent
from naas_abi_core.services.activity_log.adapters.activity_log_stream_codec import (
    activity_frames,
    decode_events,
    event_to_pb,
    pb_to_event,
)


def _event(seq: int, pad: int = 0) -> ActivityEvent:
    return ActivityEvent(
        actor_id="user:1",
        event_type="http.request",
        timestamp=datetime(2026, 10, 4, 12, 30, tzinfo=UTC),
        correlation_id=f"req-{seq}" if seq % 2 else None,
        attributes={"seq": seq, "nested": {"a": [1, 2]}, "pad": "p" * pad},
        seq=seq,
    )


def test_events_cross_the_wire_in_bounded_frames():
    events = [_event(seq, pad=500) for seq in range(1, 2_001)]

    frames = list(activity_frames(iter(events), frame_bytes=64 * 1024))

    assert len(frames) > 1 and all(len(frame) < 2 * 64 * 1024 for frame in frames)
    assert [event for frame in frames for event in decode_events(frame)] == events


def test_no_events_no_frames():
    assert list(activity_frames(iter(()))) == []


def test_attributes_come_back_as_protobuf_s_own_conversion_gives_them():
    attributes = {
        "text": "é",
        "whole": 200.0,
        "fraction": 1.5,
        "negative": -3,
        "flag": True,
        "none": None,
        "empty": {},
        "list": [1, "a", None, [False], {"k": 2.0}],
    }
    pb = event_to_pb(ActivityEvent(actor_id="a", event_type="x", attributes=attributes))

    read = pb_to_event(pb).attributes

    # repr: 200 and 200.0, or 1 and True, are equal but not the same value.
    assert repr(sorted(read.items())) == repr(
        sorted(json_format.MessageToDict(pb.attributes).items())
    )
