"""The approvers' "Needs you" items of the access requests.

``AccessRequestInboxNotificationAdapter``: one ``needs_you`` item for each
pending request, for each user to whom IAM gives ``ApproveAccess`` on the
sandbox policy of the session's container (IAM's ``explain``, as the
engine), key ``agent_session/access/<request id>``, closed by the answer or
the close of the request. The text is fixed, with the host and port only:
the agent's own text never goes in an item. With no notification service or
no IAM, nothing is sent. Never raises: a failure is a warning (request id
only).

``AccessRequestInboxNoopAdapter``: sends nothing.
``AccessRequestInboxRecordingAdapter``: records the items (tests).
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from naas_abi_core import logger
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.agent_session.access_requests.AccessRequestPorts import (
    AccessRequest,
    AccessRequestInbox,
)
from naas_abi_core.services.notification.NotificationPorts import (
    MAX_BODY,
    MAX_RECIPIENTS,
    MAX_TITLE,
    NEEDS_YOU,
)

ENGINE = "engine"
APPROVE_ACCESS = "agent_session:ApproveAccess"
# The users IAM is asked about, at most, for one request.
MAX_CANDIDATES = 5000
TITLE = "An agent's sandbox asks for network access"
_LEGACY_NEXUS_ISSUER = "urn:abi:nexus"


def access_key(request: AccessRequest) -> str:
    return f"agent_session/access/{request.id}"


def access_link(request: AccessRequest) -> str:
    """The sandbox policy page of the sandbox's workspace."""
    workspace = request.placement.workspace
    if not workspace:
        return "/"
    return f"/workspace/{quote(workspace, safe='')}/settings/sandbox-policy"


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


class AccessRequestInboxNoopAdapter(AccessRequestInbox):
    def open(self, request: AccessRequest) -> None:
        return None

    def close(self, request: AccessRequest) -> None:
        return None


class AccessRequestInboxRecordingAdapter(AccessRequestInbox):
    """``open_keys``: the items still open; ``history``: ("open" | "close",
    request id), in order."""

    def __init__(self) -> None:
        self.open_keys: set[str] = set()
        self.history: list[tuple[str, str]] = []

    def open(self, request: AccessRequest) -> None:
        self.open_keys.add(access_key(request))
        self.history.append(("open", request.id))

    def close(self, request: AccessRequest) -> None:
        self.open_keys.discard(access_key(request))
        self.history.append(("close", request.id))


class AccessRequestInboxNotificationAdapter(AccessRequestInbox):
    """See the module docstring. ``resource``: the IAM name of the sandbox
    policy of a container (``SandboxPolicyService.name``)."""

    def __init__(self, resource: Any, max_candidates: int = MAX_CANDIDATES) -> None:
        self._resource = resource
        self._max_candidates = max_candidates
        self._notification: Any = None
        self._iam: Any = None

    def wire_services(self, services: Any) -> None:
        self._notification = (
            services.notification if services.notification_available() else None
        )
        iam_available = getattr(services, "iam_available", None)
        self._iam = (
            services.iam if callable(iam_available) and iam_available() else None
        )

    def approvers(self, request: AccessRequest) -> list[str]:
        """The users who may answer it, as Nexus names them, at most
        ``MAX_RECIPIENTS``. Runs as the engine."""
        iam = self._iam
        if iam is None:
            return []
        resource = self._resource(request.container)
        found: list[str] = []
        seen = 0
        after: str | None = None
        while seen < self._max_candidates and len(found) < MAX_RECIPIENTS:
            page = iam.list_principals("user", limit=200, after=after)
            for record in page.items:
                seen += 1
                if getattr(record, "status", "active") != "active":
                    continue
                try:
                    allowed = iam.explain(
                        APPROVE_ACCESS, resource, principal_id=record.id
                    ).allowed
                except Exception:  # noqa: BLE001 - not an approver when unknown
                    allowed = False
                if allowed:
                    found.append(self._user_id(record))
                    if len(found) >= MAX_RECIPIENTS:
                        break
            after = page.next_after
            if not after:
                break
        return found

    @staticmethod
    def _user_id(record: Any) -> str:
        if record.issuer == _LEGACY_NEXUS_ISSUER and record.subject:
            return str(record.subject)
        return str(record.id)

    def open(self, request: AccessRequest) -> None:
        notification = self._notification
        if notification is None:
            return
        try:
            with as_service_account(ENGINE):
                recipients = self.approvers(request)
                if not recipients:
                    return
                notification.notify(
                    recipients,
                    NEEDS_YOU,
                    access_key(request),
                    _clip(TITLE, MAX_TITLE),
                    _clip(f"Host {request.host}, port {request.port}", MAX_BODY),
                    access_link(request),
                    container=request.container,
                    closable_by_recipient=True,
                )
        except Exception as exc:  # noqa: BLE001 - the request stays in the session
            logger.warning(
                f"agent_session: access request {request.id} did not reach the "
                f"inbox ({type(exc).__name__})"
            )

    def close(self, request: AccessRequest) -> None:
        notification = self._notification
        if notification is None:
            return
        try:
            with as_service_account(ENGINE):
                notification.close(access_key(request))
        except Exception as exc:  # noqa: BLE001 - the decision stands
            logger.warning(
                f"agent_session: access request {request.id} did not close in "
                f"the inbox ({type(exc).__name__})"
            )
