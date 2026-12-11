"""Maps manifests a module ships, served to Nexus.

A module ships its Maps feeds and basemaps as an in-engine module does, next to
its package::

    artifacts/maps/layers/**/manifest.json           a feed and its layers
    artifacts/maps/basemaps/<slug>/manifest.json     a basemap

Folders starting with ``_`` or ``.`` are skipped. Nexus validates each manifest
and registers it as a deployment seed (Nexus ``services/maps/manifests.py``).

The manifests stay out of the discovery descriptor: the registry snapshot is
bounded and a module's feeds can be many. The descriptor names their digest
(``ModuleDescriptor.maps_digest``); the instance serves them on
``abi.mod.<project>.<sa>.<instance>.maps.manifests`` (``discovery:GetModuleMaps``),
and Nexus asks again only when the digest changes. Keep this importable without
``nats`` (stdlib and proto only).
"""

from __future__ import annotations

import hashlib
import json
import logging
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from naas_abi_proto.discovery.v1 import discovery_pb2 as pb

from naas_abi_sdk.messages import reply

logger = logging.getLogger(__name__)

MAPS_DIR = Path("artifacts") / "maps"
LAYERS_FOLDER = "layers"
BASEMAPS_FOLDER = "basemaps"
MANIFEST = "manifest.json"
FEED = "feed"
BASEMAP = "basemap"
# One manifest is metadata: anything larger is left out (logged).
MAX_MANIFEST_BYTES = 64 * 1024
# What one answer carries, under the broker's usual 1 MiB message limit.
MAX_TOTAL_BYTES = 512 * 1024
MAX_MANIFESTS = 2000
MAX_REQUEST_BYTES = 4 * 1024


@dataclass(frozen=True)
class MapsManifest:
    """A manifest as the module ships it: its kind, its path under
    ``artifacts/maps/`` and its JSON text."""

    kind: str
    path: str
    manifest_json: str

    def to_pb(self) -> pb.MapsManifest:
        return pb.MapsManifest(
            kind=self.kind, path=self.path, manifest_json=self.manifest_json
        )

    @classmethod
    def from_pb(cls, value: pb.MapsManifest) -> MapsManifest:
        return cls(value.kind, value.path, value.manifest_json)


def _hidden(path: Path, root: Path) -> bool:
    return any(
        part.startswith(("_", ".")) for part in path.relative_to(root).parts[:-1]
    )


def _read(path: Path, maps_dir: Path, kind: str) -> MapsManifest | None:
    relative = path.relative_to(maps_dir).as_posix()
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        logger.warning("Maps manifest %s not read: %s", relative, exc)
        return None
    if len(text.encode("utf-8")) > MAX_MANIFEST_BYTES:
        logger.warning(
            "Maps manifest %s left out: over %d bytes", relative, MAX_MANIFEST_BYTES
        )
        return None
    try:
        data = json.loads(text)
    except ValueError as exc:
        logger.warning("Maps manifest %s left out: not JSON (%s)", relative, exc)
        return None
    if not isinstance(data, dict):
        logger.warning("Maps manifest %s left out: not a JSON object", relative)
        return None
    return MapsManifest(kind, relative, text)


def read_maps(maps_dir: Path) -> tuple[MapsManifest, ...]:
    """The feeds (``layers/**``) then the basemaps (``basemaps/*``) under
    ``maps_dir``, each sorted by path. A manifest that is not a JSON object is
    left out (logged); more than ``MAX_MANIFESTS`` or ``MAX_TOTAL_BYTES`` stops
    the start."""
    found: list[MapsManifest] = []
    layers = maps_dir / LAYERS_FOLDER
    if layers.is_dir():
        for path in sorted(layers.rglob(MANIFEST)):
            if not _hidden(path, layers) and (item := _read(path, maps_dir, FEED)):
                found.append(item)
    basemaps = maps_dir / BASEMAPS_FOLDER
    if basemaps.is_dir():
        for path in sorted(basemaps.glob(f"*/{MANIFEST}")):
            if not _hidden(path, basemaps) and (item := _read(path, maps_dir, BASEMAP)):
                found.append(item)
    if len(found) > MAX_MANIFESTS:
        raise ValueError(f"A module serves at most {MAX_MANIFESTS} maps manifests")
    total = sum(len(m.manifest_json.encode("utf-8")) for m in found)
    if total > MAX_TOTAL_BYTES:
        raise ValueError(
            f"A module's maps manifests take at most {MAX_TOTAL_BYTES} bytes ({total} found)"
        )
    return tuple(found)


def module_maps_dir(module_type: type) -> Path:
    """``artifacts/maps`` next to the module's package (its ``__init__.py``)."""
    module = sys.modules.get(module_type.__module__)
    file = getattr(module, "__file__", None)
    if not file:
        return Path("/nonexistent") / MAPS_DIR
    return Path(file).resolve().parent / MAPS_DIR


def discover_maps(module_type: type) -> tuple[MapsManifest, ...]:
    """Every maps manifest the module's package ships."""
    return read_maps(module_maps_dir(module_type))


def maps_digest(manifests: Iterable[MapsManifest]) -> str:
    """The sha256 (hex) of ``manifests``; empty when there are none."""
    items = sorted(manifests, key=lambda m: (m.kind, m.path))
    if not items:
        return ""
    digest = hashlib.sha256()
    for item in items:
        for part in (item.kind, item.path, item.manifest_json):
            digest.update(part.encode("utf-8"))
            digest.update(b"\0")
    return digest.hexdigest()


def maps_subject(project: str, service_account: str, instance_id: str) -> str:
    return f"abi.mod.{project}.{service_account or '-'}.{instance_id}.maps.manifests"


async def call_maps(
    transport: Any, project: str, instance_id: str, *, service_account: str
) -> pb.MapsManifestsResponse:
    """Ask one instance for its maps manifests (Nexus does)."""
    return await transport.call(
        maps_subject(project, service_account, instance_id),
        pb.MapsManifestsRequest(),
        pb.MapsManifestsResponse,
    )


class MapsHost:
    """Serves a module's maps manifests on its instance's subject."""

    def __init__(self, session: Any, manifests: Iterable[MapsManifest]) -> None:
        self.session = session
        self.manifests = tuple(manifests)
        self.digest = maps_digest(self.manifests)
        self.subscription: Any = None

    async def start(self) -> None:
        from naas_abi_sdk.broker_flush import flush_to_broker

        nc = await self.session.client.transport.connect()
        self.subscription = await nc.subscribe(
            maps_subject(
                self.session.client.project,
                self.session.service_account,
                self.session.instance_id,
            ),
            cb=self._handle,
        )
        await flush_to_broker(nc)

    async def close(self) -> None:
        if self.subscription is not None:
            await self.subscription.unsubscribe()
            self.subscription = None

    def _answer(self, data: bytes) -> pb.MapsManifestsResponse:
        if len(data) > MAX_REQUEST_BYTES:
            return pb.MapsManifestsResponse(
                error={"code": "PAYLOAD_TOO_LARGE", "message": "Request too large"}
            )
        try:
            pb.MapsManifestsRequest.FromString(data)
        except Exception:  # noqa: BLE001 - a malformed request is answered as one
            return pb.MapsManifestsResponse(
                error={"code": "INVALID_ARGUMENT", "message": "Malformed request"}
            )
        return pb.MapsManifestsResponse(
            manifests=[m.to_pb() for m in self.manifests], digest=self.digest
        )

    async def _handle(self, msg: Any) -> None:
        if msg.reply:
            await reply(msg, self._answer(msg.data).SerializeToString())
