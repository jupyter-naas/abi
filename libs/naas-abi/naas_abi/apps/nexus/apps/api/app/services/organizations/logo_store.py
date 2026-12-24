"""Organization logos in the organization's own drive (as workspace logos, #1970).

``naas_abi/organization-drive/<organization_id>/.settings/logos/``:

    logo-square.<ext>                     the square logo (sidebar, account menu)
    logo-rectangle.<ext>                  the wide logo (login page, headers)
    logo-light.<ext>, logo-dark.<ext>     decks: on light and on dark backgrounds (#2203)
    archives/<ts>_logo-<kind>.<ext>       previous logos

An upload identical to the current logo (same SHA-256) changes nothing;
otherwise the previous logo is archived first (``versioned_files``).

Logos uploaded before this layout were written to the API's local disk as
``/uploads/org-logos/org-<organization_id>-<kind>.<ext>`` (also stored behind
the API base, as the web app saves back what it shows): those values are
answered with the API route, which still serves the file where it exists.
"""

from __future__ import annotations

import re
from datetime import datetime
from urllib.parse import urlsplit

from naas_abi.apps.nexus.apps.api.app.services.files.drives.utils import versioned_files
from naas_abi.apps.nexus.apps.api.app.services.files.drives.utils.drive_roots import (
    organization_drive_root,
)
from naas_abi.apps.nexus.apps.api.app.utils.public_urls import resolve_stored_asset_url
from naas_abi_core.services.object_storage.ObjectStorageService import ObjectStorageService

LOGO_KINDS = ("square", "rectangle", "light", "dark")
LOGO_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg")

LEGACY_URL_PREFIX = "/uploads/org-logos/"
# The extensions the former upload routes wrote (from the content type).
LEGACY_EXTENSIONS = (".png", ".jpg", ".gif", ".webp", ".svg")
_LEGACY_NAME = re.compile(
    r"^org-(?P<org_id>[A-Za-z0-9][A-Za-z0-9_-]*)-(?P<kind>square|rectangle)"
    r"\.(?:png|jpg|gif|webp|svg)$"
)


def _basename(kind: str) -> str:
    if kind not in LOGO_KINDS:
        raise ValueError(f"Unknown organization logo kind: {kind}")
    return f"logo-{kind}"


def logo_prefix(organization_id: str) -> str:
    return f"{organization_drive_root(organization_id)}/.settings/logos"


def logo_url(organization_id: str, kind: str, digest: str) -> str:
    """URL stored on the organization; the digest changes with the logo, so caches refresh."""
    _basename(kind)
    return f"/api/organizations/{organization_id}/logo/{kind}?v={digest[:12]}"


def read_logo(
    storage: ObjectStorageService, organization_id: str, kind: str
) -> versioned_files.StoredImage | None:
    return versioned_files.read_image(
        storage, logo_prefix(organization_id), _basename(kind), LOGO_EXTENSIONS
    )


def save_logo(
    storage: ObjectStorageService,
    organization_id: str,
    kind: str,
    content: bytes,
    extension: str,
    now: datetime,
) -> versioned_files.ImageSaveResult:
    return versioned_files.save_image(
        storage,
        logo_prefix(organization_id),
        _basename(kind),
        content,
        extension,
        now,
        LOGO_EXTENSIONS,
    )


def legacy_logo_filenames(organization_id: str, kind: str) -> list[str]:
    """The names the former upload routes gave this logo on local disk."""
    _basename(kind)
    return [f"org-{organization_id}-{kind}{extension}" for extension in LEGACY_EXTENSIONS]


def _legacy_match(raw: str | None) -> re.Match[str] | None:
    if not raw:
        return None
    # The web app saves back what it shows: the legacy path behind its API base.
    path = urlsplit(raw).path if raw.startswith(("http://", "https://")) else raw
    if not path.startswith(LEGACY_URL_PREFIX):
        return None
    return _LEGACY_NAME.match(path[len(LEGACY_URL_PREFIX) :])


def legacy_logo_filename(raw: str | None) -> str | None:
    """The file name of a ``/uploads/org-logos/…`` value, or None for any other URL."""
    match = _legacy_match(raw)
    return match.group(0) if match is not None else None


def archive_legacy_logo(
    storage: ObjectStorageService,
    organization_id: str,
    filename: str,
    content: bytes,
    now: datetime,
) -> str:
    """Keep a logo from local disk in the drive's archives, as any replaced logo."""
    return versioned_files.archive(storage, logo_prefix(organization_id), filename, content, now)


def public_logo_url(raw: str | None) -> str | None:
    """An organization logo URL as stored, made loadable by a browser.

    A legacy ``/uploads/org-logos/org-<id>-<kind>.<ext>`` becomes the API route
    (under ``/api``, which every web host proxies); anything else is resolved as
    any stored asset (absolute URLs and ``/api/…`` paths pass through).
    """
    match = _legacy_match(raw)
    if match is not None:
        return f"/api/organizations/{match['org_id']}/logo/{match['kind']}"
    return resolve_stored_asset_url(raw)
