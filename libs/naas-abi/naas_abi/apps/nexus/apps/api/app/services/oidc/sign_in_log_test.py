"""Nexus's sign-in records (#1941): queued in the request, appended in batches as
``api``, and never in the way of a sign-in or a sign-out."""

from __future__ import annotations

import pytest
from naas_abi.apps.nexus.apps.api.app.services.oidc import sign_in_log
from naas_abi_core.engine.call_context import (
    CallContext,
    current_call_context,
    service_account,
    use_call_context,
    user,
)
from naas_abi_core.services.event.adapters.secondary.EventSQLiteAdapter import (
    EventSQLiteAdapter,
)
from naas_abi_core.services.event.EventService import EventService
from naas_abi_core.services.identity.ontologies.modules.IdentityEventOntology import (
    SignIn,
    SignOut,
)


class Sink:
    def __init__(self) -> None:
        self.batches: list[tuple[str | None, list]] = []

    def publish_many(self, batch) -> None:
        self.batches.append((current_call_context().principal.name, list(batch)))


@pytest.fixture(autouse=True)
def no_process_log():
    previous = sign_in_log.configure(None)
    yield
    sign_in_log.close(timeout=0)
    sign_in_log.configure(previous)


def test_a_record_is_stamped_in_its_request_and_sent_in_a_batch_as_api() -> None:
    sink = Sink()
    log = sign_in_log.SignInLog(lambda: sink, interval_seconds=60)
    signed_in_user = CallContext(principal=service_account("api"), on_behalf_of=user("usr-1"))
    with use_call_context(signed_in_user):
        log.record(sign_in_log.signed_out("acme-idp", "usr-1"))
    log.record(sign_in_log.sign_in_refused("acme-idp", "browser_mismatch"))
    assert sink.batches == []  # off the request's path
    assert log.pending == 2

    log.flush()

    ((appender, batch),) = sink.batches
    assert appender == "api"
    out, refused = batch
    assert isinstance(out, SignOut) and isinstance(refused, SignIn)
    assert (out.provider, out.user_id, out.method) == ("acme-idp", "usr-1", "session")
    assert (out.actor_user_id, out.created_at is not None) == ("usr-1", True)
    assert (refused.outcome, refused.reason, refused.method, refused.user_id) == (
        "failed",
        "browser_mismatch",
        "code",
        None,
    )
    log.close(timeout=0)


def test_the_records_land_in_the_event_log(tmp_path) -> None:
    events = EventService(adapter=EventSQLiteAdapter(str(tmp_path / "events.sqlite")))
    log = sign_in_log.SignInLog(lambda: events)
    log.record(sign_in_log.signed_out("acme-idp", "usr-1"))
    log.record(sign_in_log.sign_in_refused(None, "expired_request"))
    log.close(timeout=5)

    out, refused = events.query()
    assert isinstance(out, SignOut) and out.user_id == "usr-1"
    assert isinstance(refused, SignIn) and refused.provider is None
    assert refused.reason == "expired_request"


@pytest.mark.parametrize(
    "events",
    [
        lambda: None,  # no event log (Nexus alone)
        lambda: (_ for _ in ()).throw(RuntimeError("engine gone")),
    ],
)
def test_without_an_event_log_a_record_is_dropped_with_a_warning(events) -> None:
    warnings: list[str] = []
    log = sign_in_log.SignInLog(events, warn=warnings.append)
    log.record(sign_in_log.signed_out("acme-idp", "usr-1"))  # never raises
    log.flush()
    assert len(warnings) == 1 and "1 sign-in records not recorded" in warnings[0]
    log.close(timeout=0)


def test_a_store_that_refuses_drops_the_batch_and_keeps_going() -> None:
    class Refusing:
        calls = 0

        def publish_many(self, batch) -> None:
            Refusing.calls += 1
            if Refusing.calls == 1:
                raise RuntimeError("store down")

    sink = Refusing()
    warnings: list[str] = []
    log = sign_in_log.SignInLog(lambda: sink, warn=warnings.append)
    log.record(sign_in_log.signed_out("acme-idp", "usr-1"))
    log.flush()
    log.record(sign_in_log.signed_out("acme-idp", "usr-2"))
    log.flush()
    assert Refusing.calls == 2 and len(warnings) == 1
    log.close(timeout=0)


def test_recording_never_raises(monkeypatch) -> None:
    def broken() -> sign_in_log.SignInLog:
        raise RuntimeError("no queue")

    monkeypatch.setattr(sign_in_log, "current", broken)
    sign_in_log.record(sign_in_log.signed_out("acme-idp", "usr-1"))


def test_the_process_log_is_made_with_its_first_record_and_closed_at_shutdown() -> None:
    sink = Sink()
    sign_in_log.configure(sign_in_log.SignInLog(lambda: sink, interval_seconds=60))
    sign_in_log.record(sign_in_log.signed_out("acme-idp", "usr-1"))
    sign_in_log.close(timeout=5)  # the app's shutdown sends what is queued
    ((_, batch),) = sink.batches
    assert [e.user_id for e in batch] == ["usr-1"]
    # A new one is made with the next record.
    assert sign_in_log.current() is not None
