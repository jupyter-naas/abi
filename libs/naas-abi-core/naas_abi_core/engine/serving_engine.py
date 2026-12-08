"""What the HTTP API apart from the engine (role ``api``, #1796) checks at start.

* The serving engine answers on NATS: its IAM's JWKS (``abi.iam.v1.jwks``,
  public, no credentials) within a bounded wait, else the process refuses to
  start with what to do.
* Its in-process IAM can sign with the keys the serving engine published: the
  private half of a live key is in this process's own secret adapters. A
  process that could not read them would publish keys of its own and retire the
  engine's (``services/iam/tokens.py``), so it refuses instead.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from naas_abi_core import logger

PROBE_TIMEOUT_SECONDS = 2.0


class ServingEngineUnreachable(RuntimeError):
    """No serving engine answered on NATS within the wait."""


class SigningKeysNotShared(RuntimeError):
    """This process cannot sign with the serving engine's keys."""


def jwks_probe(
    nats_url: str, *, timeout: float = PROBE_TIMEOUT_SECONDS
) -> Callable[[], Any]:
    """Ask the serving engine's IAM for its JWKS: answered only when it serves."""
    from naas_abi_core.engine.nats_credentials import jwks_over_nats

    return jwks_over_nats(nats_url, timeout=timeout)


def wait_for_serving_engine(
    probe: Callable[[], Any],
    *,
    timeout: float,
    interval: float = 1.0,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Return once ``probe`` succeeds; raise ``ServingEngineUnreachable`` when it
    still fails after ``timeout`` seconds."""
    deadline = clock() + timeout
    waited = False
    while True:
        try:
            probe()
            if waited:
                logger.info("The serving engine answers on NATS")
            return
        except Exception as exc:  # noqa: BLE001 - reported below when time is up
            last = exc
        remaining = deadline - clock()
        if remaining <= 0:
            raise ServingEngineUnreachable(
                f"No serving engine answered on NATS within {timeout:g}s ({last}). "
                "Start the engine process first (ABI_PROCESS_MODE=engine, "
                "python -m naas_abi_core.apps.engine) on the same NATS account, "
                "or raise nats.engine.serving_wait_seconds."
            ) from last
        if not waited:
            logger.info("Waiting for the serving engine to answer on NATS")
            waited = True
        sleep(min(interval, remaining))


def require_shared_signing_keys(iam: Any, *, now: datetime | None = None) -> None:
    """Refuse unless this process's IAM reads the private half of a live
    signing key the serving engine published in the shared store."""
    from naas_abi_core.services.iam.tokens import SIGNING_KEY_SECRET

    at = now or datetime.now(UTC)
    live = [
        record
        for record in iam.store.list_signing_keys()
        if record.activates_at <= at
        and (record.retires_at is None or at < record.retires_at)
    ]
    if not live:
        raise SigningKeysNotShared(
            "IAM's store holds no signing key yet: the serving engine publishes "
            "its first one when it starts. Start it first, on the same IAM store."
        )
    secrets = iam.secrets
    if secrets is None or not any(
        secrets.get(SIGNING_KEY_SECRET.format(kid=record.kid)) for record in live
    ):
        raise SigningKeysNotShared(
            "This process cannot read the private half of IAM's live signing "
            f"keys ({', '.join(r.kid for r in live)}): give it the serving "
            "engine's secret adapters (services.secret: the same .env or "
            "environment), so it signs with the engine's keys."
        )
