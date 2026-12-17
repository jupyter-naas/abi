"""Images uploaded for ontology and graph icons, in the workspace's own drive.

``naas_abi/workspace-drive/<workspace_id>/.settings/icons/<digest>.<ext>``: the
name is the first 32 hex characters of the image's SHA-256, so the same image
uploaded again takes no more room. An image is recognised by its bytes, never by
its file name (``sniff_image``); a workspace keeps at most
``usage_limits.icon_images_per_workspace`` of them. They are served to the
workspace's people only, by ``GET /api/ontology/icons/images/{name}`` (#904, B5).
"""

from __future__ import annotations

import hashlib
import re
from urllib.parse import quote

from naas_abi.apps.nexus.apps.api.app.services.files.drives.utils.drive_roots import (
    workspace_drive_root,
)
from naas_abi_core.services.object_storage.ObjectStoragePort import Exceptions
from naas_abi_core.services.object_storage.ObjectStorageService import ObjectStorageService

ICON_IMAGE_NAME = re.compile(r"[0-9a-f]{32}\.(?:png|jpg|gif|webp|avif|svg)")
ICON_IMAGE_URL = re.compile(
    r"/api/ontology/icons/images/[0-9a-f]{32}\.(?:png|jpg|gif|webp|avif|svg)"
    r"\?workspace_id=[A-Za-z0-9_.~%-]{1,300}"
)
MEDIA_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".avif": "image/avif",
    ".svg": "image/svg+xml",
}


class IconQuotaExceeded(Exception):
    """The workspace already keeps as many icon images as it may."""


def sniff_image(content: bytes) -> str | None:
    """The extension of the image ``content`` is, from its bytes; None for
    anything that is not one of the images an icon may be."""
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if content.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if content.startswith((b"GIF87a", b"GIF89a")):
        return ".gif"
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return ".webp"
    if content[4:8] == b"ftyp" and content[8:12] in (b"avif", b"avis"):
        return ".avif"
    head = content[:4096].lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if head.startswith((b"<svg", b"<?xml", b"<!--", b"<!doctype svg")) and b"<svg" in head:
        try:
            content.decode("utf-8")
        except UnicodeDecodeError:
            return None
        return ".svg"
    return None


def icon_image_prefix(workspace_id: str) -> str:
    return f"{workspace_drive_root(workspace_id)}/.settings/icons"


def icon_image_url(workspace_id: str, name: str) -> str:
    return f"/api/ontology/icons/images/{name}?workspace_id={quote(workspace_id, safe='')}"


def _names(storage: ObjectStorageService, prefix: str) -> set[str]:
    try:
        entries = storage.list_objects(prefix)
    except Exceptions.ObjectNotFound:
        return set()
    return {entry.rsplit("/", 1)[-1] for entry in entries}


def save_icon_image(
    storage: ObjectStorageService, workspace_id: str, content: bytes, *, quota: int
) -> str:
    """Keep ``content`` (an image ``sniff_image`` recognises) for ``workspace_id``
    and return its name. Raises ``IconQuotaExceeded`` when the workspace already
    keeps ``quota`` other images (0: no quota), ``ValueError`` for a non-image."""
    extension = sniff_image(content)
    if extension is None:
        raise ValueError("Not an image")
    name = f"{hashlib.sha256(content).hexdigest()[:32]}{extension}"
    prefix = icon_image_prefix(workspace_id)
    kept = {entry for entry in _names(storage, prefix) if ICON_IMAGE_NAME.fullmatch(entry)}
    if name in kept:
        return name
    if quota > 0 and len(kept) >= quota:
        raise IconQuotaExceeded(f"This workspace already keeps {quota} icon images")
    storage.put_object(prefix, name, content)
    return name


def read_icon_image(
    storage: ObjectStorageService, workspace_id: str, name: str
) -> tuple[bytes, str] | None:
    """The image ``name`` of ``workspace_id`` and its extension; None when there is
    no such image or ``name`` is not one of an icon image."""
    if not ICON_IMAGE_NAME.fullmatch(name):
        return None
    try:
        content = storage.get_object(icon_image_prefix(workspace_id), name)
    except Exceptions.ObjectNotFound:
        return None
    return content, "." + name.rsplit(".", 1)[-1]
