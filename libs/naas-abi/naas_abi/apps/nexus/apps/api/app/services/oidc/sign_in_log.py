"""Nexus's sign-in records in the event log (#1941), batched and best effort.

What Nexus records itself, as the identity service's event types
(``naas_abi_core.services.identity``'s ``IdentityEventOntology``):

- ``identity:SignOut``: a person ended their Nexus session (``POST /logout``): the
  provider, the user, ``method`` ``session``. Nothing else sees it: the session is
  Nexus's.
- ``identity:SignIn``, ``failed``, for a sign-in Nexus refuses on its own, which the
  identity service never saw fail: a callback that expired or came from another
  browser (before the code is exchanged), an account Nexus's rules refuse after it
  (``email_in_use``), an exchange that never reached the identity service. A sign-in
  that succeeds, and one the exchange itself refused, are recorded by the identity
  service (``IdentityService.exchange_code``): Nexus never records them a second time
  (``OidcLoginError.recorded``).

A revocation of every token (sign out everywhere) is IAM's ``iam:TokenRevocation``,
published by ``IAMService.revoke_tokens``: Nexus records nothing more.

Successful Nexus sign-ins and sign-outs also queue the analytics event for the
person's Usage page, without recording credentials or session identifiers.

Never a token, a secret, an email or an error's message: ids, the provider, the
method, the outcome and the refusal's code.

The decisions of 2026-12-09 (#1941): like IAM's action log (core
``services/iam/action_log``), the records are queued in the request (``stamp``: its
time, actor and trace) and appended in batches by a flusher thread
(``EventService.publish_many``, as Nexus's ``api``); an event log that is missing,
slow or failing never blocks, slows or fails a sign-in or a sign-out (the batch is
logged and dropped). ``close`` at the app's shutdown sends what is left.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import uuid4

from naas_abi.apps.nexus.apps.api.app.services.analytics.adapters.secondary.analytics__secondary_adapter__event_log import (  # noqa: E501
    analytics_event_record,
)
from naas_abi_core import logger
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.event.EventService import stamp
from naas_abi_core.services.identity.ontologies.modules.IdentityEventOntology import (
    SignIn,
    SignOut,
)
from naas_abi_core.utils.Batcher import Batcher

# Who appends the records: Nexus's own account (a person signing in holds no
# event:Append), as the administration changes are appended (``event_audit_log``).
APPENDER = "api"
# How the records name what happened (``identity:method``, ``identity:outcome``).
METHOD_CODE = "code"
METHOD_SESSION = "session"
OUTCOME_FAILED = "failed"


def _engine_events() -> Any | None:
    from naas_abi.apps.nexus.apps.api.app.services.sysadmin.adapters.secondary.event_audit_log import (  # noqa: E501
        engine_events,
    )

    return engine_events()


class NoEventLog(RuntimeError):
    """The engine has no event log: the batch is not recorded."""


class SignInLog:
    """The process's queue of sign-in records, sent to ``events()`` in batches."""

    def __init__(
        self,
        events: Callable[[], Any | None] = _engine_events,
        *,
        max_batch: int = 200,
        interval_seconds: float = 2.0,
        max_queue: int = 10_000,
        warn: Callable[[str], None] | None = None,
    ) -> None:
        self._events = events
        kwargs: dict[str, Any] = {} if warn is None else {"warn": warn}
        self._batcher: Batcher[Any] = Batcher(
            self._send,
            max_batch=max_batch,
            interval_seconds=interval_seconds,
            max_queue=max_queue,
            noun="sign-in record",
            sink="the event log",
            name="sign-in-log-flusher",
            **kwargs,
        )

    def _send(self, batch: list[Any]) -> None:
        events = self._events()
        if events is None:
            raise NoEventLog("no event log")
        with as_service_account(APPENDER):
            events.publish_many(batch)

    def record(self, event: Any) -> None:
        """Queue ``event``, stamped with the current call (its time, actor, trace)."""
        self._batcher.add(stamp(event))

    def flush(self) -> None:
        """Send what is queued now, in the caller's thread (tests)."""
        self._batcher.flush()

    def close(self, timeout: float = 5.0) -> None:
        self._batcher.close(timeout)

    @property
    def pending(self) -> int:
        return self._batcher.pending

    @property
    def dropped(self) -> int:
        return self._batcher.dropped


_log: SignInLog | None = None
_lock = threading.Lock()


def current() -> SignInLog:
    """The process's log, made with its first record."""
    global _log
    with _lock:
        if _log is None or _log._batcher.closed:
            _log = SignInLog()
        return _log


def configure(log: SignInLog | None) -> SignInLog | None:
    """Use ``log`` from now on (None: a new one at the next record); returns the
    previous one, not closed (tests)."""
    global _log
    with _lock:
        previous, _log = _log, log
    return previous


def close(timeout: float = 5.0) -> None:
    """Send what is queued, for ``timeout`` seconds at most (the app's shutdown)."""
    global _log
    with _lock:
        log, _log = _log, None
    if log is not None:
        log.close(timeout)


def record(event: Any) -> None:
    """Queue ``event``; never raises: the sign-in or sign-out stands whatever the
    log does."""
    try:
        current().record(event)
    except Exception as exc:  # noqa: BLE001 - best effort (#1941)
        logger.warning(f"A sign-in record was not queued: {exc}")


def record_usage(user_id: str, event_name: Literal["login", "logout"]) -> None:
    """The account's own successful sign-in/out in the analytics rollups.

    Use a random analytics identifier, never the session's ID or secret.
    """
    event_id = str(uuid4())
    try:
        record(
            analytics_event_record(
                {
                    "event_id": event_id,
                    "event_name": event_name,
                    "user_id": user_id,
                    "session_id": event_id,
                    "timestamp": datetime.now(UTC).isoformat(),
                    "page_path": f"/auth/{event_name}",
                }
            )
        )
    except Exception as exc:  # noqa: BLE001 - analytics must not block authentication
        logger.warning(f"An account usage event was not queued: {exc}")


def sign_in_refused(provider: str | None, reason: str, *, user_id: str | None = None) -> SignIn:
    """A sign-in Nexus refused on its own: ``reason`` is the login page's code
    (``expired_request``, ``browser_mismatch``, ``email_in_use``...)."""
    return SignIn(
        provider=provider,
        user_id=user_id,
        method=METHOD_CODE,
        outcome=OUTCOME_FAILED,
        reason=reason,
    )


def signed_out(provider: str, user_id: str) -> SignOut:
    """A person ended their session."""
    return SignOut(provider=provider, user_id=user_id, method=METHOD_SESSION)
