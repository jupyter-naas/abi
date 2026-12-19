"""A RemoteMapsSource over a fixed list, for tests and deployments without NATS."""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from naas_abi.apps.nexus.apps.api.app.services.maps.remote.port import (
    RemoteMapsUnavailable,
    RemoteModuleMaps,
)


class InMemoryRemoteMapsSource:
    def __init__(self, modules: Iterable[RemoteModuleMaps] = ()) -> None:
        self.modules = list(modules)
        self.unavailable = ""
        self.reads = 0

    async def read(self, known: Mapping[str, str]) -> list[RemoteModuleMaps]:
        self.reads += 1
        if self.unavailable:
            raise RemoteMapsUnavailable(self.unavailable)
        return [m for m in self.modules if known.get(m.module_id) != m.digest]
