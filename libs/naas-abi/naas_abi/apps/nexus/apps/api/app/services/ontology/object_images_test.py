"""Images uploaded for icons live in the workspace's drive, recognised by their
bytes, within a per-workspace quota (#904, B5)."""

from __future__ import annotations

import pytest
from naas_abi.apps.nexus.apps.api.app.services.ontology import object_images
from naas_abi.apps.nexus.apps.api.app.services.ontology.object_images import (
    IconQuotaExceeded,
    icon_image_url,
    read_icon_image,
    save_icon_image,
    sniff_image,
)
from naas_abi_core.services.object_storage.ObjectStoragePort import Exceptions

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 32
GIF = b"GIF89a" + b"\x00" * 32
WEBP = b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"\x00" * 32
AVIF = b"\x00\x00\x00\x1cftypavif" + b"\x00" * 32
SVG = b'<?xml version="1.0"?>\n<svg xmlns="http://www.w3.org/2000/svg"/>'


class Storage:
    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], bytes] = {}

    def get_object(self, prefix: str, key: str) -> bytes:
        try:
            return self.objects[(prefix, key)]
        except KeyError:
            raise Exceptions.ObjectNotFound(f"{prefix}/{key}") from None

    def put_object(self, prefix: str, key: str, content: bytes) -> None:
        self.objects[(prefix, key)] = content

    def list_objects(self, prefix: str, queue=None) -> list[str]:
        found = [f"{p}/{k}" for p, k in self.objects if p == prefix]
        if not found:
            raise Exceptions.ObjectNotFound(prefix)
        return found


@pytest.mark.parametrize(
    ("content", "extension"),
    [(PNG, ".png"), (JPEG, ".jpg"), (GIF, ".gif"), (WEBP, ".webp"), (AVIF, ".avif"), (SVG, ".svg")],
)
def test_an_image_is_recognised_by_its_bytes(content: bytes, extension: str) -> None:
    assert sniff_image(content) == extension


@pytest.mark.parametrize(
    "content",
    [b"MZ\x90\x00 an executable", b"<html><script>alert(1)</script></html>", b"%PDF-1.7", b""],
)
def test_anything_else_is_not_an_image(content: bytes) -> None:
    assert sniff_image(content) is None


def test_an_image_is_kept_in_the_workspace_drive_under_its_digest() -> None:
    storage = Storage()

    name = save_icon_image(storage, "ws-1", PNG, quota=10)

    assert name.endswith(".png") and len(name) == 36
    assert ("naas_abi/workspace-drive/ws-1/.settings/icons", name) in storage.objects
    assert read_icon_image(storage, "ws-1", name) == (PNG, ".png")
    assert read_icon_image(storage, "ws-2", name) is None
    assert icon_image_url("ws-1", name) == f"/api/ontology/icons/images/{name}?workspace_id=ws-1"


def test_the_same_image_again_takes_no_more_room() -> None:
    storage = Storage()
    first = save_icon_image(storage, "ws-1", PNG, quota=1)

    assert save_icon_image(storage, "ws-1", PNG, quota=1) == first
    assert len(storage.objects) == 1


def test_past_the_quota_of_a_workspace_an_image_is_refused() -> None:
    storage = Storage()
    save_icon_image(storage, "ws-1", PNG, quota=2)
    save_icon_image(storage, "ws-1", JPEG, quota=2)

    with pytest.raises(IconQuotaExceeded):
        save_icon_image(storage, "ws-1", GIF, quota=2)
    # Another workspace has a quota of its own.
    save_icon_image(storage, "ws-2", GIF, quota=2)


def test_a_name_that_is_not_one_of_ours_reads_nothing() -> None:
    storage = Storage()
    storage.put_object(object_images.icon_image_prefix("ws-1"), "x.html", b"<html>")

    assert read_icon_image(storage, "ws-1", "x.html") is None
    assert read_icon_image(storage, "ws-1", "../../secret") is None
