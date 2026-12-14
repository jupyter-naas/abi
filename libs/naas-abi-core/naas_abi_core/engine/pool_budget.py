"""The PostgreSQL connections a deployment can open, against a budget (#1797).

Each pool opens at most ``size + overflow`` connections per process that holds
it. With the engine apart (``ABI_PROCESS_MODE=api``) and N API workers:

| Pool | Processes |
|---|---|
| IAM's store (``services.iam.store``, postgres) | N API workers, plus the engine process |
| The document store (``services.document``, postgresql) | the engine process |
| The event store (``services.event``, postgresql) | the engine process |
| A module's own (Nexus's database) | the processes the module says |

In ``all`` (one process) every pool counts once. The total is logged at the
start of each API process; above ``ABI_DB_MAX_CONNECTIONS`` (the server's
``max_connections``, less what other clients need) it is a warning. The pools
open lazily, so the total is a ceiling, reached only under a burst.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

MAX_CONNECTIONS_ENV = "ABI_DB_MAX_CONNECTIONS"

# SQLAlchemy's QueuePool overflow when none is given (IAM's store before #1797).
SQLALCHEMY_DEFAULT_OVERFLOW = 10
# psycopg_pool's default maximum in the document and event adapters.
PSYCOPG_DEFAULT_MAX_SIZE = 10

_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class PoolShare:
    """One pool: ``size + overflow`` connections in each of ``processes``."""

    name: str
    size: int
    overflow: int
    processes: int

    @property
    def per_process(self) -> int:
        return self.size + self.overflow

    @property
    def connections(self) -> int:
        return self.per_process * self.processes

    def describe(self) -> str:
        return (
            f"{self.name} ({self.size}+{self.overflow}) x {self.processes} = "
            f"{self.connections}"
        )


def _adapter_config(adapter_configuration: Any) -> tuple[str, Mapping[str, Any]]:
    adapter = str(getattr(adapter_configuration, "adapter", "") or "")
    config = getattr(adapter_configuration, "config", None) or {}
    if not isinstance(config, Mapping):
        config = config.model_dump() if hasattr(config, "model_dump") else {}
    return adapter, config


def _psycopg_share(name: str, adapter_configuration: Any) -> PoolShare | None:
    adapter, config = _adapter_config(adapter_configuration)
    if adapter != "postgresql":
        return None
    size = int(config.get("pool_max_size") or PSYCOPG_DEFAULT_MAX_SIZE)
    # psycopg_pool: min_size=1 .. max_size, no overflow beyond it; one process
    # (the engine's, or the only one).
    return PoolShare(name, size, 0, 1)


def kernel_pool_shares(
    services_configuration: Any,
    *,
    mode: str,
    workers: int,
    environ: Mapping[str, str] | None = None,
) -> list[PoolShare]:
    """The kernel services' PostgreSQL pools, from ``services:``.

    ``mode``/``workers`` are those of the API: in ``api`` the API workers hold
    IAM's store in process (and the engine one more); the document and event
    stores are the engine's alone, the API reaches them over NATS. ``environ``
    is the API process's: its ``ABI_IAM_*`` pool settings count for the API
    workers (and the single process of ``all``); the engine's share is read
    from the configuration, the engine's environment being its own.
    """
    shares: list[PoolShare] = []
    iam = getattr(getattr(services_configuration, "iam", None), "store", None)
    if iam is not None and getattr(iam, "adapter", None) == "postgres":
        if mode == "api":
            size, overflow = iam.pool_limits(workers, environ)
            shares.append(PoolShare("IAM store (API workers)", size, overflow, workers))
            size, overflow = iam.pool_limits(1)
            shares.append(PoolShare("IAM store (engine)", size, overflow, 1))
        else:
            size, overflow = iam.pool_limits(1, environ)
            shares.append(PoolShare("IAM store", size, overflow, 1))
    document = getattr(services_configuration, "document", None)
    share = _psycopg_share(
        "document store", getattr(document, "document_adapter", None)
    )
    if share is not None:
        shares.append(share)
    event = getattr(services_configuration, "event", None)
    share = _psycopg_share("event store", getattr(event, "event_adapter", None))
    if share is not None:
        shares.append(share)
    return shares


def max_connections_budget(environ: Mapping[str, str], log: Any = None) -> int | None:
    """``ABI_DB_MAX_CONNECTIONS``, or None (unset, or not a positive integer)."""
    log = log or _log
    value = environ.get(MAX_CONNECTIONS_ENV, "").strip()
    if not value:
        return None
    try:
        budget = int(value)
    except ValueError:
        budget = 0
    if budget < 1:
        log.warning(
            f"{MAX_CONNECTIONS_ENV}={value!r} is not a positive number of "
            "connections: no budget is checked"
        )
        return None
    return budget


def report_pool_budget(
    shares: Iterable[PoolShare], budget: int | None, log: Any = None
) -> int:
    """Log the pools and their total; warn above ``budget``. Returns the total.

    ``log`` is a logger with ``info`` and ``warning`` taking one message (the
    standard library's or loguru's); by default this module's.
    """
    log = log or _log
    shares = list(shares)
    total = sum(share.connections for share in shares)
    detail = "; ".join(share.describe() for share in shares) or "none"
    within = f", budget {budget} ({MAX_CONNECTIONS_ENV})" if budget is not None else ""
    log.info(f"PostgreSQL pools: at most {total} connections in all ({detail}){within}")
    if budget is not None and total > budget:
        log.warning(
            f"PostgreSQL pools can open {total} connections, above "
            f"{MAX_CONNECTIONS_ENV}={budget}: under a burst, requests would fail with "
            "'too many clients'. Lower the pools (DATABASE_POOL_SIZE / "
            "DATABASE_MAX_OVERFLOW, services.iam.store.pool_size / max_overflow, the "
            "stores' pool_max_size) or the workers (ABI_API_WORKERS), or raise the "
            f"server's max_connections ({detail})"
        )
    return total
