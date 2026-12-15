"""The waits of a session in its owner's "Needs you" inbox, through the
engine's notification service.

The item text is fixed: the agent writes a request's title (a command line,
for example), and it can hold a secret value, but a push shows the item on a
lock screen and an email sends it after a delay. The agent's text stays on the
session page only. When the engine has no notification service, or the
platform does not offer the feature, a wait sends nothing and the session
works as before.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from naas_abi_core import logger
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.agent_session.AgentSessionPorts import (
    EventKind,
    ProfileResolver,
    Session,
    WaitNotifier,
)
from naas_abi_core.services.notification.NotificationPorts import (
    MAX_BODY,
    MAX_TITLE,
    NEEDS_YOU,
    INotificationDomain,
)

ENGINE = "engine"
UNKNOWN_AGENT = "Your agent"
NO_SESSION_TITLE = "Open the session to answer."
_TITLE_ENDS = {
    EventKind.PERMISSION: " asks for permission",
    EventKind.QUESTION: " has a question",
}
_SESSION_PREFIX = "Session: "


def wait_key(session: Session, request_id: str) -> str:
    """One key per wait: a request id is never used again in a session."""
    return f"agent_session/{session.id}/{request_id}"


def session_link(session: Session) -> str:
    return (
        f"/workspace/{quote(session.workspace_id, safe='')}"
        f"/agent-sessions/{quote(session.id, safe='')}"
    )


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


class WaitNotifierNotificationAdapter(WaitNotifier):
    """Each open wait is a ``needs_you`` item for the session's owner, which
    the owner can also close in the inbox. Closing it there does not answer
    the agent: the request stays open in the session.

    Calls are inline, on the runner's thread: ``open`` always comes before the
    ``close`` of the same wait, and the closes of an engine shutdown are done
    before the runner lets the sessions go. They never raise into the runner:
    a failure is a warning (session and request ids, never text).

    A request whose wait the work service took (``session.taken_requests``,
    recorded by the runner as it opened: a coordinator of the owner holds the
    wait of a session under a ``work:project``) opens no item here. Its close
    is sent all the same: a close of a key with no open item does nothing.
    """

    def __init__(self, profiles: ProfileResolver) -> None:
        self._profiles = profiles
        self._notification: INotificationDomain | None = None

    def wire_services(self, services: Any) -> None:
        self._notification = (
            services.notification if services.notification_available() else None
        )

    def open(
        self, session: Session, request_id: str, kind: EventKind, title: str
    ) -> None:
        # ``title`` is the agent's own text: it never goes in the item.
        notification = self._notification
        if notification is None:
            return
        if request_id in session.taken_requests:
            # The work service took this wait: it opens the one item when the wait reaches the owner.
            return
        try:
            with as_service_account(ENGINE):
                notification.notify(
                    [session.owner],
                    NEEDS_YOU,
                    wait_key(session, request_id),
                    self._title(session, kind),
                    self._body(session),
                    session_link(session),
                    container=session.container,
                    closable_by_recipient=True,
                )
        except Exception as exc:  # noqa: BLE001 - the turn goes on
            logger.warning(
                f"agent_session {session.id}: request {request_id} did not reach "
                f"the inbox ({type(exc).__name__})"
            )

    def close(self, session: Session, request_id: str) -> None:
        notification = self._notification
        if notification is None:
            return
        try:
            with as_service_account(ENGINE):
                notification.close(wait_key(session, request_id))
        except Exception as exc:  # noqa: BLE001 - the turn goes on
            logger.warning(
                f"agent_session {session.id}: request {request_id} did not close "
                f"in the inbox ({type(exc).__name__})"
            )

    def _title(self, session: Session, kind: EventKind) -> str:
        end = _TITLE_ENDS.get(kind, _TITLE_ENDS[EventKind.PERMISSION])
        return _clip(self._agent_name(session), MAX_TITLE - len(end)) + end

    def _agent_name(self, session: Session) -> str:
        try:
            profile = self._profiles.resolve(session.profile_id, session.workspace_id)
        except Exception:  # noqa: BLE001 - a removed profile, a failing resolver
            return UNKNOWN_AGENT
        return _one_line(profile.name) or UNKNOWN_AGENT

    @staticmethod
    def _body(session: Session) -> str:
        title = _one_line(session.title)
        if not title:
            return NO_SESSION_TITLE
        return _SESSION_PREFIX + _clip(title, MAX_BODY - len(_SESSION_PREFIX))
