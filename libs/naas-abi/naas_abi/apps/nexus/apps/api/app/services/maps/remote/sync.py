"""Keep the seed registry in step with the maps of live remote modules.

Each API process holds its own registry (``app.state``), so each runs its own
refresh: once after boot (bounded, so a missing broker never delays the start),
then every ``interval`` seconds, which registers a module that started late or
whose manifests changed (a new digest).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.maps.manifests import (
    ManifestScan,
    register_remote_manifests,
    remote_digests,
)
from naas_abi.apps.nexus.apps.api.app.services.maps.remote.port import (
    RemoteMapsSource,
    RemoteMapsUnavailable,
)

logger = logging.getLogger(__name__)

DEFAULT_INTERVAL_SECONDS = 30.0
# The start waits this long for the first read, no more.
FIRST_WAIT_SECONDS = 5.0


class RemoteMapsSync:
    def __init__(
        self,
        app: Any,
        source: RemoteMapsSource,
        *,
        interval: float = DEFAULT_INTERVAL_SECONDS,
    ) -> None:
        self.app = app
        self.source = source
        self.interval = interval
        self._lock = asyncio.Lock()

    async def refresh(self) -> ManifestScan:
        """Register what changed since the last refresh; never raises for a
        discovery that cannot be read (logged, the next refresh tries again)."""
        async with self._lock:
            total = ManifestScan()
            try:
                modules = await self.source.read(remote_digests(self.app))
            except RemoteMapsUnavailable as exc:
                logger.debug("Maps: remote modules not read: %s", exc)
                return total
            for module in modules:
                scan = register_remote_manifests(
                    self.app, module.module_id, module.digest, module.manifests
                )
                total.feeds += scan.feeds
                total.basemaps += scan.basemaps
                total.issues += scan.issues
            return total

    async def run(self) -> None:
        """Refresh every ``interval`` seconds until cancelled."""
        while True:
            await asyncio.sleep(self.interval)
            try:
                await self.refresh()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - one bad refresh never ends the task
                logger.exception("Maps: remote modules refresh failed")


async def start_remote_maps_sync(
    app: Any,
    source: RemoteMapsSource,
    *,
    first_wait: float = FIRST_WAIT_SECONDS,
    interval: float = DEFAULT_INTERVAL_SECONDS,
) -> asyncio.Task[None]:
    """A first refresh, waited for at most ``first_wait`` seconds (the start goes on
    without it), then the periodic task, kept on ``app.state.maps_remote_sync``."""
    sync = RemoteMapsSync(app, source, interval=interval)
    try:
        await asyncio.wait_for(sync.refresh(), first_wait)
    except TimeoutError:
        logger.warning("Maps: remote modules not read within %ss at start", first_wait)
    except Exception:  # noqa: BLE001 - never fails the start
        logger.exception("Maps: remote modules refresh failed at start")
    task = asyncio.get_running_loop().create_task(sync.run())
    app.state.maps_remote_sync = task
    return task
