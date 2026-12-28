from __future__ import annotations

from typing import Any

import pytest
from naas_abi_core.services.email.adapters.secondary.MicrosoftOutlookAdapter import (
    MicrosoftOutlookAdapter,
)
from naas_abi_core.services.email.EmailPorts import EmailAttachment
from naas_abi_core.services.email.tests.email__secondary_adapter__generic_test import (
    GenericEmailSecondaryAdapterTest,
)


class _FakeGraphClient:
    """Captures Graph API calls without hitting the network."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def get_token(self) -> str:
        return "fake-token"

    def post(self, url: str, payload: dict[str, Any]) -> None:
        self.calls.append((url, payload))


def _make_adapter(client: _FakeGraphClient) -> MicrosoftOutlookAdapter:
    return MicrosoftOutlookAdapter(
        tenant_id="test-tenant",
        client_id="test-client",
        client_secret="test-secret",
        user="sender@example.com",
        client=client,
    )


class TestMicrosoftOutlookAdapter(GenericEmailSecondaryAdapterTest):
    @pytest.fixture
    def adapter_class(self):
        return MicrosoftOutlookAdapter


class TestMicrosoftOutlookAdapterSend:
    def test_send_plain_text_email(self) -> None:
        client = _FakeGraphClient()
        adapter = _make_adapter(client)

        adapter.send(
            to_email="bob@example.com",
            subject="Hello",
            text_body="Hello world",
            from_email="sender@example.com",
        )

        assert len(client.calls) == 1
        url, payload = client.calls[0]
        assert "sender%40example.com/sendMail" in url
        msg = payload["message"]
        assert msg["subject"] == "Hello"
        assert msg["body"] == {"contentType": "Text", "content": "Hello world"}
        assert msg["toRecipients"] == [{"emailAddress": {"address": "bob@example.com"}}]
        assert payload["saveToSentItems"] is True

    def test_send_html_email_prefers_html_body(self) -> None:
        client = _FakeGraphClient()
        adapter = _make_adapter(client)

        adapter.send(
            to_email="bob@example.com",
            subject="Report",
            text_body="plain fallback",
            html_body="<p>html content</p>",
            from_email="sender@example.com",
        )

        _, payload = client.calls[0]
        assert payload["message"]["body"] == {
            "contentType": "HTML",
            "content": "<p>html content</p>",
        }

    def test_send_with_reply_to(self) -> None:
        client = _FakeGraphClient()
        adapter = _make_adapter(client)

        adapter.send(
            to_email="bob@example.com",
            subject="Hello",
            text_body="Hello",
            from_email="sender@example.com",
            reply_to="support@example.com",
        )

        _, payload = client.calls[0]
        assert payload["message"]["replyTo"] == [
            {"emailAddress": {"address": "support@example.com"}}
        ]

    def test_send_with_attachment(self) -> None:
        client = _FakeGraphClient()
        adapter = _make_adapter(client)

        adapter.send(
            to_email="bob@example.com",
            subject="Report",
            text_body="See attached",
            from_email="sender@example.com",
            attachments=[
                EmailAttachment(
                    filename="report.pdf",
                    content=b"%PDF",
                    mime_type="application/pdf",
                )
            ],
        )

        _, payload = client.calls[0]
        att = payload["message"]["attachments"][0]
        assert att["@odata.type"] == "#microsoft.graph.fileAttachment"
        assert att["name"] == "report.pdf"
        assert att["contentType"] == "application/pdf"
        import base64
        assert base64.b64decode(att["contentBytes"]) == b"%PDF"
        # A regular attachment is not marked inline.
        assert "contentId" not in att
        assert "isInline" not in att

    def test_send_with_inline_attachment(self) -> None:
        client = _FakeGraphClient()
        adapter = _make_adapter(client)

        adapter.send(
            to_email="bob@example.com",
            subject="Report",
            text_body="chart",
            html_body='<img src="cid:chart_food">',
            from_email="sender@example.com",
            attachments=[
                EmailAttachment(
                    filename="chart_food.png",
                    content=b"PNG",
                    mime_type="image/png",
                    content_id="chart_food",
                    is_inline=True,
                )
            ],
        )

        _, payload = client.calls[0]
        att = payload["message"]["attachments"][0]
        assert att["contentId"] == "chart_food"
        assert att["isInline"] is True

    def test_send_multiple_recipients(self) -> None:
        client = _FakeGraphClient()
        adapter = _make_adapter(client)

        adapter.send(
            to_emails=["alice@example.com", "bob@example.com"],
            subject="Broadcast",
            text_body="Hello all",
            from_email="sender@example.com",
        )

        _, payload = client.calls[0]
        recipients = [r["emailAddress"]["address"] for r in payload["message"]["toRecipients"]]
        assert recipients == ["alice@example.com", "bob@example.com"]

    def test_from_name_is_accepted_without_error(self) -> None:
        """from_name is silently ignored (Graph API uses Azure AD display name)."""
        client = _FakeGraphClient()
        adapter = _make_adapter(client)

        adapter.send(
            to_email="bob@example.com",
            subject="Hello",
            text_body="Hello",
            from_email="sender@example.com",
            from_name="Ignored Name",
        )

        assert len(client.calls) == 1
        _, payload = client.calls[0]
        assert "from" not in payload["message"]


class _FakeMsalApp:
    """Stands in for msal.ConfidentialClientApplication: one token per app until expiry."""

    created = 0

    def __init__(self, **_: Any) -> None:
        type(self).created += 1
        self.token = f"token-{type(self).created}"
        self.expired = False
        self.calls = 0

    def acquire_token_for_client(self, scopes: list[str]) -> dict[str, Any]:
        self.calls += 1
        if self.expired:  # what msal does: a new token once the cached one expires
            self.token += "-renewed"
            self.expired = False
        return {"access_token": self.token}


class _Response:
    def __init__(self, status_code: int) -> None:
        self.status_code = status_code
        self.text = "" if status_code < 400 else '{"code":"InvalidAuthenticationToken"}'
        self.reason = ""


class TestMicrosoftOutlookAdapterToken:
    @pytest.fixture
    def graph(self, monkeypatch):
        import sys
        import types

        _FakeMsalApp.created = 0
        monkeypatch.setitem(
            sys.modules, "msal", types.SimpleNamespace(ConfidentialClientApplication=_FakeMsalApp)
        )
        sent: list[str] = []
        statuses: list[int] = []

        def post(url, headers, json, timeout):
            sent.append(headers["Authorization"])
            return _Response(statuses.pop(0) if statuses else 202)

        monkeypatch.setitem(sys.modules, "requests", types.SimpleNamespace(post=post))
        return sent, statuses

    @staticmethod
    def _adapter() -> MicrosoftOutlookAdapter:
        return MicrosoftOutlookAdapter(
            tenant_id="t", client_id="c", client_secret="s", user="sender@example.com"
        )

    @staticmethod
    def _send(adapter: MicrosoftOutlookAdapter) -> None:
        adapter.send(to_email="bob@example.com", subject="s", text_body="b", from_email="")

    def test_token_is_asked_to_msal_on_every_send(self, graph) -> None:
        sent, _ = graph
        adapter = self._adapter()
        self._send(adapter)
        assert adapter._msal_app is not None
        adapter._msal_app.expired = True  # an hour later
        self._send(adapter)
        assert sent == ["Bearer token-1", "Bearer token-1-renewed"]
        assert _FakeMsalApp.created == 1

    def test_401_retries_once_with_a_fresh_token(self, graph) -> None:
        sent, statuses = graph
        statuses.extend([401, 202])
        self._send(self._adapter())
        assert sent == ["Bearer token-1", "Bearer token-2"]

    def test_second_401_is_reported(self, graph) -> None:
        from naas_abi_core.services.email.EmailPorts import EmailDeliveryError

        _, statuses = graph
        statuses.extend([401, 401])
        with pytest.raises(EmailDeliveryError, match="401"):
            self._send(self._adapter())
