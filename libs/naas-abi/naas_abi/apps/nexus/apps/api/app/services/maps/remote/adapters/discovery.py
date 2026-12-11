"""RemoteMapsSource over NATS discovery and the instances' maps subject.

A module's descriptor names the digest of its maps manifests
(``maps_digest``); a READY instance serves them on
``abi.mod.<project>.<sa>.<instance>.maps.manifests`` (SDK
``naas_abi_sdk.maps``). Only modules whose digest Nexus does not hold yet are
asked. SDK transports are bound to the loop that created them, so one client is
kept per running loop. The SDK is the core ``[nats]`` extra: import it only
here, never at module import time.
"""

from __future__ import annotations

import asyncio
import logging
import weakref
from collections.abc import Callable, Mapping
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.maps.remote.port import (
    RemoteManifest,
    RemoteMapsUnavailable,
    RemoteModuleMaps,
)

_log = logging.getLogger(__name__)

CONTRACT_MAJOR = 1
PAGE_SIZE = 100


def _maps_subject(project: str, service_account: str, instance_id: str) -> str:
    from naas_abi_sdk.maps import maps_subject

    return maps_subject(project, service_account, instance_id)


async def _call_maps(transport: Any, subject: str) -> Any:
    from naas_abi_proto.discovery.v1 import discovery_pb2 as pb

    return await transport.call(subject, pb.MapsManifestsRequest(), pb.MapsManifestsResponse)


class DiscoveryRemoteMapsSource:
    def __init__(
        self,
        client_factory: Callable[[], tuple[Any, Any, str]],
        *,
        call_maps: Callable[[Any, str], Any] | None = None,
    ) -> None:
        """``client_factory`` returns (DiscoveryClient, Transport, discovery project)."""
        self._factory = client_factory
        self._call_maps = call_maps or _call_maps
        self._clients: weakref.WeakKeyDictionary[
            asyncio.AbstractEventLoop, tuple[Any, Any, str]
        ] = weakref.WeakKeyDictionary()

    def _client(self) -> tuple[Any, Any, str]:
        loop = asyncio.get_running_loop()
        if loop not in self._clients:
            self._clients[loop] = self._factory()
        return self._clients[loop]

    async def _live(self, discovery: Any) -> dict[str, tuple[str, list[tuple[str, str]]]]:
        """module_id -> (its digest, the (service account, instance id) of each
        READY instance), for the modules that serve maps."""
        found: dict[str, tuple[str, list[tuple[str, str]]]] = {}
        after = ""
        while True:
            page, after = await discovery.list_modules(limit=PAGE_SIZE, after_instance_id=after)
            for instance in page:
                digest = getattr(instance, "maps_digest", "")
                if (
                    not digest
                    or instance.status != "READY"
                    or instance.contract_major != CONTRACT_MAJOR
                ):
                    continue
                _, instances = found.setdefault(instance.module_id, (digest, []))
                instances.append((instance.service_account, instance.instance_id))
            if not after:
                return found

    async def read(self, known: Mapping[str, str]) -> list[RemoteModuleMaps]:
        discovery, transport, project = self._client()
        try:
            live = await self._live(discovery)
        except Exception as exc:  # noqa: BLE001 - no broker, no discovery: try later
            raise RemoteMapsUnavailable(str(exc)) from exc
        changed: list[RemoteModuleMaps] = []
        for module_id, (digest, instances) in sorted(live.items()):
            if known.get(module_id) == digest:
                continue
            fetched = await self._fetch(transport, project, module_id, digest, instances)
            if fetched is not None:
                changed.append(fetched)
        return changed

    async def _fetch(
        self,
        transport: Any,
        project: str,
        module_id: str,
        digest: str,
        instances: list[tuple[str, str]],
    ) -> RemoteModuleMaps | None:
        """Ask the module's instances in turn; the first answer wins."""
        for service_account, instance_id in instances:
            subject = _maps_subject(project, service_account, instance_id)
            try:
                answer = await self._call_maps(transport, subject)
            except Exception as exc:  # noqa: BLE001 - another replica may answer
                _log.warning("Maps: %s did not serve its manifests: %s", module_id, exc)
                continue
            if answer.error.code:
                _log.warning(
                    "Maps: %s refused its manifests: %s %s",
                    module_id,
                    answer.error.code,
                    answer.error.message,
                )
                continue
            return RemoteModuleMaps(
                module_id,
                # During a rollout the answer may come from another version: its
                # own digest names what it sent, and the next read sees the change.
                answer.digest or digest,
                tuple(RemoteManifest(m.kind, m.path, m.manifest_json) for m in answer.manifests),
            )
        return None
