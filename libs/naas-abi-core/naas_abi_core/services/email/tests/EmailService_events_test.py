# mypy: disable-error-code="arg-type,misc"
from __future__ import annotations

import pytest
from naas_abi_core.services.email.EmailPorts import IEmailAdapter
from naas_abi_core.services.email.EmailService import EmailService
from naas_abi_core.services.email.ontologies.modules.EmailEventOntology import (
    EmailDeleted,
    EmailError,
    EmailSent,
)


class _RecordingAdapter(IEmailAdapter):
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def send(self, **kwargs) -> None:
        self.calls.append(kwargs)


class _BrokenAdapter(IEmailAdapter):
    def send(self, **kwargs) -> None:
        raise RuntimeError("SMTP down")


class _FakeEventService:
    def __init__(self) -> None:
        self.published: list = []

    def emit(self, event) -> None:
        self.published.append(event)


class _FakeServices:
    def __init__(self, events=None) -> None:
        self._events = events

    def iam_available(self) -> bool:
        return False

    def events_available(self) -> bool:
        return self._events is not None

    @property
    def events(self):
        assert self._events is not None
        return self._events


def _send(svc: EmailService) -> None:
    svc.send(
        to_email="alice@example.com",
        subject="hi",
        text_body="hello",
        from_email="bot@example.com",
    )


def test_no_events_when_services_not_wired() -> None:
    adapter = _RecordingAdapter()
    svc = EmailService(adapter)
    _send(svc)
    assert len(adapter.calls) == 1


def test_no_events_when_events_unavailable() -> None:
    adapter = _RecordingAdapter()
    svc = EmailService(adapter)
    svc.set_services(_FakeServices(events=None))
    _send(svc)
    assert len(adapter.calls) == 1


def test_successful_send_emits_email_sent() -> None:
    adapter = _RecordingAdapter()
    svc = EmailService(adapter)
    events = _FakeEventService()
    svc.set_services(_FakeServices(events))

    _send(svc)

    assert len(events.published) == 1
    evt = events.published[0]
    assert isinstance(evt, EmailSent)
    assert evt.to == "alice@example.com"
    assert evt.subject == "hi"
    assert evt.sender == "bot@example.com"


def test_adapter_exception_emits_email_error_and_reraises() -> None:
    svc = EmailService(_BrokenAdapter())
    events = _FakeEventService()
    svc.set_services(_FakeServices(events))

    with pytest.raises(RuntimeError):
        _send(svc)

    errors = [e for e in events.published if isinstance(e, EmailError)]
    assert len(errors) == 1
    err = errors[0]
    assert err.to == "alice@example.com"
    assert err.subject == "hi"
    assert "SMTP down" in (err.message or "")
    assert not any(isinstance(e, EmailSent) for e in events.published)


# -- deleting a kept copy (#1868) ------------------------------------------------


def _kept(tmp_path, events, iam=None) -> tuple[EmailService, str]:
    from naas_abi_core.engine.call_context import as_service_account
    from naas_abi_core.engine.IEngine import IEngine
    from naas_abi_core.services.email.adapters.secondary.FilesystemAdapter import (
        FilesystemAdapter,
    )

    svc = EmailService(FilesystemAdapter(directory=str(tmp_path)))
    svc.set_services(IEngine.Services(iam=iam, events=events))
    with as_service_account("engine"):
        message_id = svc.send(
            to_email="alice@example.com",
            subject="hi",
            text_body="hello",
            from_email="bot@example.com",
        )
    assert message_id is not None
    events.published.clear()
    return svc, message_id


def test_delete_sent_emits_email_deleted(tmp_path) -> None:
    events = _FakeEventService()
    svc, message_id = _kept(tmp_path, events)

    svc.delete_sent(message_id)

    (deleted,) = events.published
    assert isinstance(deleted, EmailDeleted)
    assert deleted.message_id == message_id


def test_a_failed_delete_emits_nothing() -> None:
    from naas_abi_core.services.email.EmailPorts import SentEmailsNotKept

    events = _FakeEventService()
    svc = EmailService(_RecordingAdapter())
    svc.set_services(_FakeServices(events))

    with pytest.raises(SentEmailsNotKept):
        svc.delete_sent("m-1")

    assert events.published == []


def test_a_refused_delete_emits_nothing(tmp_path) -> None:
    from naas_abi_core.engine.call_context import as_service_account
    from naas_abi_core.services.email.EmailPorts import SentEmailNotFound
    from naas_abi_core.services.iam.tests.authorization_contract import contract_iam

    events = _FakeEventService()
    svc, message_id = _kept(tmp_path, events, iam=contract_iam())

    with as_service_account("nobody"), pytest.raises(SentEmailNotFound):
        svc.delete_sent(message_id)

    assert events.published == []
