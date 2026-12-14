from __future__ import annotations

from datetime import datetime

import pytest
from naas_abi.apps.nexus.apps.api.app.services.auth.avatar_store_test import MemoryStorage
from naas_abi.apps.nexus.apps.api.app.services.organizations.logo_store import (
    archive_legacy_logo,
    legacy_logo_filenames,
    logo_url,
    public_logo_url,
    read_logo,
    save_logo,
)

T1 = datetime(2026, 12, 10, 9, 0, 0)
T2 = datetime(2026, 12, 10, 10, 0, 5)
PREFIX = "naas_abi/organization-drive/org-1/.settings/logos"


def test_logos_live_in_the_organization_drive_with_archives() -> None:
    storage = MemoryStorage()
    first = save_logo(storage, "org-1", "square", b"<svg/>", ".svg", T1)
    assert save_logo(storage, "org-1", "square", b"<svg/>", ".svg", T2).changed is False

    second = save_logo(storage, "org-1", "square", b"png", ".png", T2)

    assert first.changed and second.changed
    assert second.archived_key == "20261210T100005Z_logo-square.svg"
    assert storage.paths() == {
        f"{PREFIX}/logo-square.png",
        f"{PREFIX}/archives/20261210T100005Z_logo-square.svg",
    }
    stored = read_logo(storage, "org-1", "square")
    assert stored is not None and stored.extension == ".png" and stored.content == b"png"


def test_square_and_rectangle_are_kept_apart() -> None:
    storage = MemoryStorage()
    save_logo(storage, "org-1", "square", b"square", ".png", T1)
    save_logo(storage, "org-1", "rectangle", b"wide", ".webp", T1)

    square = read_logo(storage, "org-1", "square")
    rectangle = read_logo(storage, "org-1", "rectangle")
    assert square is not None and square.content == b"square"
    assert rectangle is not None and rectangle.content == b"wide"
    assert read_logo(storage, "org-2", "square") is None


def test_unknown_kind_is_refused() -> None:
    with pytest.raises(ValueError):
        save_logo(MemoryStorage(), "org-1", "banner", b"x", ".png", T1)


def test_url_is_under_api_and_changes_with_the_content() -> None:
    storage = MemoryStorage()
    first = save_logo(storage, "org-1", "square", b"one", ".png", T1)
    second = save_logo(storage, "org-1", "square", b"two", ".png", T2)

    url = logo_url("org-1", "square", first.digest)
    assert url == f"/api/organizations/org-1/logo/square?v={first.digest[:12]}"
    assert logo_url("org-1", "square", second.digest) != url
    assert logo_url("org-1", "rectangle", first.digest).startswith(
        "/api/organizations/org-1/logo/rectangle?v="
    )


def test_legacy_upload_paths_become_the_api_route() -> None:
    assert (
        public_logo_url("/uploads/org-logos/org-org-1-square.png")
        == "/api/organizations/org-1/logo/square"
    )
    assert (
        public_logo_url("/uploads/org-logos/org-2f0c-uuid-rectangle.svg")
        == "/api/organizations/2f0c-uuid/logo/rectangle"
    )
    # The web app saved back the legacy path behind its API base.
    assert (
        public_logo_url("https://api.example.test/uploads/org-logos/org-org-1-square.jpg")
        == "/api/organizations/org-1/logo/square"
    )
    # Anything else is resolved as any stored asset: absolute and /api URLs pass through.
    assert public_logo_url("https://cdn.example.com/acme.png") == "https://cdn.example.com/acme.png"
    assert public_logo_url("/api/organizations/org-1/logo/square?v=abc") == (
        "/api/organizations/org-1/logo/square?v=abc"
    )
    assert public_logo_url("/uploads/org-logos/../secret.png") == (
        "/uploads/org-logos/../secret.png"
    )
    assert public_logo_url(None) is None
    assert public_logo_url("") == ""


def test_legacy_filenames_and_archive() -> None:
    assert "org-org-1-square.png" in legacy_logo_filenames("org-1", "square")
    assert "org-org-1-rectangle.svg" in legacy_logo_filenames("org-1", "rectangle")

    storage = MemoryStorage()
    key = archive_legacy_logo(storage, "org-1", "org-org-1-square.png", b"old", T1)

    assert key == "20261210T090000Z_org-org-1-square.png"
    assert storage.paths() == {f"{PREFIX}/archives/20261210T090000Z_org-org-1-square.png"}
