"""The maps manifests remote modules serve (SDK ``naas_abi_sdk.maps``).

A module that runs apart from the engine (its own worker, registered in NATS
discovery) ships its Maps feeds and basemaps like an in-engine module, under
``artifacts/maps/``. Its discovery descriptor names only their digest; the
instance serves the manifests themselves. Nexus reads them through this port and
registers them as deployment seeds (``manifests.register_remote_manifests``),
as it registers an in-engine module's at start.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class RemoteManifest:
    """A manifest as the module ships it: ``feed`` or ``basemap``, its path under
    ``artifacts/maps/``, and its JSON text."""

    kind: str
    path: str
    manifest_json: str


@dataclass(frozen=True)
class RemoteModuleMaps:
    module_id: str
    digest: str
    manifests: tuple[RemoteManifest, ...]


class RemoteMapsUnavailable(Exception):
    """Discovery could not be read: nothing changes, the next read tries again."""


class RemoteMapsSource(Protocol):
    async def read(self, known: Mapping[str, str]) -> list[RemoteModuleMaps]:
        """The maps of each live remote module whose digest is not ``known[module_id]``.

        A module that serves no maps is left out, and so is one whose manifests could
        not be fetched this time (logged; asked again next read). Raises
        ``RemoteMapsUnavailable`` when discovery itself cannot be read."""
        ...
