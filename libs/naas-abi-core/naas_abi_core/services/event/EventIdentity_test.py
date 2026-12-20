"""Every published event carries who triggered it, and in which container.

Identity comes from the call's ``CallContext``, set at the API boundary (or by
the NATS primary adapter), so no service that publishes events has to plumb
it through.
"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import ClassVar

import pytest

from naas_abi_core.engine.call_context import (
    ANONYMOUS,
    CallContext,
    current_call_context,
    service_account,
    use_call_context,
    user,
)
from naas_abi_core.services.agent.context import agent_container, agent_user_id
from naas_abi_core.services.event import EventCodec
from naas_abi_core.services.event.adapters.secondary.EventSQLiteAdapter import (
    EventSQLiteAdapter,
)
from naas_abi_core.services.event.context import (
    event_actor_container,
    event_actor_user_id,
    event_author_id,
    event_triggered_via,
)
from naas_abi_core.services.event.EventService import EventService
from naas_abi_core.services.event.ontologies.modules.EventOntology import LogProcess

# The container a call is made in, as IAM names it.
WS = "abi:nexus:organization/org-1/nexus:workspace/ws-1"


class ObjectStored(LogProcess):
    _class_uri: ClassVar[str] = "http://example.org/ObjectStored"
    _property_uris: ClassVar[dict] = {"key": "http://example.org/key"}
    key: str | None = None


def _service(tmp_path) -> EventService:
    return EventService(adapter=EventSQLiteAdapter(str(tmp_path / "events.sqlite")))


def test_publish_stamps_actor_and_container_from_context(tmp_path) -> None:
    service = _service(tmp_path)
    tokens = (
        event_actor_user_id.set("usr-1"),
        event_actor_container.set(WS),
        event_triggered_via.set("api"),
    )
    try:
        service.publish(ObjectStored(key="a.txt"))
    finally:
        event_actor_user_id.reset(tokens[0])
        event_actor_container.reset(tokens[1])
        event_triggered_via.reset(tokens[2])

    [stored] = service.query()
    assert (stored.actor_user_id, stored.actor_container, stored.triggered_via) == (
        "usr-1",
        WS,
        "api",
    )


def test_publish_leaves_identity_empty_outside_a_request(tmp_path) -> None:
    service = _service(tmp_path)

    service.publish(ObjectStored(key="a.txt"))

    [stored] = service.query()
    assert stored.actor_user_id is None
    assert stored.actor_container is None
    assert stored.triggered_via is None


def test_the_author_label_names_the_actor_of_a_call_with_no_user(tmp_path) -> None:
    service = _service(tmp_path)
    token = event_author_id.set("email-sha256:abc")
    try:
        service.publish(ObjectStored(key="a.txt"))
        # A call's own user wins over the label.
        user_token = event_actor_user_id.set("usr-1")
        try:
            service.publish(ObjectStored(key="b.txt"))
        finally:
            event_actor_user_id.reset(user_token)
    finally:
        event_author_id.reset(token)

    actors = {e.key: e.actor_user_id for e in service.query()}
    assert actors == {"a.txt": "email-sha256:abc", "b.txt": "usr-1"}


def test_caller_supplied_identity_wins_over_context(tmp_path) -> None:
    service = _service(tmp_path)
    token = event_actor_user_id.set("usr-context")
    try:
        service.publish(ObjectStored(key="a.txt", actor_user_id="usr-explicit"))
    finally:
        event_actor_user_id.reset(token)

    [stored] = service.query()
    assert stored.actor_user_id == "usr-explicit"


def test_the_actor_and_container_come_from_the_call_context(tmp_path) -> None:
    service = _service(tmp_path)
    caller = CallContext(
        principal=service_account("api"),
        on_behalf_of=user("usr-1"),
        container=WS,
        triggered_via="api",
    )
    with use_call_context(caller):
        assert event_actor_user_id.get() == "usr-1"
        assert event_actor_container.get() == WS
        assert event_triggered_via.get() == "api"
        service.publish(ObjectStored(key="a.txt"))
    # A service account acting for nobody is no user.
    with use_call_context(CallContext(principal=service_account("engine"))):
        service.publish(ObjectStored(key="b.txt"))

    first, second = service.query()
    assert (first.actor_user_id, first.actor_container, first.triggered_via) == (
        "usr-1",
        WS,
        "api",
    )
    assert second.actor_user_id is None


def test_setting_the_actor_sets_whom_the_call_acts_for() -> None:
    with use_call_context(CallContext(principal=service_account("api"))):
        token = event_actor_user_id.set("usr-2")
        assert current_call_context().on_behalf_of == user("usr-2")
        assert current_call_context().principal == service_account("api")
        event_actor_user_id.reset(token)
        assert current_call_context().on_behalf_of is None


def test_a_user_actor_stays_the_calls_user_when_the_actor_is_cleared() -> None:
    with use_call_context(CallContext(principal=user("usr-actor"))):
        assert event_actor_user_id.get() == "usr-actor"
        token = event_actor_user_id.set("usr-other")
        assert event_actor_user_id.get() == "usr-other"
        cleared = event_actor_user_id.set(None)
        # Only on_behalf_of is cleared: the actor is a user, so it is the user.
        assert event_actor_user_id.get() == "usr-actor"
        event_actor_user_id.reset(cleared)
        event_actor_user_id.reset(token)
        assert current_call_context() == CallContext(principal=user("usr-actor"))


def test_a_reset_restores_its_field_only() -> None:
    user_token = event_actor_user_id.set("usr-1")
    event_actor_container.set(WS)
    event_actor_user_id.reset(user_token)
    # The container set after the user stays: a reset is not a ContextVar's.
    assert (event_actor_user_id.get(), event_actor_container.get()) == (None, WS)
    event_actor_container.set(None)


def test_resets_in_any_order_restore_each_field() -> None:
    user_token = event_actor_user_id.set("usr-1")
    container_token = event_actor_container.set(WS)
    via_token = event_triggered_via.set("cli")

    event_actor_user_id.reset(user_token)
    assert (event_actor_container.get(), event_triggered_via.get()) == (
        WS,
        "cli",
    )
    event_triggered_via.reset(via_token)
    event_actor_container.reset(container_token)

    assert current_call_context() == ANONYMOUS


def test_agent_context_vars_are_the_same_identity() -> None:
    """Chat sets agent_user_id / agent_container; events must see them."""
    assert agent_user_id is event_actor_user_id
    assert agent_container is event_actor_container


def test_payload_maps_inherited_identity_fields_to_iris() -> None:
    """Subclasses declare only their own _property_uris; the codec merges the MRO."""
    payload = json.loads(
        EventCodec.serialize(ObjectStored(key="a.txt", actor_user_id="usr-1"))
    )

    assert payload["actor_user_id"] == "usr-1"
    assert (
        payload["_property_uris"]["actor_user_id"]
        == "http://ontology.naas.ai/abi/actorUserId"
    )
    assert payload["_property_uris"]["key"] == "http://example.org/key"


def test_an_event_recorded_before_container_paths_still_reads(tmp_path) -> None:
    """Older events carry ``actor_workspace_id``: it stays a field, never written."""
    service = _service(tmp_path)
    service.publish(ObjectStored(key="a.txt", actor_workspace_id="ws-1"))
    with use_call_context(CallContext(principal=user("usr-1"), container=WS)):
        service.publish(ObjectStored(key="b.txt"))

    old, new = service.query()
    assert (old.actor_workspace_id, old.actor_container) == ("ws-1", None)
    assert (new.actor_workspace_id, new.actor_container) == (None, WS)


# -- #1864: one actor form and one correlation key ---------------------------

TRACE = "4bf92f3577b34da6a3ce929d0e0e4736"


def test_the_actor_id_is_the_calls_principal_id_as_the_activity_log_names_it(
    tmp_path,
) -> None:
    """``actor_id``: the user, else the calling service account: what
    ``call_subject`` (the activity log's actor) names; nothing when anonymous."""
    from naas_abi_core.engine.call_context import call_subject

    service = _service(tmp_path)
    acting_for = CallContext(
        principal=service_account("api"), on_behalf_of=user("usr-1")
    )
    with use_call_context(acting_for):
        service.publish(ObjectStored(key="a.txt"))
        assert call_subject() == "usr-1"
    with use_call_context(CallContext(principal=service_account("engine"))):
        service.publish(ObjectStored(key="b.txt"))
    token = event_author_id.set("email-sha256:abc")
    try:
        service.publish(ObjectStored(key="c.txt"))  # anonymous, labelled
    finally:
        event_author_id.reset(token)

    actors = {e.key: (e.actor_id, e.actor_user_id) for e in service.query()}
    assert actors == {
        "a.txt": ("usr-1", "usr-1"),
        "b.txt": ("engine", None),
        # A label is no principal: actor_id stays empty.
        "c.txt": (None, "email-sha256:abc"),
    }


def test_an_emitted_event_names_the_caller_not_the_engine(tmp_path) -> None:
    service = _service(tmp_path)
    with use_call_context(
        CallContext(principal=service_account("api"), on_behalf_of=user("usr-1"))
    ):
        service.emit(ObjectStored(key="a.txt"))

    [stored] = service.query()
    assert (stored.actor_id, stored.actor_user_id) == ("usr-1", "usr-1")


def test_publish_stamps_the_calls_trace_id(tmp_path) -> None:
    """A NATS request's envelope (or Nexus, per HTTP request) puts the trace id
    on the call: the event carries it."""
    service = _service(tmp_path)
    with use_call_context(replace(ANONYMOUS, trace_id=TRACE)):
        service.publish(ObjectStored(key="a.txt"))
    service.publish(ObjectStored(key="b.txt"))

    first, second = service.query()
    assert (first.trace_id, first.span_id) == (TRACE, None)
    assert (second.trace_id, second.span_id) == (None, None)


def test_publish_stamps_the_current_span(tmp_path) -> None:
    pytest.importorskip("opentelemetry.sdk")
    from opentelemetry.sdk.trace import TracerProvider

    service = _service(tmp_path)
    with TracerProvider().get_tracer("test").start_as_current_span("work") as span:
        service.publish(ObjectStored(key="a.txt"))
        context = span.get_span_context()

    [stored] = service.query()
    assert stored.trace_id == format(context.trace_id, "032x")
    assert stored.span_id == format(context.span_id, "016x")
    payload = json.loads(EventCodec.serialize(stored))
    assert (
        payload["_property_uris"]["trace_id"] == "http://ontology.naas.ai/abi/traceId"
    )


def test_a_trace_the_caller_set_wins_and_takes_no_other_span(tmp_path) -> None:
    pytest.importorskip("opentelemetry.sdk")
    from opentelemetry.sdk.trace import TracerProvider

    service = _service(tmp_path)
    with TracerProvider().get_tracer("test").start_as_current_span("work"):
        service.publish(ObjectStored(key="a.txt", trace_id=TRACE))

    [stored] = service.query()
    assert (stored.trace_id, stored.span_id) == (TRACE, None)


def test_an_event_recorded_before_the_trace_id_still_reads(tmp_path) -> None:
    """Stored before #1864: no actor_id, trace_id or span_id in the payload."""
    service = _service(tmp_path)
    service.append_stored(
        "http://example.org/old",
        ObjectStored._class_uri,
        "2026-01-01T00:00:00+00:00",
        json.dumps(
            {
                "_uri": "http://example.org/old",
                "_class_uri": ObjectStored._class_uri,
                "_property_uris": {"key": "http://example.org/key"},
                "key": "old.txt",
                "actor_user_id": "user-1",
            }
        ).encode(),
    )

    [stored] = service.query(ObjectStored)
    assert (stored.key, stored.actor_user_id) == ("old.txt", "user-1")
    assert (stored.actor_id, stored.trace_id, stored.span_id) == (None, None, None)


def test_an_event_stamped_in_its_call_keeps_it_when_published_later(tmp_path) -> None:
    """``stamp`` (#1941): an event queued in a call and published from another
    thread, in a batch, names the call it happened in and its time, not the
    batch's."""
    import datetime as _dt

    from naas_abi_core.services.event.EventService import stamp

    service = _service(tmp_path)
    caller = CallContext(
        principal=service_account("api"),
        on_behalf_of=user("usr-1"),
        container=WS,
        triggered_via="api",
    )
    with use_call_context(caller):
        event = stamp(ObjectStored(key="a.txt"))
    stamped_at = event.created_at
    assert stamped_at is not None and stamped_at <= _dt.datetime.now(_dt.UTC)
    # Published later, as the account that sends the batch.
    with use_call_context(CallContext(principal=service_account("engine"))):
        service.publish_many([event])

    [stored] = service.query()
    assert (stored.actor_user_id, stored.actor_id, stored.actor_container) == (
        "usr-1",
        "usr-1",
        WS,
    )
    assert stored.created_at == stamped_at
