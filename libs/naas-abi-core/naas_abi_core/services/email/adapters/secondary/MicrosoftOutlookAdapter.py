from __future__ import annotations

import base64
from typing import Any
from urllib.parse import quote

from naas_abi_core.services.email.EmailPorts import (
    EmailAttachment,
    EmailDeliveryError,
    IEmailAdapter,
    resolve_recipients,
    resolve_sender,
)

_GRAPH_BASE = "https://graph.microsoft.com/v1.0"
_SCOPE = ["https://graph.microsoft.com/.default"]


class MicrosoftOutlookAdapter(IEmailAdapter):
    """Email adapter that sends via Microsoft Graph API (app-only / client-credentials).

    The sender mailbox is determined by ``from_email`` passed to ``send()``, which
    must be a UPN the registered app has ``Mail.Send`` permission on.

    Limitations:
    - ``from_name`` is accepted for interface compatibility but silently ignored:
      the Graph API always uses the Azure AD display name of the sender mailbox.
    - Attachments must be < 3 MB (Graph API ``fileAttachment`` limit).
    - When both ``html_body`` and ``text_body`` are provided, the HTML body is used.
      The Graph API structured payload does not support multipart/alternative natively.

    Args:
        tenant_id: Azure AD tenant ID.
        client_id: App registration client ID.
        client_secret: App registration client secret.
        user: Default sender mailbox UPN (used when ``from_email`` is absent).
        client: Optional injectable fake for unit tests. Must expose
            ``post(url, payload)`` and ``get_token() -> str``.
    """

    def __init__(
        self,
        *,
        tenant_id: str,
        client_id: str,
        client_secret: str,
        user: str,
        client: Any | None = None,
    ) -> None:
        self._tenant_id = tenant_id
        self._client_id = client_id
        self._client_secret = client_secret
        self._user = user
        self._client = client
        # One msal app for the life of the adapter: acquire_token_for_client() serves the
        # token from msal's cache and fetches a new one when it is about to expire.
        self._msal_app: Any | None = None

    # ── Auth ──────────────────────────────────────────────────────────────────

    def _get_token(self) -> str:
        """A valid Graph token. Never cached here: app-only tokens last about an hour,
        and msal renews them on demand."""
        if self._client is not None:
            return self._client.get_token()

        if self._msal_app is None:
            import msal  # lazy — optional extra

            self._msal_app = msal.ConfidentialClientApplication(
                client_id=self._client_id,
                authority=f"https://login.microsoftonline.com/{self._tenant_id}",
                client_credential=self._client_secret,
            )
        result = self._msal_app.acquire_token_for_client(scopes=_SCOPE)
        if "access_token" not in result:
            raise EmailDeliveryError(
                f"Microsoft Graph token error: {result.get('error')} — "
                f"{result.get('error_description')}"
            )
        return result["access_token"]

    # ── HTTP transport ────────────────────────────────────────────────────────

    def _post(self, url: str, payload: dict[str, Any]) -> None:
        if self._client is not None:
            self._client.post(url, payload)
            return

        import requests  # lazy

        def post_once() -> Any:
            return requests.post(
                url,
                headers={
                    "Authorization": f"Bearer {self._get_token()}",
                    "Content-Type": "application/json",
                },
                json=payload,
                timeout=30,
            )

        response = post_once()
        if response.status_code == 401:
            # Token rejected (expired or revoked early): drop msal's cache and retry once.
            self._msal_app = None
            response = post_once()
        if response.status_code >= 400:
            detail = response.text.strip() or response.reason
            raise EmailDeliveryError(
                f"Microsoft Graph API request failed ({response.status_code}): {detail}"
            )

    # ── IEmailAdapter ─────────────────────────────────────────────────────────

    def send(
        self,
        *,
        to_email: str | None = None,
        subject: str,
        text_body: str,
        html_body: str | None = None,
        from_email: str,
        from_name: str | None = None,
        reply_to: str | None = None,
        attachments: list[EmailAttachment] | None = None,
        to_emails: list[str] | str | None = None,
        cc_emails: list[str] | str | None = None,
    ) -> None:
        mailbox = quote(resolve_sender(from_email, self._user))
        url = f"{_GRAPH_BASE}/users/{mailbox}/sendMail"

        body_payload = (
            {"contentType": "HTML", "content": html_body}
            if html_body
            else {"contentType": "Text", "content": text_body}
        )

        message: dict[str, Any] = {
            "subject": subject,
            "body": body_payload,
            "toRecipients": [
                {"emailAddress": {"address": addr}}
                for addr in resolve_recipients(to_email, to_emails)
            ],
        }
        if cc_emails:
            message["ccRecipients"] = [
                {"emailAddress": {"address": addr}}
                for addr in resolve_recipients(None, cc_emails)
            ]

        if reply_to:
            message["replyTo"] = [{"emailAddress": {"address": reply_to}}]

        if attachments:
            message["attachments"] = [
                self._build_attachment(att) for att in attachments
            ]

        self._post(url, {"message": message, "saveToSentItems": True})

    @staticmethod
    def _build_attachment(att: EmailAttachment) -> dict[str, Any]:
        """Build a Graph ``fileAttachment`` payload, supporting inline images.

        When ``att.content_id`` is set the attachment is exposed with a
        ``contentId`` so the HTML body can reference it via ``cid:<content_id>``;
        ``att.is_inline`` then marks it as embedded rather than a download.
        """
        payload: dict[str, Any] = {
            "@odata.type": "#microsoft.graph.fileAttachment",
            "name": att.filename,
            "contentType": att.mime_type,
            "contentBytes": base64.b64encode(att.content).decode("ascii"),
        }
        if att.content_id:
            payload["contentId"] = att.content_id
        if att.is_inline:
            payload["isInline"] = True
        return payload
