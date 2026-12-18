"""Leader-only work (#1795): two processes sharing one claims store run a job once."""

from __future__ import annotations

import asyncio

import pytest
from naas_abi.apps.nexus.apps.api.app.services.coordination.adapters.secondary.memory_job_claims import (  # noqa: E501
    MemoryJobClaims,
)
from naas_abi.apps.nexus.apps.api.app.services.coordination.leader import (
    periodically,
    run_claimed,
)
from naas_abi.apps.nexus.apps.api.app.services.coordination.port import JobClaimsPort


@pytest.mark.asyncio
async def test_a_job_started_by_every_process_runs_once() -> None:
    claims = MemoryJobClaims()
    runs: list[str] = []

    async def backfill(who: str) -> None:
        runs.append(who)

    ran = await asyncio.gather(
        *(
            run_claimed("drives.backfill", 60, lambda who=who: backfill(who), claims=claims)
            for who in ("first", "second", "third")
        )
    )

    assert len(runs) == 1
    assert sorted(ran) == [False, False, True]


@pytest.mark.asyncio
async def test_unreadable_claims_run_the_job_anyway() -> None:
    class Down(JobClaimsPort):
        async def claim(self, name: str, every_seconds: float) -> bool:
            raise ConnectionError("database down")

    runs: list[int] = []

    async def work() -> None:
        runs.append(1)

    assert await run_claimed("rate_limit.cleanup", 60, work, claims=Down()) is True
    assert runs == [1]


@pytest.mark.asyncio
async def test_a_periodic_job_runs_once_a_period_across_processes() -> None:
    claims = MemoryJobClaims()
    runs: list[str] = []

    def work(who: str):  # noqa: ANN202
        async def run() -> None:
            runs.append(who)

        return run

    tasks = [
        asyncio.create_task(periodically("purge", 0.1, work(who), claims=claims))
        for who in ("first", "second")
    ]
    await asyncio.sleep(0.35)
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)

    # About four periods in 0.35 s, one run each: never one per process (eight).
    assert 2 <= len(runs) <= 5


@pytest.mark.asyncio
async def test_a_failing_periodic_job_is_tried_again() -> None:
    attempts: list[int] = []

    async def work() -> None:
        attempts.append(1)
        raise RuntimeError("boom")

    task = asyncio.create_task(periodically("x", 0.02, work, claims=MemoryJobClaims()))
    try:
        for _ in range(200):
            if len(attempts) >= 3:
                break
            await asyncio.sleep(0.01)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    assert len(attempts) >= 3
