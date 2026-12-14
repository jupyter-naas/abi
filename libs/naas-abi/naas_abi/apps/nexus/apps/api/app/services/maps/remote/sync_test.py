"""Remote modules' maps reach the seed registry when Nexus sees them, late ones too."""

from __future__ import annotations

import asyncio
import json

from fastapi import FastAPI
from naas_abi.apps.nexus.apps.api.app.core import config
from naas_abi.apps.nexus.apps.api.app.core.config import (
    OrganizationSeedConfig,
    WorkspaceSeedConfig,
)
from naas_abi.apps.nexus.apps.api.app.services.maps.adapters.primary.workspace_defaults import (
    report_unknown_workspace_map_ids,
)
from naas_abi.apps.nexus.apps.api.app.services.maps.remote.adapters.in_memory import (
    InMemoryRemoteMapsSource,
)
from naas_abi.apps.nexus.apps.api.app.services.maps.remote.port import (
    RemoteManifest,
    RemoteModuleMaps,
)
from naas_abi.apps.nexus.apps.api.app.services.maps.remote.sync import (
    RemoteMapsSync,
    start_remote_maps_sync,
)
from naas_abi.apps.nexus.apps.api.app.services.maps.seeds import maps_seed_registry

DATA = "maps/acme.geojson"


def acme(digest: str = "d1", slug: str = "acme-facilities") -> RemoteModuleMaps:
    manifest = {
        "slug": slug,
        "name": "Acme",
        "layers": [{"slug": f"{slug}-sites", "name": "Sites", "storage_path": DATA}],
    }
    return RemoteModuleMaps(
        "demo.maps",
        digest,
        (RemoteManifest("feed", "layers/acme/manifest.json", json.dumps(manifest)),),
    )


def test_a_refresh_registers_a_module_seen_late_and_skips_one_unchanged() -> None:
    app = FastAPI()
    source = InMemoryRemoteMapsSource()
    sync = RemoteMapsSync(app, source)
    assert asyncio.run(sync.refresh()).feeds == []
    source.modules.append(acme())
    assert [f.layout.id for f in asyncio.run(sync.refresh()).feeds] == ["acme-facilities"]
    assert asyncio.run(sync.refresh()).feeds == []  # same digest: not asked again
    assert "acme-facilities" in maps_seed_registry(app).layouts


def test_an_unavailable_discovery_changes_nothing_and_raises_nothing() -> None:
    app = FastAPI()
    source = InMemoryRemoteMapsSource([acme()])
    source.unavailable = "no broker"
    sync = RemoteMapsSync(app, source)
    assert asyncio.run(sync.refresh()).feeds == []
    source.unavailable = ""
    assert [f.layout.id for f in asyncio.run(sync.refresh()).feeds] == ["acme-facilities"]


def test_a_feed_a_remote_module_provides_is_not_reported_unknown(monkeypatch) -> None:
    monkeypatch.setattr(
        config.settings,
        "organizations",
        [
            OrganizationSeedConfig(
                name="Example",
                slug="example",
                workspaces=[
                    WorkspaceSeedConfig(
                        name="Erin", slug="erin", maps={"feeds": ["acme-facilities"]}
                    )
                ],
            )
        ],
    )
    app = FastAPI()
    assert report_unknown_workspace_map_ids(app) == {"erin": ["feed 'acme-facilities'"]}
    asyncio.run(RemoteMapsSync(app, InMemoryRemoteMapsSource([acme()])).refresh())
    assert report_unknown_workspace_map_ids(app) == {}


def test_run_refreshes_on_its_interval_until_cancelled() -> None:
    app = FastAPI()
    source = InMemoryRemoteMapsSource()
    sync = RemoteMapsSync(app, source, interval=0.01)

    async def scenario() -> None:
        task = asyncio.create_task(sync.run())
        await asyncio.sleep(0.05)
        source.modules.append(acme())
        await asyncio.sleep(0.05)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())
    assert source.reads >= 3
    assert "acme-facilities" in maps_seed_registry(app).layouts


def test_the_start_waits_a_bounded_time_for_the_first_read() -> None:
    class Slow(InMemoryRemoteMapsSource):
        async def read(self, known):
            await asyncio.sleep(10)
            return []

    async def scenario(source) -> FastAPI:
        app = FastAPI()
        task = await start_remote_maps_sync(app, source, first_wait=0.05, interval=60)
        assert app.state.maps_remote_sync is task and not task.done()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return app

    asyncio.run(scenario(Slow()))
    app = asyncio.run(scenario(InMemoryRemoteMapsSource([acme()])))
    assert "acme-facilities" in maps_seed_registry(app).layouts
