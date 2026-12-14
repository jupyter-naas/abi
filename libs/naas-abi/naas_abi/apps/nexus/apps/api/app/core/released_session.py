"""A session that gives its connection back to the pool between reads (#1785).

A SQLAlchemy session begins a transaction at its first statement and keeps the
connection until it commits, rolls back or closes. A request's session
(``get_db``) closes after the response is sent, so a route that read one row
(the signed-in user, in ``get_current_user``) and then waited on IAM, the
engine, NATS or another service kept a pooled connection "idle in transaction"
for the whole wait. Under load every connection of the pool was held that way
while requests queued for one, and the API stalled with the database idle.

``ReleasingAsyncSession`` ends a transaction that has only read, right after the
read: its connection goes back to the pool before the route awaits anything
else. A transaction that wrote, or that the code opened or must keep, is left as
it is, so a request's writes still commit or roll back together:

* a statement other than a plain ``SELECT`` (DML, DDL, a ``SELECT ... FOR
  UPDATE`` / ``FOR SHARE``, a textual ``SELECT`` calling a lock or a setting:
  ``pg_advisory_*``, ``set_config``, ``nextval``...), or a flush that sent
  changes;
* a transaction begun explicitly (``begin()``) or a savepoint;
* a raw connection (``connection()``), ``run_sync`` or a streamed result;
* pending changes not flushed yet (``new``, ``dirty``, ``deleted``).

PostgreSQL runs Nexus's sessions in READ COMMITTED, where each statement already
reads its own snapshot: ending a read-only transaction between two reads changes
nothing they see. Objects stay loaded (the session must not expire on commit,
``AsyncSessionLocal`` does not), and so does the identity map.
"""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import ORMExecuteState, Session, SessionTransactionOrigin
from sqlalchemy.sql.elements import TextClause

# ``Session.info`` key: this transaction must be kept until the code ends it.
HOLD = "nexus.released_session.hold"

_TEXT_SELECT = re.compile(r"^\s*(?:\(\s*)*select\b", re.IGNORECASE)
# A textual SELECT that takes a lock, writes or sets something for the transaction.
_TEXT_SIDE_EFFECTS = re.compile(
    r"\bfor\s+(?:update|share|no\s+key\s+update|key\s+share)\b"
    r"|advisory|set_config|nextval|setval|pg_notify|lo_\w+\s*\(",
    re.IGNORECASE,
)


def reads_only(statement: Any) -> bool:
    """Whether ``statement`` only reads: a ``SELECT`` that locks and sets nothing."""
    if isinstance(statement, TextClause):
        return bool(_TEXT_SELECT.match(statement.text)) and not _TEXT_SIDE_EFFECTS.search(
            statement.text
        )
    if getattr(statement, "is_select", False):
        return getattr(statement, "_for_update_arg", None) is None
    return False


class TrackingSession(Session):
    """The synchronous session under ``ReleasingAsyncSession``: it records in
    ``info`` that the current transaction must be kept."""


@event.listens_for(TrackingSession, "do_orm_execute")
def _note_statement(state: ORMExecuteState) -> None:
    if not reads_only(state.statement):
        state.session.info[HOLD] = True


@event.listens_for(TrackingSession, "after_flush")
def _note_flush(session: Session, _flush_context: Any) -> None:
    session.info[HOLD] = True


@event.listens_for(TrackingSession, "after_transaction_end")
def _forget(session: Session, transaction: Any) -> None:
    if transaction.parent is None:  # the outermost transaction ended
        session.info.pop(HOLD, None)


class ReleasingAsyncSession(AsyncSession):
    """An ``AsyncSession`` that ends a read-only transaction after each read."""

    sync_session_class = TrackingSession

    def releasable(self) -> bool:
        """Whether the current transaction only read, began on its own, and may
        end now without losing or committing anything."""
        sync = self.sync_session
        transaction = sync.get_transaction()
        return (
            transaction is not None
            and transaction.origin is SessionTransactionOrigin.AUTOBEGIN
            and not sync.info.get(HOLD)
            and not sync.in_nested_transaction()
            and not sync.expire_on_commit
            and not (sync.new or sync.dirty or sync.deleted)
        )

    async def release(self) -> None:
        """Give the connection back when the transaction only read."""
        if self.releasable():
            await self.commit()

    def _hold(self) -> None:
        self.sync_session.info[HOLD] = True

    async def execute(self, *args: Any, **kwargs: Any) -> Any:  # type: ignore[override]
        result = await super().execute(*args, **kwargs)
        # The rows are buffered (``prebuffer_rows``): the result outlives the connection.
        await self.release()
        return result

    async def scalar(self, *args: Any, **kwargs: Any) -> Any:  # type: ignore[override]
        value = await super().scalar(*args, **kwargs)
        await self.release()
        return value

    # ``scalars`` reads through ``execute``.

    async def get(self, *args: Any, **kwargs: Any) -> Any:  # type: ignore[override]
        found = await super().get(*args, **kwargs)
        await self.release()
        return found

    async def get_one(self, *args: Any, **kwargs: Any) -> Any:  # type: ignore[override]
        found = await super().get_one(*args, **kwargs)
        await self.release()
        return found

    async def connection(self, *args: Any, **kwargs: Any) -> Any:  # type: ignore[override]
        connection = await super().connection(*args, **kwargs)
        self._hold()
        return connection

    async def run_sync(self, *args: Any, **kwargs: Any) -> Any:  # type: ignore[override]
        self._hold()
        return await super().run_sync(*args, **kwargs)

    async def stream(self, *args: Any, **kwargs: Any) -> Any:  # type: ignore[override]
        self._hold()
        return await super().stream(*args, **kwargs)

    async def stream_scalars(self, *args: Any, **kwargs: Any) -> Any:  # type: ignore[override]
        self._hold()
        return await super().stream_scalars(*args, **kwargs)
