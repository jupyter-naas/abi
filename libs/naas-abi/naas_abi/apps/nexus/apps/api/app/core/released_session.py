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

A read that would begin the transaction runs in autocommit (#1840): the
database runs the statement as a transaction of its own, so it never holds one
for the read, not even between the read and the ``COMMIT`` that would end it.
Those gaps were short but many: under load, while the event loop served other
requests, they kept most of the pool "idle in transaction" with few statements
running. A read inside a transaction already begun (a write, ``begin()``...)
runs in that transaction, as before.

PostgreSQL runs Nexus's sessions in READ COMMITTED, where each statement already
reads its own snapshot: ending a read-only transaction between two reads, or
running a read in autocommit, changes nothing they see. Objects stay loaded (the
session must not expire on commit, ``AsyncSessionLocal`` does not), and so does
the identity map.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable
from typing import Any

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from sqlalchemy.orm import ORMExecuteState, Session, SessionTransactionOrigin
from sqlalchemy.sql.elements import TextClause

# ``Session.info`` key: this transaction must be kept until the code ends it.
HOLD = "nexus.released_session.hold"
# ``Session.info`` keys: a read of ``ReleasingAsyncSession`` is running, and the
# transaction it began is in autocommit (its connection's isolation level).
_READING = "nexus.released_session.reading"
_ON_ITS_OWN = "nexus.released_session.on_its_own"
_AUTOCOMMIT = {"isolation_level": "AUTOCOMMIT"}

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
    session = state.session
    if not reads_only(state.statement):
        session.info[HOLD] = True
    elif session.info.get(_READING) and _begins_nothing(session):
        # The read would begin the transaction: begin it on a connection in
        # autocommit, which the read then ends (``ReleasingAsyncSession._read``).
        session.connection(bind_arguments=state.bind_arguments, execution_options=_AUTOCOMMIT)
        session.info[_ON_ITS_OWN] = True


def _keeps_nothing(session: Session) -> bool:
    """Whether ending the session's transaction now loses or commits nothing."""
    return (
        not session.info.get(HOLD)
        and not session.expire_on_commit
        and not (session.new or session.dirty or session.deleted)
    )


def _begins_nothing(session: Session) -> bool:
    """Whether the session has no transaction, and may end the one a read would begin."""
    return not session.in_transaction() and _keeps_nothing(session)


@event.listens_for(TrackingSession, "after_flush")
def _note_flush(session: Session, _flush_context: Any) -> None:
    session.info[HOLD] = True


@event.listens_for(TrackingSession, "after_transaction_end")
def _forget(session: Session, transaction: Any) -> None:
    if transaction.parent is None:  # the outermost transaction ended
        session.info.pop(HOLD, None)
        session.info.pop(_ON_ITS_OWN, None)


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
            and not sync.in_nested_transaction()
            and _keeps_nothing(sync)
        )

    async def release(self) -> None:
        """Give the connection back when the transaction only read."""
        if self.releasable():
            await self.commit()

    def _hold(self) -> None:
        self.sync_session.info[HOLD] = True

    async def _read(self, read: Awaitable[Any]) -> Any:
        """Await ``read`` (not started yet); a transaction it began in autocommit
        ends with it, even when it fails, so no later write runs in autocommit.
        Then release."""
        info = self.sync_session.info
        info[_READING] = True
        try:
            found = await read
        except Exception:
            if info.get(_ON_ITS_OWN):
                # Nothing to undo in autocommit; a rollback would expire every loaded object.
                await self.commit()
            raise
        finally:
            info.pop(_READING, None)
        await self.release()
        return found

    async def execute(self, *args: Any, **kwargs: Any) -> Any:  # type: ignore[override]
        # The rows are buffered (``prebuffer_rows``): the result outlives the connection.
        return await self._read(super().execute(*args, **kwargs))

    async def scalar(self, *args: Any, **kwargs: Any) -> Any:  # type: ignore[override]
        return await self._read(super().scalar(*args, **kwargs))

    # ``scalars`` reads through ``execute``.

    async def get(self, *args: Any, **kwargs: Any) -> Any:  # type: ignore[override]
        return await self._read(super().get(*args, **kwargs))

    async def get_one(self, *args: Any, **kwargs: Any) -> Any:  # type: ignore[override]
        return await self._read(super().get_one(*args, **kwargs))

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


def ping_outside_a_transaction(engine: AsyncEngine) -> None:
    """Make ``engine``'s pre-ping begin no transaction (#1840).

    asyncpg pings a connection in a transaction of its own (``BEGIN``, ``;``,
    ``ROLLBACK``: three round trips, the connection "idle in transaction"
    between them) unless the connection is in autocommit. A released session
    checks a connection out for each read, so under load those pings kept many
    connections idle in transaction. A pooled connection rests in autocommit,
    where the ping is a lone ``;``, and is back to its isolation level once
    checked out. Other drivers are left as they are.
    """
    if engine.dialect.driver != "asyncpg":
        return
    pool = engine.sync_engine.pool

    @event.listens_for(pool, "checkin")
    def _rest_in_autocommit(dbapi_connection: Any, _record: Any) -> None:
        if dbapi_connection is not None:
            dbapi_connection.autocommit = True

    @event.listens_for(pool, "checkout")
    def _back_to_its_isolation_level(dbapi_connection: Any, _record: Any, _proxy: Any) -> None:
        dbapi_connection.autocommit = False
