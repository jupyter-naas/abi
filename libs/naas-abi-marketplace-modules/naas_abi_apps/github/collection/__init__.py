"""Daily collection of the GitHub module: the ``collect_github`` job.

- ``config``: ``GitHubCollectionConfiguration`` (repositories, project boards,
  schedule);
- ``tables``: the dataset tables, in the module's own namespace;
- ``mapping``: rows, object keys and contents (pure functions);
- ``store``: batched upserts and object writes;
- ``collect``: the job's body.

``declare_collection_job`` declares the job, whose schedule comes from the
configuration; ``ABIModule.on_load`` calls it. See the module's README.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from naas_abi_apps.common.schedule import nats_cron
from naas_abi_sdk.jobs import Cron, JobContext, JobDescriptor

COLLECT_JOB = "collect_github"
COLLECT_TIMEOUT = timedelta(hours=1)

logger = logging.getLogger(__name__)


def collection_triggers(collection: Any) -> tuple[Cron, ...]:
    """The job's schedule: the configured cron in UTC when the collection is
    scheduled (``enabled``), else none (manual runs only). A cron NATS
    cannot take is logged and left out, not fatal to the module."""
    if not collection.scheduled:
        return ()
    try:
        return (Cron(nats_cron(collection.cron), time_zone="UTC"),)
    except ValueError as error:
        logger.error(
            "applications.github: collection.cron %r is not a schedule (%s); "
            "collect_github runs only when triggered",
            collection.cron,
            error,
        )
        return ()


def declare_collection_job(module: Any) -> JobDescriptor:
    """Declare ``collect_github`` on *module* (in ``on_load``): daily by
    default, one run at a time (an overlapping tick is SKIPPED, so two slots),
    retried up to three times (a rate limit, a network error)."""

    async def collect_github(ctx: JobContext) -> dict[str, Any]:
        from naas_abi_apps.github.collection.collect import run_collect_github

        return await run_collect_github(module, ctx)

    descriptor = JobDescriptor(
        name=COLLECT_JOB,
        description=(
            "Collect the issues, pull requests and project items of the configured "
            'GitHub repositories into the module\'s dataset ({"backfill": true}: '
            "the whole history)."
        ),
        triggers=collection_triggers(module.configuration.collection),
        max_concurrency=2,
        timeout=COLLECT_TIMEOUT,
        max_attempts=3,
        skip_if_running=True,
    )
    module.declare_job(descriptor, collect_github)
    return descriptor
