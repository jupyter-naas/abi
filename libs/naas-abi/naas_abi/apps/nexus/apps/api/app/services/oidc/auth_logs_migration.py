"""The one-time copy of the sign-in history of ``audit_logs`` into the event log (#1941).

Until #1941 the sign-ins, sign-outs and token revocations were rows of the
``audit_logs`` table (``services/audit.py``'s ``log_login``, ``log_logout``,
``log_token_revocation``). They are now written to the event log only
(``sign_in_log``; IAM's ``iam:TokenRevocation``); this copies the rows written before,
once, as the same event types, like the administration changes' copy
(``audit_logs_migration``, ``audit_events_v1``):

- ``login`` is an ``identity:SignIn``: its user, ``outcome`` ``signed_in`` or
  ``failed`` (``success``), the ``method`` and ``reason`` the row named
  (``oidc``, ``email_otp``...; ``browser_mismatch``, ``invalid_password``...);
- ``logout`` is an ``identity:SignOut`` of its user;
- ``token_revocation`` is an ``iam:TokenRevocation`` of its user (``principal_id``),
  its reason (``password_change``...) as the event's label;
- the person is the event's actor (``actor_id``); a row without one has none, not the
  copy's own account. The time is the row's.

Only ids and codes are copied: never the address, the IP or the user agent a row held
(a failed sign-in of the old login kept the email typed).

Each event's id is the row's (``abi:audit_logs/<row id>``, the namespace of
``audit_events_v1``, whose rows are others): a copy interrupted half way is finished at
the next start without copying a row twice. Rows of another kind (the old built-in
login's ``register``, ``token_refresh``, ``password_change``...) have no type here: they
are not guessed, not copied, and counted in the report (``skipped``, by action). The
administration changes are ``audit_events_v1``'s and are not read here.

Once every row is copied, ``auth_events_v1`` is recorded in ``iam_migrations`` with its
report, and the copy never runs again. The table is left as it is: nothing writes it
any more, and it is dropped in a later release.
"""

from __future__ import annotations

import asyncio
import json
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.sysadmin.adapters.secondary.audit_logs_migration import (  # noqa: E501
    BATCH,
    EVENT_NAMESPACE,
    MARKER_TABLE,
    RECORD,
    RECORDED,
)
from naas_abi_core import logger
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam.ontologies.modules.IAMEventOntology import TokenRevocation
from naas_abi_core.services.identity.ontologies.modules.IdentityEventOntology import (
    SignIn,
    SignOut,
)
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

MIGRATION_NAME = "auth_events_v1"
APPENDER = "api"
OUTCOME_SIGNED_IN = "signed_in"
OUTCOME_FAILED = "failed"
# The event types the copy writes, by the row's action.
KINDS: dict[str, type] = {
    "login": SignIn,
    "logout": SignOut,
    "token_revocation": TokenRevocation,
}
# Every row but the administration changes (``audit_events_v1``'s).
ROWS = text(
    """
    SELECT id, user_id, action, details, success, created_at
    FROM audit_logs
    WHERE action NOT LIKE 'iam.%' AND action NOT LIKE 'sysadmin.%'
      AND action NOT IN ('group_member_added', 'group_member_removed')
    ORDER BY created_at, id
    """
)


@dataclass
class Report:
    copied: int = 0
    already: int = 0
    # Rows of a kind no type names (``register``, ``token_refresh``...), left in the table.
    skipped: Counter[str] = field(default_factory=Counter)

    def to_json(self) -> str:
        return json.dumps(
            {"copied": self.copied, "already": self.already, "skipped": dict(self.skipped)}
        )


def _at(value: Any) -> datetime:
    """Rows are written as naive UTC; SQLite hands them back as strings."""
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if not isinstance(value, datetime):
        raise ValueError(f"not a time: {value!r}")
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _code(value: Any) -> str | None:
    """A code a row named (a method, a reason), never anything longer."""
    return value[:64] if isinstance(value, str) and value else None


def legacy_event(row: Any) -> Any | None:
    """The event of one ``audit_logs`` row, or None for a kind no type names."""
    row_id, user_id, action, details, success, created_at = row
    kind = KINDS.get(action)
    if kind is None:
        return None
    try:
        info = json.loads(details) if details else {}
    except ValueError:
        info = {}
    if not isinstance(info, dict):
        info = {}
    person = user_id or None
    common: dict[str, Any] = {
        "_uri": f"{EVENT_NAMESPACE}{row_id}",
        "created_at": _at(created_at),
        # The person, else no one: never the copy's own account, which the log would stamp.
        "actor_id": person or "",
        "actor_user_id": person or "",
    }
    if kind is SignIn:
        succeeded = bool(success)
        return SignIn(
            **common,
            user_id=person,
            method=_code(info.get("method")),
            outcome=OUTCOME_SIGNED_IN if succeeded else OUTCOME_FAILED,
            reason=None if succeeded else _code(info.get("reason")),
        )
    if kind is SignOut:
        return SignOut(**common, user_id=person, method=_code(info.get("method")))
    reason = _code(info.get("reason"))
    return TokenRevocation(
        **common,
        principal_id=person,
        label=f"token_revocation {reason}" if reason else "token_revocation",
    )


def _copied_ids(events: Any) -> set[str]:
    """The ids of the rows already copied (a copy interrupted half way)."""
    types = [str(kind._class_uri) for kind in KINDS.values()]
    rows = events.query_stored(filter={"$type": types, "_uri": {"prefix": EVENT_NAMESPACE}})
    return {row.id for row in rows}


def _copy(events: Any, built: list[Any], report: Report) -> None:
    with as_service_account(APPENDER):
        known = _copied_ids(events)
        fresh = [event for event in built if str(event._uri) not in known]
        report.already = len(built) - len(fresh)
        for start in range(0, len(fresh), BATCH):
            chunk = fresh[start : start + BATCH]
            events.publish_many(chunk)
            report.copied += len(chunk)


async def migrate(engine: Callable[[], Any], events: Any | None) -> Report | None:
    """Copy the sign-in history of ``audit_logs`` into ``events``, once
    (``auth_events_v1``). None when there is nothing to do now: recorded already, or
    no event log (the next start tries again)."""
    async with engine().begin() as conn:
        await conn.execute(MARKER_TABLE)
        if (await conn.execute(RECORDED, {"n": MIGRATION_NAME})).first() is not None:
            return None
    if events is None:
        logger.info(
            f"{MIGRATION_NAME}: no event log, the sign-in history is copied at a later start"
        )
        return None
    async with engine().connect() as conn:
        rows = (await conn.execute(ROWS)).all()
    report = Report()
    built = []
    for row in rows:
        event = legacy_event(row)
        if event is None:
            report.skipped[str(row[2])] += 1
        else:
            built.append(event)
    await asyncio.to_thread(_copy, events, built, report)
    try:
        async with engine().begin() as conn:
            await conn.execute(
                RECORD,
                {
                    "n": MIGRATION_NAME,
                    "at": datetime.now(UTC).replace(tzinfo=None),
                    "r": report.to_json(),
                },
            )
    except IntegrityError:
        pass  # another process recorded it first
    return report
