"""Who lists, opens and links apps: IAM decides alone, on the real router."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from naas_abi.apps.nexus.apps.api.app.core.config import FeatureFlagsConfig
from naas_abi.apps.nexus.apps.api.app.services.apps.adapters.primary import (
    apps__primary_adapter__FastAPI as adapter,
)
from naas_abi.apps.nexus.apps.api.app.services.apps.pages_sso import verify_pages_sso_token
from naas_abi.apps.nexus.apps.api.app.services.apps.remote import access
from naas_abi.apps.nexus.apps.api.app.services.auth import credentials
from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.primary.auth__primary_adapter__dependencies import (  # noqa: E501
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import ModuleScope
from naas_abi.apps.nexus.apps.api.app.services.iam.testing import NexusIam
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam.names import PLATFORM

APP = "acme.ops:map"


def _world(flags: FeatureFlagsConfig | None, monkeypatch):
    nexus = NexusIam(flags)
    scope = nexus.workspace("org-1", "ws-1")
    nexus.workspace("org-1", "ws-2")
    for user in ("owner", "admin", "member", "viewer"):
        nexus.grant(user, user, scope)
    nexus.user("stranger")

    catalog = (
        adapter._build_app_info("acme.ops", Path("/modules/map"), {"name": "Map"}).model_copy(
            update={"installed": True}
        ),
    )

    async def no_remote():
        return ()

    monkeypatch.setattr(adapter, "_scan_apps_catalog", lambda: catalog)
    monkeypatch.setattr(adapter, "_remote_apps_catalog", no_remote)

    async def the_named_workspace(user_id, app_id, workspace_id):
        return workspace_id

    # The workspace a remote app opens in reads the database (access.py): the one asked for.
    monkeypatch.setattr(access, "remote_app_workspace", the_named_workspace)
    app = FastAPI()
    app.include_router(adapter.router, prefix="/api/apps")
    app.include_router(adapter.public_router, prefix="/api/apps")
    user = {"id": "member"}
    app.dependency_overrides[get_current_user_required] = lambda: SimpleNamespace(
        id=user["id"], email=f"{user['id']}@example.com"
    )

    def as_(user_id: str) -> AsyncClient:
        user["id"] = user_id
        return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")

    return nexus, as_, scope


@pytest.fixture
def world(monkeypatch):
    # Every role holds the apps section, so only the action's level decides.
    flags = FeatureFlagsConfig(
        enabled_features=["apps", "chat"],
        role_baseline={role: ["apps", "chat"] for role in ("owner", "admin", "member", "viewer")},
    )
    nexus, as_, scope = _world(flags, monkeypatch)
    # Links are grants IAM stores: the same IAM makes them.
    previous = credentials.configure_iam(lambda: nexus.iam)
    try:
        with nexus.installed():
            yield SimpleNamespace(as_=as_, iam=nexus, scope=scope)
    finally:
        credentials.configure_iam(previous)


@pytest.mark.asyncio
async def test_who_holds_the_app_lists_it_and_a_stranger_nothing(world) -> None:
    world.iam.allow_scope("admin", ModuleScope("app", "acme.ops", "map"), world.scope)
    for role in ("viewer", "member", "admin", "owner"):
        async with world.as_(role) as http:
            listed = await http.get("/api/apps/?workspace_id=ws-1")
            assert listed.status_code == 200, role
            expected = [APP] if role == "admin" else []
            assert [a["app_id"] for a in listed.json()["apps"]] == expected, role
            # No on/off: the listing carries no workspace state.
            assert all("enabled" not in a for a in listed.json()["apps"]), role
    async with world.as_("stranger") as http:
        assert (await http.get("/api/apps/?workspace_id=ws-1")).status_code == 403
    async with world.as_("admin") as http:
        assert (await http.get("/api/apps/?workspace_id=ws-2")).status_code == 403


@pytest.mark.asyncio
async def test_a_grant_of_one_app_lists_and_opens_that_app_alone(world, monkeypatch) -> None:
    catalog = adapter._scan_apps_catalog()
    other = adapter._build_app_info("acme.ops", Path("/modules/chart"), {"name": "Chart"})
    monkeypatch.setattr(adapter, "_scan_apps_catalog", lambda: (*catalog, other))
    world.iam.allow_scope("member", ModuleScope("app", "acme.ops", "map"), world.scope)
    link = {"workspace_id": "ws-1", "path_prefix": "/app-html/acme/ops/map/"}
    async with world.as_("member") as http:
        listed = await http.get("/api/apps/?workspace_id=ws-1")
        assert [a["app_id"] for a in listed.json()["apps"]] == [APP]
        assert (await http.post("/api/apps/access-token", json=link)).status_code == 200
        chart = {**link, "path_prefix": "/app-html/acme/ops/chart/"}
        assert (await http.post("/api/apps/access-token", json=chart)).status_code == 403
        # Not in another workspace.
        listed = await http.get("/api/apps/?workspace_id=ws-2")
        assert listed.status_code == 403


@pytest.mark.asyncio
async def test_a_listing_names_its_workspace(world) -> None:
    async with world.as_("viewer") as http:
        assert (await http.get("/api/apps/")).status_code == 422


@pytest.mark.asyncio
async def test_the_per_workspace_app_switch_is_gone(world) -> None:
    async with world.as_("admin") as http:
        assert (await http.get("/api/apps/ws-1")).status_code in (404, 405)
        assert (await http.post("/api/apps/ws-1", json={"app_id": APP})).status_code in (404, 405)
        for method in ("get", "patch", "delete"):
            kwargs = {"json": {"enabled": True}} if method == "patch" else {}
            answered = await getattr(http, method)(f"/api/apps/ws-1/{APP}", **kwargs)
            assert answered.status_code in (404, 405), method


@pytest.mark.asyncio
async def test_links_to_an_app_are_minted_for_those_who_may_open_it(world) -> None:
    link = {"workspace_id": "ws-1", "path_prefix": "/app-html/acme/ops/map/"}
    remote = {"workspace_id": "ws-1", "module_id": "acme.research", "app": "console"}
    for role in ("viewer", "member", "admin"):
        async with world.as_(role) as http:
            assert (await http.post("/api/apps/access-token", json=link)).status_code == 403, role
            assert (await http.post("/api/apps/remote-grant", json=remote)).status_code == 403, role
        world.iam.allow_scope(role, ModuleScope("app", "acme.ops", "map"), world.scope)
        world.iam.allow_scope(role, ModuleScope("app", "acme.research", "console"), world.scope)
    for role in ("viewer", "member", "admin"):
        async with world.as_(role) as http:
            assert (await http.post("/api/apps/access-token", json=link)).status_code == 200, role
            assert (await http.post("/api/apps/remote-grant", json=remote)).status_code == 200, role
    async with world.as_("admin") as http:
        # A link opens one app: a lock naming none, or no lock, is refused.
        for prefix in (None, "/app-html/", "/app-html/acme/ops/other/"):
            unlocked = {**link, "path_prefix": prefix}
            assert (await http.post("/api/apps/access-token", json=unlocked)).status_code == 400
    async with world.as_("stranger") as http:
        assert (await http.post("/api/apps/access-token", json=link)).status_code == 403
        assert (await http.post("/api/apps/remote-grant", json=remote)).status_code == 403
    async with world.as_("admin") as http:
        assert (
            await http.post("/api/apps/access-token", json={**link, "workspace_id": "ws-2"})
        ).status_code == 403
        assert (
            await http.post("/api/apps/remote-grant", json={**remote, "workspace_id": "ws-2"})
        ).status_code == 403
        # The workspace names the resource: a link request without one is invalid.
        assert (await http.post("/api/apps/access-token", json={})).status_code == 422


@pytest.mark.asyncio
async def test_an_app_of_a_dotted_module_path_opens_by_its_id_or_its_folder(
    world, monkeypatch
) -> None:
    """``naas_abi_marketplace.domains.personnel:cockpit`` is served from
    ``/app-html/naas_abi_marketplace/domains/personnel/cockpit/``: the link is
    locked to that folder, whether the client names the app or the folder."""
    module = "naas_abi_marketplace.domains.personnel"
    cockpit = adapter._build_app_info(module, Path("/modules/cockpit"), {"name": "Cockpit"})
    monkeypatch.setattr(adapter, "_scan_apps_catalog", lambda: (cockpit,))
    folder = "/app-html/naas_abi_marketplace/domains/personnel/cockpit/"
    world.iam.allow_scope("admin", ModuleScope("app", module, "cockpit"), world.scope)
    async with world.as_("admin") as http:
        by_id = await http.post(
            "/api/apps/access-token", json={"workspace_id": "ws-1", "app_id": cockpit.app_id}
        )
        assert by_id.status_code == 200, by_id.text
        assert by_id.json()["path_prefix"] == folder
        by_folder = await http.post(
            "/api/apps/access-token", json={"workspace_id": "ws-1", "path_prefix": folder}
        )
        assert by_folder.json()["path_prefix"] == folder
        # The two-segment prefix an old client sent names no app.
        truncated = {
            "workspace_id": "ws-1",
            "path_prefix": "/app-html/naas_abi_marketplace/domains/",
        }
        assert (await http.post("/api/apps/access-token", json=truncated)).status_code == 400
        # An app_id and a lock that is not its folder disagree.
        both = {"workspace_id": "ws-1", "app_id": cockpit.app_id, "path_prefix": "/app-html/x/"}
        assert (await http.post("/api/apps/access-token", json=both)).status_code == 400
        unknown = {"workspace_id": "ws-1", "app_id": "acme.ops:nothing"}
        assert (await http.post("/api/apps/access-token", json=unknown)).status_code == 400
    async with world.as_("member") as http:
        refused = {"workspace_id": "ws-1", "app_id": cockpit.app_id}
        assert (await http.post("/api/apps/access-token", json=refused)).status_code == 403
    world.iam.allow_scope("member", ModuleScope("app", module, "cockpit"), world.scope)
    async with world.as_("member") as http:
        allowed = {"workspace_id": "ws-1", "app_id": cockpit.app_id}
        assert (await http.post("/api/apps/access-token", json=allowed)).status_code == 200


def test_a_path_lock_names_the_catalog_app_it_covers(monkeypatch) -> None:
    catalog = (adapter._build_app_info("acme.ops", Path("/modules/map"), {"name": "Map"}),)
    monkeypatch.setattr(adapter, "_scan_apps_catalog", lambda: catalog)

    assert adapter._app_id_of_prefix("/app-html/acme/ops/map/") == APP
    assert adapter._app_id_of_prefix("/app-html/acme/ops/map") == APP
    assert adapter._app_id_of_prefix("/app-html/acme/ops/other/") == "-"
    assert adapter._app_id_of_prefix(None) == "-"


@pytest.mark.asyncio
async def test_the_apps_section_does_not_gate_opening_an_app(monkeypatch) -> None:
    # The deployment defaults: members hold no "apps" section, which is the
    # settings page. The app's module scope alone decides who opens it.
    nexus, as_, scope = _world(None, monkeypatch)
    with nexus.installed():
        nexus.allow_scope("member", ModuleScope("app", "acme.ops", "map"), scope)
        async with as_("member") as http:
            listed = await http.get("/api/apps/?workspace_id=ws-1")
            assert [a["app_id"] for a in listed.json()["apps"]] == [APP]


# -- IAM alone: no set, no workspace switch --------------------------------------------


@pytest.mark.asyncio
async def test_the_listing_is_exactly_what_iam_allows(world, monkeypatch) -> None:
    """Every app of every module is listed to whom a policy allows it, and an app
    a policy denies is gone from the listing and refused, for every role."""
    catalog = adapter._scan_apps_catalog()
    other = adapter._build_app_info("acme.market", Path("/modules/prices"), {"name": "Prices"})
    monkeypatch.setattr(adapter, "_scan_apps_catalog", lambda: (*catalog, other))
    world.iam.allow_scope("member", ModuleScope("app", "acme.market", "prices"), world.scope)
    async with world.as_("member") as http:
        listed = await http.get("/api/apps/?workspace_id=ws-1")
        assert [a["app_id"] for a in listed.json()["apps"]] == ["acme.market:prices"]
    # Admins and owners granted every app of the module.
    for role in ("admin", "owner"):
        world.iam.allow(role, ["module:OpenApp"], ["${scope}/module:app/*"], world.scope)
    # A Deny in a policy is how a workspace stops offering an app.
    map_resource = ModuleScope("app", "acme.ops", "map").resource(PLATFORM).removeprefix(PLATFORM)
    with as_service_account("engine"):
        deny = world.iam.iam.create_policy(
            "no-map",
            {
                "version": "2026-10-13",
                "statements": [
                    {
                        "effect": "Deny",
                        "actions": ["module:OpenApp"],
                        "resources": [f"${{scope}}/{map_resource}"],
                    }
                ],
            },
        )
        for role in ("admin", "owner"):
            world.iam.iam.attach_policy(deny.id, world.iam.principal(role), world.scope)
    for role in ("admin", "owner"):
        async with world.as_(role) as http:
            listed = await http.get("/api/apps/?workspace_id=ws-1")
            assert APP not in [a["app_id"] for a in listed.json()["apps"]], role
            link = {"workspace_id": "ws-1", "app_id": APP}
            assert (await http.post("/api/apps/access-token", json=link)).status_code == 403


@pytest.mark.asyncio
async def test_an_admin_or_owner_with_no_policy_lists_and_opens_no_app(world) -> None:
    """Nothing but a policy lists an app: an admin or owner of the workspace
    holding no module scope there sees none and opens none."""
    link = {"workspace_id": "ws-1", "app_id": APP}
    remote = {"workspace_id": "ws-1", "module_id": "acme.ops", "app": "map"}
    for role in ("member", "admin", "owner"):
        async with world.as_(role) as http:
            assert (await http.get("/api/apps/?workspace_id=ws-1")).json()["apps"] == [], role
            assert (await http.post("/api/apps/access-token", json=link)).status_code == 403
            assert (await http.post("/api/apps/remote-grant", json=remote)).status_code == 403


@pytest.mark.asyncio
async def test_a_link_names_the_grant_url_the_app_opens_at(world) -> None:
    """#904 G2: the web app frames ``/app-module/<grant>/…`` on the API origin,
    sandboxed, never ``/app-html/`` on its own origin."""
    world.iam.allow_scope("member", ModuleScope("app", "acme.ops", "map"), world.scope)
    async with world.as_("member") as http:
        answer = await http.post(
            "/api/apps/access-token", json={"workspace_id": "ws-1", "app_id": APP}
        )
    body = answer.json()
    assert answer.status_code == 200
    assert body["path"] == f"/app-module/{body['access_token']}/acme/ops/map/"
    assert body["path_prefix"] == "/app-html/acme/ops/map/"


@pytest.mark.asyncio
async def test_the_listing_hands_out_no_demo_credentials(world, monkeypatch) -> None:
    """#904 Cn2: a manifest's or a module configuration's demo login and
    password reached every user who may open the app."""
    app = adapter._build_app_info(
        "acme.ops",
        Path("/modules/map"),
        {"name": "Map", "demo_login": "demo@acme", "demo_password": "demo1234"},
    ).model_copy(update={"installed": True})
    monkeypatch.setattr(adapter, "_scan_apps_catalog", lambda: (app,))
    world.iam.allow_scope("member", ModuleScope("app", "acme.ops", "map"), world.scope)
    async with world.as_("member") as http:
        listed = await http.get("/api/apps/?workspace_id=ws-1")
    assert listed.status_code == 200
    assert "demo1234" not in listed.text and "demo@acme" not in listed.text
    assert all("demo_password" not in a and "demo_login" not in a for a in listed.json()["apps"])


def _pem() -> str:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    return key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()


def _sso_catalog(monkeypatch, **settings):
    """Apps of one module, each a portal on its own host, the hostnames each
    organization registers (ws-1 and ws-2 are org-1's), and the live settings the
    SSO route reads (overridable per test)."""
    from naas_abi.apps.nexus.apps.api.app.services.apps.pages_sso import PagesSsoPortal

    portal = adapter._build_app_info(
        "acme.portal", Path("/modules/site"), {"name": "Site", "url": "https://portal.example.com"}
    )
    other = adapter._build_app_info(
        "acme.portal", Path("/modules/other"), {"name": "Other", "url": "https://other.example.com"}
    )
    monkeypatch.setattr(adapter, "_scan_apps_catalog", lambda: (portal, other))
    live = SimpleNamespace(
        pages_sso_signing_key=_pem(),
        pages_sso_portals=[
            PagesSsoPortal(
                organization="org-1",
                hostnames=["portal.example.com", "other.example.com", "localhost"],
            ),
            PagesSsoPortal(organization="beta", hostnames=["portal.two.example"]),
        ],
        pages_sso_expire_seconds=60,
        nexus_env="local",
        frontend_url="http://localhost:3042",
        nexus_dev_app_urls="",
    )
    for name, value in settings.items():
        setattr(live, name, value)
    monkeypatch.setattr(adapter, "_live_settings", lambda: live)

    async def organization_of(workspace_id):
        return {"ws-1": ("org-1", "one"), "ws-2": ("org-1", "one")}.get(workspace_id)

    monkeypatch.setattr(adapter, "workspace_organization", organization_of)
    return portal, other, live


def _verify(live, token: str, audience: str, organization_id: str = "org-1", **kwargs):
    from naas_abi.apps.nexus.apps.api.app.services.apps.pages_sso import public_jwks

    return verify_pages_sso_token(
        token,
        jwks=public_jwks(live.pages_sso_signing_key),
        audience=audience,
        organization_id=organization_id,
        **kwargs,
    )


def _deny(world, role: str, action: str, resource: str) -> None:
    with as_service_account("engine"):
        policy = world.iam.iam.create_policy(
            f"deny-{role}-{action}",
            {
                "version": "2026-10-13",
                "statements": [{"effect": "Deny", "actions": [action], "resources": [resource]}],
            },
        )
        world.iam.iam.attach_policy(policy.id, world.iam.principal(role), world.scope)


async def _sso(http, **body):
    return await http.post("/api/apps/sso-token", json={"workspace_id": "ws-1", **body})


@pytest.mark.asyncio
async def test_sso_without_app_id_is_refused_for_everyone(world, monkeypatch) -> None:
    """The form without ``app_id`` is gone: 422 for everyone, a member holding
    ``nexus:UseApp`` (every member's by default) included. ``UseApp`` alone mints
    nothing: without ``module:OpenApp`` on the app, the request is a 403."""
    from naas_abi.apps.nexus.apps.api.app.services.iam import authz

    portal, _, _ = _sso_catalog(monkeypatch)
    member = SimpleNamespace(id="member", email="member@example.com")
    # The member holds ``UseApp`` (it is deprecated, asked by no route).
    assert (await authz.decide("UseApp", user=member, workspace="ws-1", id="-")).allowed
    for who in ("member", "owner", "stranger"):
        async with world.as_(who) as http:
            for body in ({"audience": "portal.example.com"}, {"audience": "x", "app_id": ""}):
                assert (await _sso(http, **body)).status_code == 422, (who, body)
    async with world.as_("member") as http:
        refused = await _sso(http, audience="portal.example.com", app_id=portal.app_id)
        assert refused.status_code == 403
        assert "token" not in refused.json()


@pytest.mark.asyncio
async def test_sso_names_an_app_of_the_catalog_the_caller_may_open(world, monkeypatch) -> None:
    """An id that is no app's is a 400 before IAM. IAM is asked before the
    catalog, so a missing app is told apart only for someone granted it. A
    remote app has no portal host (it opens at ``/app-html/remote/``): the web
    app never asks for it, and the route refuses it. A Deny wins over a grant."""
    portal, _, _ = _sso_catalog(monkeypatch)
    ghost = ModuleScope("app", "acme.portal", "ghost")
    remote = ModuleScope("app", "acme.research", "console")
    async with world.as_("member") as http:
        for bad in ("no-colon", ":site", "acme.portal:", "remote/:x"):
            answered = await _sso(http, audience="portal.example.com", app_id=bad)
            assert answered.status_code == 400, bad
        # Not granted: IAM refuses before the catalog is read.
        assert (
            await _sso(http, audience="portal.example.com", app_id="acme.portal:ghost")
        ).status_code == 403
    world.iam.allow_scope("member", ghost, world.scope)
    world.iam.allow_scope("member", remote, world.scope)
    world.iam.allow_scope("member", ModuleScope("app", "acme.portal", "site"), world.scope)
    async with world.as_("member") as http:
        missing = await _sso(http, audience="portal.example.com", app_id="acme.portal:ghost")
        assert missing.status_code == 400
        assert missing.json()["detail"] == "app_id names no app"
        answered = await _sso(
            http, audience="portal.example.com", app_id="remote/acme.research:console"
        )
        assert answered.status_code == 400
        assert (
            await _sso(http, audience="portal.example.com", app_id=portal.app_id)
        ).status_code == 200
    _deny(world, "member", "module:OpenApp", "${scope}/module:app/acme.portal/site")
    async with world.as_("member") as http:
        assert (
            await _sso(http, audience="portal.example.com", app_id=portal.app_id)
        ).status_code == 403


@pytest.mark.asyncio
async def test_a_pages_sso_token_is_for_a_portal_of_the_workspaces_organization(
    world, monkeypatch
) -> None:
    """#904 C13: a token went to anyone for any hostname, and every portal held the
    secret that signed it. Now the app's host must be registered to the
    workspace's organization, the token names that organization, and portals
    verify with the public key set, which holds no private part."""
    from naas_abi.apps.nexus.apps.api.app.services.apps.pages_sso import PagesSsoPortal

    portal, other, live = _sso_catalog(monkeypatch)
    foreign = adapter._build_app_info(
        "acme.portal", Path("/modules/foreign"), {"name": "B", "url": "https://portal.two.example"}
    )
    monkeypatch.setattr(adapter, "_scan_apps_catalog", lambda: (portal, other, foreign))
    for name in ("site", "other", "foreign"):
        world.iam.allow_scope("member", ModuleScope("app", "acme.portal", name), world.scope)
    async with world.as_("member") as http:
        own = await _sso(http, audience="Portal.Example.com", app_id=portal.app_id)
        other_orgs = await _sso(http, audience="portal.two.example", app_id=foreign.app_id)
        jwks = await http.get("/api/apps/pages-sso/jwks.json")
        live.pages_sso_portals = [PagesSsoPortal(organization="org-1", hostnames=[])]
        unregistered = await _sso(http, audience="other.example.com", app_id=other.app_id)

    assert own.status_code == 200, own.text
    assert own.json()["organization_id"] == "org-1"
    assert other_orgs.status_code == 403 and unregistered.status_code == 403
    assert all("d" not in key for key in jwks.json()["keys"])
    token = own.json()["token"]
    assert _verify(live, token, "portal.example.com") == "member@example.com"
    assert _verify(live, token, "portal.example.com", organization_id="org-2") is None


@pytest.mark.asyncio
async def test_pages_sso_is_off_without_a_signing_key(world, monkeypatch) -> None:
    """No key: 503 for someone who may open the app, 403 for someone who may not
    (the key is looked up after OpenApp), and no key set to publish."""
    portal, _, live = _sso_catalog(monkeypatch, pages_sso_signing_key="")
    world.iam.allow_scope("member", ModuleScope("app", "acme.portal", "site"), world.scope)
    async with world.as_("member") as http:
        minted = await _sso(http, audience="portal.example.com", app_id=portal.app_id)
        jwks = await http.get("/api/apps/pages-sso/jwks.json")
    async with world.as_("viewer") as http:
        refused = await _sso(http, audience="portal.example.com", app_id=portal.app_id)
    assert minted.status_code == 503
    assert jwks.status_code == 404
    assert refused.status_code == 403


@pytest.mark.asyncio
async def test_two_apps_on_one_host_do_not_accept_each_other_s_tokens(world, monkeypatch) -> None:
    """Both apps on ``localhost``, one through the dev map: a portal naming B
    refuses A's token, and the other way round."""
    site, _, live = _sso_catalog(
        monkeypatch, nexus_dev_app_urls="acme.portal:site=http://localhost:9"
    )
    local = adapter._build_app_info(
        "acme.portal", Path("/modules/local"), {"name": "Local", "url": "http://localhost:8080/"}
    )
    monkeypatch.setattr(adapter, "_scan_apps_catalog", lambda: (site, local))
    for name in ("site", "local"):
        world.iam.allow_scope("member", ModuleScope("app", "acme.portal", name), world.scope)
    async with world.as_("member") as http:
        a = await _sso(http, audience="localhost", app_id=site.app_id)
        b = await _sso(http, audience="localhost", app_id=local.app_id)
    assert a.status_code == 200 and b.status_code == 200, (a.text, b.text)
    token_a, token_b = a.json()["token"], b.json()["token"]
    assert _verify(live, token_a, "localhost", app_id=site.app_id) == "member@example.com"
    assert _verify(live, token_a, "localhost", app_id=local.app_id) is None
    assert _verify(live, token_b, "localhost", app_id=site.app_id) is None


@pytest.mark.asyncio
async def test_open_app_mints_sso_for_that_person_and_that_app_only(world, monkeypatch) -> None:
    """OpenApp on one catalog app mints a proof for the signed-in email and that host.

    The body cannot name another person. A grant on this app does not mint a
    proof for a different app. The audience is compared and minted as a
    hostname, whatever its case or spaces.
    """
    portal, other, live = _sso_catalog(monkeypatch)
    world.iam.allow_scope("member", ModuleScope("app", "acme.portal", "site"), world.scope)
    async with world.as_("viewer") as http:
        assert (
            await _sso(http, audience="portal.example.com", app_id=portal.app_id)
        ).status_code == 403
    async with world.as_("member") as http:
        assert (
            await _sso(http, audience="other.example.com", app_id=other.app_id)
        ).status_code == 403
        assert (
            await _sso(http, audience="other.example.com", app_id=portal.app_id)
        ).status_code == 400
        minted = await _sso(
            http,
            audience=" Portal.Example.com ",
            app_id=portal.app_id,
            email="someone-else@example.com",
        )
        assert minted.status_code == 200, minted.text
        assert minted.json()["audience"] == "portal.example.com"
        token = minted.json()["token"]
        # A portal that ignores the ``app`` claim still accepts it.
        assert _verify(live, token, "portal.example.com") == "member@example.com"
        assert _verify(live, token, "portal.example.com", app_id=portal.app_id) == (
            "member@example.com"
        )
        assert _verify(live, token, "portal.example.com", app_id=other.app_id) is None
        assert "someone-else@" not in token


@pytest.mark.asyncio
async def test_a_dev_origin_is_an_audience_only_on_a_local_nexus_on_loopback(
    world, monkeypatch
) -> None:
    """``NEXUS_DEV_APP_URLS`` is a setting (``nexus_dev_app_urls``), never read
    from the process environment by the route. Its host is an audience only while
    ``nexus_env`` is ``local`` (every install's default) and the Nexus web app is
    on a loopback host, which no deployed Nexus is."""
    portal, _, live = _sso_catalog(
        monkeypatch, nexus_dev_app_urls="acme.portal:site=http://localhost:9"
    )
    world.iam.allow_scope("member", ModuleScope("app", "acme.portal", "site"), world.scope)

    async def dev_host(http):
        return (await _sso(http, audience="localhost", app_id=portal.app_id)).status_code

    async with world.as_("member") as http:
        assert await dev_host(http) == 200
        live.frontend_url = "https://nexus.localhost"
        assert await dev_host(http) == 200
        live.frontend_url = "https://nexus.example.com"  # deployed, nexus_env left at its default
        assert await dev_host(http) == 400
        live.frontend_url = "http://localhost:3042"
        live.nexus_env = "staging"
        assert await dev_host(http) == 400
        live.nexus_env = "local"
        # The process environment alone adds nothing: the map is a setting.
        live.nexus_dev_app_urls = ""
        monkeypatch.setenv("NEXUS_DEV_APP_URLS", "acme.portal:site=http://localhost:9")
        assert await dev_host(http) == 400
        # The manifest's host stays an audience everywhere.
        live.frontend_url = "https://nexus.example.com"
        assert (
            await _sso(http, audience="portal.example.com", app_id=portal.app_id)
        ).status_code == 200


def test_the_dev_app_map_is_read_from_nexus_dev_app_urls(monkeypatch) -> None:
    from naas_abi.apps.nexus.apps.api.app.core.config import Settings

    monkeypatch.delenv("NEXUS_DEV_APP_URLS", raising=False)
    assert Settings(_env_file=None).nexus_dev_app_urls == ""
    monkeypatch.setenv("NEXUS_DEV_APP_URLS", "acme.portal:site=http://localhost:9")
    assert Settings(_env_file=None).nexus_dev_app_urls == "acme.portal:site=http://localhost:9"


@pytest.mark.asyncio
async def test_a_key_with_a_limit_mints_no_portal_sign_in(world, monkeypatch) -> None:
    """A portal sign-in is a credential of its own (the portal's session), so a
    request made with a narrowed key (``abi_scope``) may not mint one, even with a
    limit that allows everything (``oidc/AGENTS.md``,
    ``refuse_a_limited_credential``). The same person in a session mints it."""
    from dataclasses import replace

    from naas_abi_core.engine.call_context import use_call_context

    portal, _, _ = _sso_catalog(monkeypatch)
    site = ModuleScope("app", "acme.portal", "site")
    world.iam.allow_scope("member", site, world.scope)
    # Even a limit that leaves everything allowed is a limit.
    everything = ({"effect": "Allow", "actions": ["*"], "resources": ["*"]},)
    narrowed = replace(world.iam.context("member"), scope=everything)
    async with world.as_("member") as http:
        with use_call_context(narrowed):
            refused = await _sso(http, audience="portal.example.com", app_id=portal.app_id)
            assert refused.status_code == 403
            assert "limit" in refused.json()["detail"]
        assert (
            await _sso(http, audience="portal.example.com", app_id=portal.app_id)
        ).status_code == 200
