"""Startup, once the access move is made: levels become each organization's (#905).

Before #905 the platform's "Members" and "Viewers" were the level groups of every
organization at once: an admin of any of a person's workspaces moved them between the
two, and that changed what they did in every other organization too (finding B1 of
the security audit #904). Since #905 each organization (and each workspace in no
organization) owns its "Members" and "Viewers" (``levels.TopLevels``), and IAM lets only
the admins within that organization move someone between them.

``migrate`` waits for the access move (``access_model_v1``), which puts people in the
platform's groups, then has ``levels.convert_platform_groups`` put each of their people
in the level groups of each organization they belong to, at the level they had, and
turn the platform's two into the models' groups ("Member models", "Viewer models").
Nobody's decisions change (``org_levels_test.py``). It runs at every start, under the
moves' lock (``main``), and does nothing once the platform's groups are no longer level
groups; ``org_levels_v1`` is recorded in ``iam_migrations`` with its report the first
time.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.iam import runtime
from naas_abi.apps.nexus.apps.api.app.services.iam.levels import (
    LEVELS,
    Conversion,
    convert_platform_groups,
    models_moved,
)
from naas_abi_core.engine.call_context import as_service_account
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

MIGRATION_NAME = "org_levels_v1"
# The move that fills the platform's level groups it converts.
AFTER = "access_model_v1"

_log = logging.getLogger(__name__)


async def migrate(db: AsyncSession, *, iam: Any = None) -> Conversion | None:
    """Make the levels each organization's (see the module). None while it waits for
    the access move, or when there is nothing left to move."""
    from naas_abi.apps.nexus.apps.api.app.services.iam.container_names import recorded

    if not await recorded(db, AFTER):
        _log.warning("The move of the levels into each organization waits for %s", AFTER)
        return None
    service = iam if iam is not None else runtime.iam()

    def work() -> Conversion | None:
        with as_service_account("api"):
            levels = LEVELS.get(service)
            if models_moved(service, levels):
                return None
            return convert_platform_groups(service, levels)

    done = await run_in_threadpool(work)
    if done is not None:
        for principal_id, top, level in done.joined:
            _log.info("Level of %s in %s: %s (moved from the platform's)", principal_id, top, level)
        for account, level in done.accounts:
            _log.info("Level of the service account %s: %s, attached to it", account, level)
        if done.nowhere:
            _log.info(
                "%d person(s) of the platform's level groups belong to no organization: "
                "their level reached nothing and reaches nothing",
                len(done.nowhere),
            )
        _log.info(
            "Levels are each organization's: %d joined, platform groups %s hold the models only",
            len(done.joined),
            ", ".join(done.converted),
        )
    if not await recorded(db, MIGRATION_NAME):
        await db.execute(
            text(
                "INSERT INTO iam_migrations (name, applied_at, report) "
                "VALUES (:n, CURRENT_TIMESTAMP, :r)"
            ),
            {"n": MIGRATION_NAME, "r": json.dumps(done.to_dict() if done else {})},
        )
    await db.commit()
    return done


__all__ = ["AFTER", "MIGRATION_NAME", "migrate"]
