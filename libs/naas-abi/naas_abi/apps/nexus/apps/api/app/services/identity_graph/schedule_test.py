from __future__ import annotations

import asyncio

import pytest
from naas_abi.apps.nexus.apps.api.app.services.identity_graph.schedule import SyncSchedule


class _Syncs:
    def __init__(self) -> None:
        self.count = 0
        self.go_on = asyncio.Event()
        self.go_on.set()

    async def __call__(self) -> None:
        self.count += 1
        await self.go_on.wait()


async def _settle() -> None:
    await asyncio.sleep(0.05)


@pytest.mark.asyncio
async def test_a_burst_of_changes_is_one_sync() -> None:
    syncs = _Syncs()
    schedule = SyncSchedule(syncs, delay=0.01)
    for _ in range(5):
        schedule.ask()
    await _settle()
    assert syncs.count == 1

    schedule.ask()
    await _settle()
    assert syncs.count == 2


@pytest.mark.asyncio
async def test_a_change_during_a_sync_is_synced_after_it() -> None:
    syncs = _Syncs()
    syncs.go_on.clear()
    schedule = SyncSchedule(syncs, delay=0)
    schedule.ask()
    await _settle()
    assert syncs.count == 1

    schedule.ask()
    schedule.ask()
    await _settle()
    assert syncs.count == 1
    syncs.go_on.set()
    await _settle()
    assert syncs.count == 2


@pytest.mark.asyncio
async def test_a_change_in_a_worker_thread_is_synced_on_the_applications_loop() -> None:
    syncs = _Syncs()
    schedule = SyncSchedule(syncs, delay=0)
    await asyncio.to_thread(schedule.ask)
    await _settle()
    assert syncs.count == 0  # no loop known yet: the boot's sync reads everything

    schedule.bind(asyncio.get_running_loop())
    await asyncio.to_thread(schedule.ask)
    await _settle()
    assert syncs.count == 1


def test_without_a_loop_nothing_is_asked() -> None:
    SyncSchedule(_Syncs.__call__).ask()
