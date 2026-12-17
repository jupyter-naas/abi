"""The Cockpit's manifest: no shipped demo password (#904 Cn2), and the API its
page calls as its user, declared for Nexus (#904 G2)."""

from __future__ import annotations

import json
from pathlib import Path

from naas_abi_marketplace.domains.personnel.apps.cockpit import ABIModule

MANIFEST = json.loads(
    (Path(__file__).parent / "manifest.json").read_text(encoding="utf-8")
)


def test_no_demo_credentials_ship_with_the_cockpit() -> None:
    assert "demo_password" not in MANIFEST and "demo_login" not in MANIFEST
    assert ABIModule.Configuration.model_fields["demo_password"].default == ""
    assert "demo" not in (ABIModule.Configuration.__doc__ or "")


def test_the_cockpit_declares_the_api_its_page_calls() -> None:
    # web/lib/api.js, config.js and registry.js call /api/personnel-cockpit/...
    assert MANIFEST["api_paths"] == ["/api/personnel-cockpit"]
