# Nexus database sessions give their connection back between reads

- **Status:** Accepted
- **Date:** 2026-12-04
- **Relates to:** issue #1785 (API stalls under concurrency), epic #1756.

## Context

Under a read load of 30 to 40 virtual users on a single-node stack, the Nexus API's PostgreSQL pool
(10 + 20 connections) was entirely "idle in transaction" within about 20 seconds, with no query running
and no lock wait. Requests queued for a connection, many timed out after 30 s
(`QueuePool limit of size 10 overflow 20 reached`), and the session middleware, which also needs a
connection, failed closed, so some requests were answered 401. The API process used under one core
and its event loop stayed responsive (a health probe answered in 30 ms at the median).

`pg_stat_activity`, sampled every second during two runs, named the code that held the connections.
In 90% of the idle-in-transaction samples (2,077 of 2,310 in one run, 1,498 of 1,684 in the other),
the last statement was the `SELECT users ...` of `get_current_user`. The connection had then stayed idle
for 10 s at the median and up to 65 s. Over the same runs, the IAM store's own transactions (another
database) were never idle for more than 0.04 s.

The cause is the request-scoped session. `get_current_user` depends on `get_db`. Its first read begins
a transaction, and SQLAlchemy keeps the connection until the session commits, which happens after the
response is sent. In between, the route awaits IAM in worker threads, the engine, NATS and the other
services, each of them several times. Every waiting request therefore held a connection it no longer
used. Some routes also open a second session while waiting (IAM listers that run on the API loop, the
view check of the middleware), so a request holding one connection queued for another one behind
requests that held theirs.

`get_current_user_released` already avoided this on two hot paths, but each route had to opt in.

## Decision

- **`AsyncSessionLocal` makes `ReleasingAsyncSession`s** (`core/released_session.py`).
  - After each read (`execute`, `scalar`, `scalars`, `get`, `get_one`), the session commits a transaction
    that has only read. That returns its connection to the pool before the route awaits anything else.
  - A transaction that the code must keep is left alone. That covers a transaction that wrote (a DML
    or DDL statement, or a flush that sent changes), a `SELECT ... FOR UPDATE/SHARE`, a textual select
    calling an advisory lock, `set_config`, `nextval` and the like, a transaction begun with `begin()`,
    a savepoint, `connection()`, `run_sync` and streamed results, and pending changes not yet flushed.
  - So a request's writes still commit or roll back together, and the rollback in `get_db` still undoes
    them.
- **The behaviour is the same for every session** that `AsyncSessionLocal` makes: `get_db`, the session
  middleware, the IAM listers and the services that open their own session. No route has to opt in.
- **The pool is configurable**, with its former values as defaults: `DATABASE_POOL_SIZE` (10),
  `DATABASE_MAX_OVERFLOW` (20) and `DATABASE_POOL_TIMEOUT` (30 s).
- **A safety net is available**: `DATABASE_IDLE_IN_TRANSACTION_TIMEOUT_MS` sets PostgreSQL's
  `idle_in_transaction_session_timeout` on the API's connections. It defaults to 0, which keeps the
  server's setting.

## Consequences

- **Reads see the same data as before.** PostgreSQL runs these sessions in READ COMMITTED, where every
  statement already reads its own snapshot, so ending a read-only transaction between two reads changes
  nothing they see.
  - Objects stay loaded because the session does not expire on commit, and the identity map is kept.
  - A session made with `expire_on_commit=True` is never released.
- **Each released read costs a few more round trips**: a `COMMIT`, then on the next read a pool checkout
  with its pre-ping. That is fractions of a millisecond on a local network, against seconds of holding.
- **Code that must keep a read-only transaction** (for example a consistent multi-statement read under
  REPEATABLE READ) opens it explicitly with `begin()`. That has always been the way to say so.
- **What is not changed**:
  - The API still answers from one process that also runs the engine and its NATS adapters. A
    request's latency still includes its waits on IAM and NATS; they just no longer hold a database
    connection.
  - The next structural step is several API worker processes with the engine apart from them, so that
    a wait or a GIL-bound task of the engine (the connection warden re-deriving every module
    connection's permissions after each IAM change, for instance) no longer slows every user. It
    needs the engine's ownership lease, the IAM and settings caches and their invalidation to work
    across processes, which is a decision of its own.
- **The idle-in-transaction timeout is off by default.** A deployment that turns it on also turns a
  forgotten long transaction into an error. Enable it once the deployment's long write paths are known
  to commit before they wait. 60 s is a reasonable value.

## Update: reads in autocommit, pings outside a transaction (#1840)

The release still left the pool "idle in transaction" under load: 18 to 31 connections against 3 to 8
active at 150 users (#1797). Each released read was `BEGIN`, the statement and `COMMIT`, each a round
trip, plus the pre-ping of its checkout, which asyncpg runs as `BEGIN`, `;`, `ROLLBACK`. Between two of
them the connection is idle in a transaction, for as long as the event loop takes to come back to the
request. With many requests on one loop those gaps added up to most of the pool, and the PostgreSQL
variant of the #1785 test failed most runs (3 of 5): its probes saw the second read of another
request between two of its round trips. No request held a transaction across its own wait.

- **A read that would begin the transaction runs in autocommit.** When the session has no transaction,
  nothing to flush and nothing to keep, a plain read begins it on a connection in autocommit, and the
  read ends it, also when it fails. PostgreSQL runs the statement as a transaction of its own, so none
  is held for the read. A read inside a transaction already begun (a write, `begin()`, `FOR UPDATE`...)
  runs in it, as before, and a later write begins a transaction of its own.
- **Pooled connections rest in autocommit** (`ping_outside_a_transaction`, asyncpg only): the pre-ping
  is then a lone `;`, and the connection is back to its isolation level once checked out.
- A local load of 150 concurrent requests (read, 10 to 50 ms wait, read) on a pool of 10 + 20 with
  pre-ping went from about 18 connections idle in transaction and 0.3 active, on average over three
  runs, to none idle in transaction and 1.1 active.
