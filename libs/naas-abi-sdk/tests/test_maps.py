"""A module's maps manifests (artifacts/maps/): found like Nexus finds an
in-engine module's, named by a digest in the descriptor, served on the
instance's maps subject."""

import asyncio
import json
import sys
import types
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from naas_abi_proto.discovery.v1 import discovery_pb2 as pb

from naas_abi_sdk import maps as maps_module
from naas_abi_sdk.discovery import module_descriptor
from naas_abi_sdk.maps import (
    MapsHost,
    MapsManifest,
    call_maps,
    discover_maps,
    maps_digest,
    maps_subject,
    read_maps,
)
from naas_abi_sdk.module import BaseModule


def feed(slug: str) -> dict:
    return {
        "slug": slug,
        "name": slug.title(),
        "layers": [
            {
                "slug": f"{slug}-sites",
                "name": "Sites",
                "storage_path": f"maps/{slug}.geojson",
            }
        ],
    }


def write(path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        data if isinstance(data, str) else json.dumps(data), encoding="utf-8"
    )


@pytest.fixture
def module_dir(tmp_path, monkeypatch):
    """A package ``demo_maps`` whose artifacts/maps holds two feeds and a basemap."""
    package = tmp_path / "demo_maps"
    maps = package / "artifacts" / "maps"
    write(
        maps / "layers" / "facilities" / "acme" / "manifest.json",
        feed("acme-facilities"),
    )
    write(maps / "layers" / "offices" / "manifest.json", feed("offices"))
    write(maps / "layers" / "_draft" / "manifest.json", feed("draft"))
    write(maps / "layers" / "broken" / "manifest.json", "[1, 2]")
    write(
        maps / "basemaps" / "countries" / "manifest.json",
        {"slug": "countries", "name": "Countries", "renderer": {"kind": "tile"}},
    )
    write(package / "__init__.py", "")
    fake = types.ModuleType("demo_maps")
    fake.__file__ = str(package / "__init__.py")
    monkeypatch.setitem(sys.modules, "demo_maps", fake)
    return maps


def make_module():
    class DemoMaps(BaseModule):
        module_id = "demo.maps"

    DemoMaps.__module__ = "demo_maps"
    return DemoMaps


def test_read_maps_finds_feeds_and_basemaps_like_nexus(module_dir):
    found = read_maps(module_dir)
    assert [(m.kind, m.path) for m in found] == [
        ("feed", "layers/facilities/acme/manifest.json"),
        ("feed", "layers/offices/manifest.json"),
        ("basemap", "basemaps/countries/manifest.json"),
    ]
    assert json.loads(found[0].manifest_json)["slug"] == "acme-facilities"


def test_a_module_without_maps_has_none_and_an_empty_digest(tmp_path):
    assert read_maps(tmp_path / "nothing") == ()
    assert maps_digest(()) == ""


def test_the_descriptor_names_the_digest_of_the_manifests(module_dir):
    module = make_module()
    manifests = module.get_maps()
    assert discover_maps(module) == manifests
    digest = maps_digest(manifests)
    assert len(digest) == 64
    assert module_descriptor(module, "demo.maps", ()).maps_digest == digest


def test_the_digest_changes_with_a_manifest(module_dir):
    before = maps_digest(read_maps(module_dir))
    write(module_dir / "layers" / "offices" / "manifest.json", feed("offices-v2"))
    assert maps_digest(read_maps(module_dir)) != before


def test_declared_maps_win_over_discovery(module_dir):
    module = make_module()
    module.maps = (
        MapsManifest("feed", "layers/x/manifest.json", json.dumps(feed("x"))),
    )
    assert [m.path for m in module.get_maps()] == ["layers/x/manifest.json"]


def test_too_many_manifest_bytes_stop_the_start(module_dir, monkeypatch):
    monkeypatch.setattr(maps_module, "MAX_TOTAL_BYTES", 100)
    with pytest.raises(ValueError, match="at most 100 bytes"):
        read_maps(module_dir)


def test_maps_subject_is_the_instance_own():
    assert maps_subject("p", "sa1", "i-1") == "abi.mod.p.sa1.i-1.maps.manifests"


def test_the_host_answers_with_the_manifests_and_their_digest(module_dir):
    manifests = read_maps(module_dir)
    session = SimpleNamespace(
        client=SimpleNamespace(project="p", transport=None),
        service_account="sa1",
        instance_id="i-1",
    )
    host = MapsHost(session, manifests)
    sent = []

    class Msg:
        data = pb.MapsManifestsRequest().SerializeToString()
        reply = "_INBOX.abc.1"

    async def fake_reply(msg, data, headers=None):
        sent.append(pb.MapsManifestsResponse.FromString(data))

    original = maps_module.reply
    maps_module.reply = fake_reply
    try:
        asyncio.run(host._handle(Msg()))
        Msg.data = b"x" * (maps_module.MAX_REQUEST_BYTES + 1)
        asyncio.run(host._handle(Msg()))
    finally:
        maps_module.reply = original
    answer, refused = sent
    assert answer.digest == maps_digest(manifests)
    assert [m.path for m in answer.manifests] == [m.path for m in manifests]
    assert refused.error.code == "PAYLOAD_TOO_LARGE" and not refused.manifests


def test_call_maps_asks_the_instance_subject():
    transport = SimpleNamespace(
        call=AsyncMock(return_value=pb.MapsManifestsResponse(digest="d"))
    )
    answer = asyncio.run(call_maps(transport, "p", "i-1", service_account="sa1"))
    assert answer.digest == "d"
    subject, _request, response_type = transport.call.await_args.args
    assert subject == "abi.mod.p.sa1.i-1.maps.manifests"
    assert response_type is pb.MapsManifestsResponse
