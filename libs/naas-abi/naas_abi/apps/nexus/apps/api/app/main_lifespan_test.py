"""The API's lifespan and its housekeeping start: a coroutine scheduled where a
context manager is (or the reverse) fails at start, which no route test sees."""

from __future__ import annotations

import asyncio
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

import pytest
from naas_abi import ABIModule, NexusConfig


@pytest.fixture(scope="module")
def main() -> ModuleType:
    """The API's module, imported as ``create_app`` would (an ABI module
    configured)."""
    config = SimpleNamespace(configuration=SimpleNamespace(nexus_config=NexusConfig()))
    with patch.object(ABIModule, "get_instance", return_value=config):
        from naas_abi.apps.nexus.apps.api.app import main as module
    return module


def test_the_lifespan_runs_the_start_and_the_shutdown(
    main: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    ran: list[str] = []

    async def startup(app) -> None:
        ran.append("start")

    async def shutdown(app) -> None:
        ran.append("stop")

    monkeypatch.setattr(main, "_startup", startup)
    monkeypatch.setattr(main, "_shutdown", shutdown)

    async def run() -> None:
        async with main.lifespan(object()):  # type: ignore[arg-type]
            ran.append("serve")

    asyncio.run(run())
    assert ran == ["start", "serve", "stop"]


def test_the_housekeeping_starts_the_git_token_sweep_as_api(
    main: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    from naas_abi.apps.nexus.apps.api.app.services.coding_environment import forge_access
    from naas_abi_core.engine.call_context import current_call_context

    seen: dict[str, str] = {}

    async def quiet() -> None:
        return None

    async def sweep_forever() -> None:
        seen["sweep"] = current_call_context().principal.id

    for name in (
        "_sync_identity_graph",
        "_backfill_drives",
        "_migrate_pending_invitations",
        "_complete_access_report",
    ):
        monkeypatch.setattr(main, name, quiet)
    monkeypatch.setattr(forge_access, "sweep_forever", sweep_forever)

    async def run() -> None:
        await asyncio.gather(*main._start_housekeeping())

    asyncio.run(run())
    assert seen == {"sweep": "api"}


def test_the_shutdown_cancels_the_housekeeping(main: ModuleType, monkeypatch) -> None:
    from types import SimpleNamespace

    from naas_abi.apps.nexus.apps.api.app.services.analytics import jobs

    monkeypatch.setattr(jobs, "stop_analytics_jobs", lambda: None)

    async def run() -> bool:
        task = asyncio.create_task(asyncio.sleep(3600))
        app = SimpleNamespace(state=SimpleNamespace(housekeeping=[task]))
        await main._shutdown(app)
        await asyncio.sleep(0)
        return task.cancelled()

    assert asyncio.run(run())
