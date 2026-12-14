"""The discovery adapter asks only modules whose maps changed, one READY instance each."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from naas_abi.apps.nexus.apps.api.app.services.maps.remote.adapters.discovery import (
    DiscoveryRemoteMapsSource,
)
from naas_abi.apps.nexus.apps.api.app.services.maps.remote.adapters.in_memory import (
    InMemoryRemoteMapsSource,
)
from naas_abi.apps.nexus.apps.api.app.services.maps.remote.factory import (
    build_remote_maps_source,
)
from naas_abi.apps.nexus.apps.api.app.services.maps.remote.port import RemoteMapsUnavailable
from naas_abi_proto.discovery.v1 import discovery_pb2 as pb


def instance(module_id, instance_id, digest="d1", status="READY", sa="sa1"):
    return SimpleNamespace(
        module_id=module_id,
        instance_id=instance_id,
        service_account=sa,
        status=status,
        contract_major=1,
        maps_digest=digest,
    )


class Discovery:
    def __init__(self, *pages, fail=False):
        self.pages = list(pages)
        self.fail = fail

    async def list_modules(self, *, limit, after_instance_id):
        if self.fail:
            raise OSError("no broker")
        index = int(after_instance_id or 0)
        more = str(index + 1) if index + 1 < len(self.pages) else ""
        return tuple(self.pages[index]), more


def source(discovery, answers):
    asked = []

    async def call_maps(transport, subject):
        asked.append(subject)
        answer = answers[subject]
        if isinstance(answer, Exception):
            raise answer
        return answer

    return DiscoveryRemoteMapsSource(lambda: (discovery, None, "p"), call_maps=call_maps), asked


def manifests(digest):
    return pb.MapsManifestsResponse(
        digest=digest,
        manifests=[pb.MapsManifest(kind="feed", path="layers/a/manifest.json", manifest_json="{}")],
    )


def test_only_modules_with_a_new_digest_are_asked_and_a_replica_may_answer():
    discovery = Discovery(
        [
            instance("demo.maps", "i-1"),
            instance("demo.maps", "i-2"),
            instance("demo.plain", "i-3", digest=""),
        ],
        [instance("demo.known", "i-4"), instance("demo.starting", "i-5", status="STARTING")],
    )
    maps, asked = source(
        discovery,
        {
            "abi.mod.p.sa1.i-1.maps.manifests": TimeoutError("gone"),
            "abi.mod.p.sa1.i-2.maps.manifests": manifests("d1"),
        },
    )
    found = asyncio.run(maps.read({"demo.known": "d1"}))
    assert [(m.module_id, m.digest) for m in found] == [("demo.maps", "d1")]
    assert found[0].manifests[0].path == "layers/a/manifest.json"
    assert asked == ["abi.mod.p.sa1.i-1.maps.manifests", "abi.mod.p.sa1.i-2.maps.manifests"]


def test_a_module_that_refuses_is_left_for_the_next_read():
    refused = pb.MapsManifestsResponse(error={"code": "PERMISSION_DENIED", "message": "no"})
    maps, _ = source(
        Discovery([instance("demo.maps", "i-1")]),
        {"abi.mod.p.sa1.i-1.maps.manifests": refused},
    )
    assert asyncio.run(maps.read({})) == []


def test_an_unreadable_discovery_is_unavailable():
    maps, _ = source(Discovery([], fail=True), {})
    with pytest.raises(RemoteMapsUnavailable):
        asyncio.run(maps.read({}))


def test_without_nats_discovery_the_source_is_empty():
    assert isinstance(build_remote_maps_source(None), InMemoryRemoteMapsSource)
    assert isinstance(
        build_remote_maps_source(SimpleNamespace(discovery=None)), InMemoryRemoteMapsSource
    )
    assert isinstance(
        build_remote_maps_source(
            SimpleNamespace(discovery=SimpleNamespace(project="p"), nats_url="nats://x")
        ),
        DiscoveryRemoteMapsSource,
    )
