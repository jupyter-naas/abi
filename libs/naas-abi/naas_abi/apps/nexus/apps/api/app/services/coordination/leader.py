"""Work one API process does for all of them (#1795), through ``JobClaimsPort``.

``run_claimed`` runs a job when this process's claim of it lands for the period; when
the claims cannot be read (the database answering nothing), it runs it anyway: the
jobs given to it are idempotent, so running twice costs work, never correctness,
while skipping would leave it undone. ``periodically`` does that every period, for
the life of a task.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.coordination import runtime
from naas_abi.apps.nexus.apps.api.app.services.coordination.port import JobClaimsPort
from naas_abi_core import logger


async def run_claimed(
    name: str,
    every_seconds: float,
    work: Callable[[], Awaitable[Any]],
    *,
    claims: JobClaimsPort | None = None,
) -> bool:
    """Run ``work`` if this process claims ``name`` for ``every_seconds``. Whether it ran."""
    store = claims or runtime.job_claims()
    try:
        mine = await store.claim(name, every_seconds)
    except Exception as exc:  # noqa: BLE001 - unknown: run it (idempotent), as one process did
        logger.warning(f"The claim of {name!r} could not be read, running it here: {exc!r}")
        mine = True
    if not mine:
        logger.debug(f"{name!r} runs in another API process this period")
        return False
    await work()
    return True


async def periodically(
    name: str,
    every_seconds: float,
    work: Callable[[], Awaitable[Any]],
    *,
    first_delay: float = 0.0,
    claims: JobClaimsPort | None = None,
) -> None:
    """Every ``every_seconds``, run ``work`` in the one process whose claim lands. Each
    process looks once a period; the claim must be a little under a period old, so the
    process that ran it last runs it next and none is skipped by a drift."""
    await asyncio.sleep(first_delay)
    while True:
        try:
            await run_claimed(name, every_seconds * 0.9, work, claims=claims)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - the next period tries again
            logger.error(f"{name!r} failed: {exc!r}")
        await asyncio.sleep(every_seconds)


__all__ = ["periodically", "run_claimed"]
