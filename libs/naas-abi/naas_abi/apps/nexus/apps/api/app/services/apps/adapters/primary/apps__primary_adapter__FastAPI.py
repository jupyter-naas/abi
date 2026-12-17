"""Apps FastAPI primary adapter.

Discovers apps shipped by every module the engine has loaded (and by READY
remote modules) and lists, in a workspace, those the caller may open there:
IAM's ``module:OpenApp`` alone decides, there is no per-workspace switch.

Routes
------
* ``GET    /api/apps/?workspace_id=…``         — the apps the caller may open in the workspace
* ``POST   /api/apps/access-token``            — scoped link for ``/app-html/``
* ``POST   /api/apps/remote-grant``            — open a remote module's app
* ``POST   /api/apps/remote-grant/revoke``     — end the caller's remote app grants
* ``POST   /api/apps/sso-token``               — ES256 token for one app's portal (OpenApp on ``app_id``), of the workspace's organization
* ``GET    /api/apps/pages-sso/jwks.json``     — the public keys portals verify it with (public)

Discovery mirrors the pattern used by the agents adapter
(``agents__primary_adapter__FastAPI._get_agent_class_registry``): we walk
every module loaded by ``ABIModule.get_instance().engine`` (plus the root
``ABIModule`` itself) and read each module's ``apps/<app_name>/manifest.json``
files. The ``category`` field is sourced from the manifest — there is no
hard-coded category map.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Iterator
from functools import lru_cache
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response
from naas_abi.apps.nexus.apps.api.app.api.endpoints.auth import (
    User,
    get_current_user_required,
)
from naas_abi.apps.nexus.apps.api.app.core import config as nexus_config
from naas_abi.apps.nexus.apps.api.app.services.apps import links
from naas_abi.apps.nexus.apps.api.app.services.apps.adapters.secondary.workspace_organization import (  # noqa: E501
    workspace_organization,
)
from naas_abi.apps.nexus.apps.api.app.services.apps.app_html_access import (
    mint_app_html_access_token,
)
from naas_abi.apps.nexus.apps.api.app.services.apps.assets import BROWSER_ASSET_SUFFIXES
from naas_abi.apps.nexus.apps.api.app.services.apps.links import LinkLimitReached
from naas_abi.apps.nexus.apps.api.app.services.apps.pages_sso import (
    dev_app_url,
    mint_pages_sso_token,
    normalize_hostname,
    pages_sso_audiences,
    portal_hostnames,
    public_jwks,
)
from naas_abi.apps.nexus.apps.api.app.services.apps.port import (
    AppInfo,
    AppPricing,
    AppsResponse,
)
from naas_abi.apps.nexus.apps.api.app.services.apps.remote.grant import (
    APP_NAME_PATTERN,
    MODULE_ID_PATTERN,
)
from naas_abi.apps.nexus.apps.api.app.services.apps.scopes import app_scope
from naas_abi.apps.nexus.apps.api.app.services.auth import credentials
from naas_abi.apps.nexus.apps.api.app.services.iam import authz
from naas_abi.apps.nexus.apps.api.app.services.iam.authz import ModuleScope
from naas_abi.apps.nexus.apps.api.app.services.iam.guards import declares, guard
from naas_abi.apps.nexus.apps.api.app.services.view_as.runtime import audited_open
from naas_abi.apps.nexus.apps.api.app.utils.public_urls import (
    resolve_public_module_asset_url,
)
from naas_abi_core.services.iam.IAMPorts import PermissionDeniedError
from naas_abi_core.services.iam.module_scopes import APP
from pydantic import BaseModel, Field

_log = logging.getLogger(__name__)

router = APIRouter(dependencies=[Depends(get_current_user_required)])
# What anyone may read: the public keys Pages portals verify their tokens with.
public_router = APIRouter()


# ---------------------------------------------------------------------------
# Catalog discovery (driven by loaded engine modules)
# ---------------------------------------------------------------------------


def _live_settings():
    # ``on_initialized`` replaces ``nexus_config.settings``. Do not bind the
    # module-level ``settings = get_settings()`` snapshot from import time.
    return nexus_config.settings


def _fallback_name(dir_name: str) -> str:
    return dir_name.replace("-", " ").replace("_", " ").title()


def _read_manifest(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        _log.warning("Failed to read manifest %s: %s", path, exc)
        return None


def _module_name_from_path(module_path: str) -> str:
    """Human-readable parent module name (last segment, underscores → spaces)."""
    last = module_path.rsplit(".", 1)[-1] if "." in module_path else module_path
    return last.replace("_", " ")


def _resolve_manifest_url(raw_url: str | None, module_path: str, app_name: str) -> str | None:
    """Resolve ``html:<filename>`` shorthand to the canonical /app-html/ path.

    The module dotted path is converted to slash-separated URL segments so
    ``naas_abi_marketplace.ai.chatgpt`` becomes
    ``naas_abi_marketplace/ai/chatgpt`` in the URL.
    """
    if raw_url and raw_url.startswith("html:"):
        filename = raw_url[len("html:") :]
        module_path_url = module_path.replace(".", "/")
        return f"/app-html/{module_path_url}/{app_name}/{filename}"
    return raw_url


def _resolve_avatar_url(
    avatar_url: str | None,
    module_path: str,
) -> str | None:
    """Rewrite module-served avatar paths to absolute public API URLs.

    Manifests may declare either:
    * ``/modules/<mod>/assets/public/...`` — already under the ``/modules`` mount
    * ``<mod>/assets/public/...`` — agent-style module-relative path

    Both are only reachable on ``public_api_host`` (e.g.
    ``https://api.localhost/modules/operations/report/assets/public/avatar.png``).
    Absolute ``http(s)`` URLs are left untouched. Falls back to the raw value when
    the ABIModule instance is not initialized (unit tests).
    """
    if not avatar_url:
        return None
    try:
        return resolve_public_module_asset_url(
            avatar_url,
            abi_module_path=module_path,
        )
    except Exception:
        _log.debug(
            "Could not resolve avatar_url against public_api_host; leaving relative",
            exc_info=True,
        )
    return avatar_url


def _build_app_info(
    module_path: str,
    app_dir: Path,
    manifest: dict,
) -> AppInfo:
    pricing_raw = manifest.get("pricing")
    pricing = AppPricing(**pricing_raw) if isinstance(pricing_raw, dict) else None

    url = _resolve_manifest_url(manifest.get("url"), module_path, app_dir.name)

    return AppInfo(
        module_path=module_path,
        module_name=_module_name_from_path(module_path),
        app_name=app_dir.name,
        app_id=f"{module_path}:{app_dir.name}",
        category=manifest.get("category", "unknown"),
        name=manifest.get("name") or _fallback_name(app_dir.name),
        description=manifest.get("description") or "",
        url=url,
        avatar_url=_resolve_avatar_url(manifest.get("avatar_url"), module_path),
        icon_emoji=manifest.get("icon_emoji"),
        version=manifest.get("version"),
        author=manifest.get("author"),
        license=manifest.get("license"),
        keywords=list(manifest.get("keywords") or []),
        tier=manifest.get("tier"),
        maintainer=manifest.get("maintainer"),
        pricing=pricing,
        dependencies=dict(manifest.get("dependencies") or {}),
        agent=_normalize_manifest_agent(manifest.get("agent")),
    )


def _normalize_manifest_agent(raw: Any) -> str | None:
    text = str(raw or "").strip()
    return text if text and " " in text else None


def _iter_loaded_modules() -> Iterator[Any]:
    """Yield every module the engine has loaded, starting with the root ABIModule.

    Same discovery shape as ``agents__primary_adapter__FastAPI``: the root
    ``ABIModule`` first, then each engine-loaded module (deduped against
    the root in case it also appears in the engine's module map).
    """
    from naas_abi import ABIModule

    abi_module = ABIModule.get_instance()
    yield abi_module
    for module in abi_module.engine.modules.values():
        if module is abi_module:
            continue
        yield module


def _shadowed_by_remote_apps(module_path: str) -> bool:
    """A loaded module whose apps would be served under ``/app-html/remote/``,
    where the apps of remote modules are: its apps are left out, with a warning."""
    if module_path != "remote" and not module_path.startswith("remote."):
        return False
    _log.warning(
        "Module %s: its apps are not served. /app-html/remote/ is where remote "
        "modules' apps are; rename the package.",
        module_path,
    )
    return True


def _scan_module_apps(module: Any) -> list[AppInfo]:
    """Discover apps under ``<module_root_path>/apps/<app_name>/manifest.json``."""
    module_root = getattr(module, "module_root_path", None)
    if not module_root:
        return []
    apps_dir = Path(module_root) / "apps"
    if not apps_dir.is_dir():
        return []

    module_path = module.__class__.__module__
    if _shadowed_by_remote_apps(module_path):
        return []

    catalog: list[AppInfo] = []
    for app_dir in sorted(apps_dir.iterdir()):
        if not app_dir.is_dir() or app_dir.name.startswith("_"):
            continue
        manifest_path = app_dir / "manifest.json"
        if not manifest_path.is_file():
            continue
        manifest = _read_manifest(manifest_path)
        if manifest is None:
            continue
        catalog.append(_build_app_info(module_path, app_dir, manifest))
    return catalog


@lru_cache(maxsize=1)
def _scan_apps_catalog() -> tuple[AppInfo, ...]:
    """Discover apps from every loaded module's ``apps/`` directory.

    Everything we discover lives inside an already-loaded module, so all
    results are flagged ``installed=True``. Results are process-cached;
    restart the API to pick up new manifests.
    """
    catalog: list[AppInfo] = []
    for module in _iter_loaded_modules():
        for info in _scan_module_apps(module):
            catalog.append(info.model_copy(update={"installed": True}))
    _log.info("Apps catalog built: %d apps", len(catalog))
    return tuple(catalog)


@lru_cache(maxsize=1)
def _scan_apps_html_paths() -> dict[str, str]:
    """``_scan_apps_html_assets``: each asset's file."""
    return {key: file for key, (file, _root) in _scan_apps_html_assets().items()}


def app_html_root_of(path: str) -> str | None:
    """The folder, ``/app-html/<module/path>/<app>/``, of the app whose file
    ``/app-html/`` serves at ``path``; None for a path no engine app serves.

    Module paths nest (``a.b`` app ``c`` and module ``a.b.c`` share the prefix
    ``/app-html/a/b/c/``): a link locked to one app's folder opens that app's
    files, never another app's below it."""
    key = path.removeprefix(links.APP_HTML_ROOT)
    try:
        found = _scan_apps_html_assets().get(key)
    except Exception:  # noqa: BLE001 - no engine loaded: /app-html/ serves nothing
        _log.debug("No app assets to resolve %s", path, exc_info=True)
        return None
    return found[1] if found is not None else None


@lru_cache(maxsize=1)
def _scan_apps_html_assets() -> dict[str, tuple[str, str]]:
    """Build a URL map for safe browser assets under app directories.

    HTML entry points commonly import colocated scripts, styles, fonts,
    images, and JSON (for example ``graph.json``). Serve those assets from
    the same authenticated ``/app-html/`` namespace while excluding source
    and other non-browser files.
    """
    html_map: dict[str, tuple[str, str]] = {}
    for module in _iter_loaded_modules():
        module_root = getattr(module, "module_root_path", None)
        if not module_root:
            continue
        module_path = module.__class__.__module__
        module_path_url = module_path.replace(".", "/")
        apps_dir = Path(module_root) / "apps"
        if not apps_dir.is_dir() or _shadowed_by_remote_apps(module_path):
            continue
        for app_dir in apps_dir.iterdir():
            if not app_dir.is_dir() or app_dir.name.startswith("_"):
                continue
            manifest_path = app_dir / "manifest.json"
            if not manifest_path.is_file():
                continue
            for asset_file in app_dir.rglob("*"):
                if (
                    not asset_file.is_file()
                    or asset_file.suffix.lower() not in BROWSER_ASSET_SUFFIXES
                ):
                    continue
                rel = asset_file.relative_to(app_dir).as_posix()
                url_key = f"{module_path_url}/{app_dir.name}/{rel}"
                html_map[url_key] = (
                    str(asset_file.resolve()),
                    f"{links.APP_HTML_ROOT}{module_path_url}/{app_dir.name}/",
                )
    _log.info("Apps browser asset map built: %d entries", len(html_map))
    return html_map


# A path an app declares: ``/api/`` and segments of URL-safe characters.
_APP_API_PATH = re.compile(r"^/api(/[A-Za-z0-9_-][A-Za-z0-9._-]{0,63}){1,8}/?$")


@lru_cache(maxsize=1)
def _nexus_api_segments() -> frozenset[str]:
    """The first segment of every Nexus route under ``/api/``: no app may
    declare a path there."""
    from naas_abi.apps.nexus.apps.api.app.api.router import api_router

    found = {"ollama"}  # added by main.py, beside the router
    for route in api_router.routes:
        segment = str(getattr(route, "path", "")).lstrip("/").split("/", 1)[0]
        if segment and not segment.startswith("{"):
            found.add(segment)
    return frozenset(found)


def valid_app_api_path(path: object, *, nexus_segments: frozenset[str] | None = None) -> bool:
    """Whether an app may declare ``path`` (its manifest's ``api_paths``): an
    ``/api/`` path that is none of Nexus's own routes (the account, IAM, the
    gateway, any route of the Nexus API). Which module mounts the path is not
    checked: a manifest is the code of a module the engine loaded, trusted as
    that code is, and an app may call another module's API as its user (that
    module's routes still check the user, or the engine guard does)."""
    if not isinstance(path, str) or not _APP_API_PATH.fullmatch(path):
        return False
    segments = path.strip("/").split("/")
    if any(segment in {".", ".."} for segment in segments):
        return False
    if nexus_segments is None:
        nexus_segments = _nexus_api_segments()
    return segments[1] not in nexus_segments and segments[1] not in {"auth", "iam", "v1"}


@lru_cache(maxsize=1)
def _scan_app_api_paths() -> dict[str, tuple[str, ...]]:
    """Each engine app's folder (``/app-html/<module/path>/<app>/``) and the
    API paths its manifest declares (``api_paths``): where its grant acts for
    its user (``services/auth/credentials.py``)."""
    found: dict[str, tuple[str, ...]] = {}
    for module in _iter_loaded_modules():
        module_root = getattr(module, "module_root_path", None)
        if not module_root:
            continue
        module_path = module.__class__.__module__
        apps_dir = Path(module_root) / "apps"
        if not apps_dir.is_dir() or _shadowed_by_remote_apps(module_path):
            continue
        for app_dir in apps_dir.iterdir():
            manifest_path = app_dir / "manifest.json"
            if not app_dir.is_dir() or app_dir.name.startswith("_") or not manifest_path.is_file():
                continue
            manifest = _read_manifest(manifest_path) or {}
            declared = manifest.get("api_paths") or []
            if not isinstance(declared, list):
                declared = []
            kept = tuple(path for path in declared if valid_app_api_path(path))
            if len(kept) != len(declared):
                _log.warning(
                    "App %s:%s: api_paths %s refused (an /api/ path of its module's, "
                    "never a Nexus route)",
                    module_path,
                    app_dir.name,
                    [path for path in declared if path not in kept],
                )
            if kept:
                root = f"{links.APP_HTML_ROOT}{module_path.replace('.', '/')}/{app_dir.name}/"
                found[root] = tuple(path.rstrip("/") for path in kept)
    return found


def app_api_paths(app_root: str) -> tuple[str, ...]:
    """The API paths the app whose folder is ``app_root`` declares; none for
    any other folder."""
    try:
        return _scan_app_api_paths().get(app_root, ())
    except Exception:  # noqa: BLE001 - no engine loaded: no app declares any
        _log.debug("No app API paths to read for %s", app_root, exc_info=True)
        return ()


def all_app_api_paths() -> tuple[str, ...]:
    """Every API path an app declares (their pages call them from an opaque origin)."""
    try:
        return tuple(sorted({p for paths in _scan_app_api_paths().values() for p in paths}))
    except Exception:  # noqa: BLE001 - no engine loaded
        return ()


def _remote_avatar_url(avatar_url: str) -> str | None:
    """A remote app's tile image: an https URL as is, a ``/modules/<mod>/...``
    asset on the public API host, as an in-engine manifest's avatar is."""
    if avatar_url.startswith("https://"):
        return avatar_url
    if avatar_url.startswith("/modules/"):
        owner = avatar_url.split("/")[2]
        return _resolve_avatar_url(avatar_url, owner)
    return None


def _remote_app_info(app: Any) -> AppInfo:
    """An app of a READY remote module: served, so installed."""
    return AppInfo(
        module_path=app.module_path,
        module_name=app.module_id,
        app_name=app.name,
        app_id=app.app_id,
        category=app.category or "module",
        name=app.title or _fallback_name(app.name),
        description=app.description,
        url=app.url,
        avatar_url=_remote_avatar_url(getattr(app, "avatar_url", "")),
        icon_emoji=app.icon_emoji or None,
        # Listed only while its module is READY in discovery: installed, like a
        # loaded module's app. The app pages show installed apps only.
        installed=True,
    )


async def _remote_apps_catalog(*, strict: bool = False) -> tuple[AppInfo, ...]:
    """Apps of READY remote modules (NATS discovery); none when it is off or
    unreachable, so the loaded modules' apps are always listed. ``strict``
    raises instead, for a caller that says what it could not read."""
    from naas_abi.apps.nexus.apps.api.app.services.apps.remote.factory import (
        get_remote_app_directory,
    )

    try:
        apps = await get_remote_app_directory().list_apps()
    except Exception:  # noqa: BLE001 - discovery down: list the local apps
        if strict:
            raise
        _log.warning("Could not list remote module apps", exc_info=True)
        return ()
    return tuple(_remote_app_info(app) for app in apps)


def apps_catalog() -> tuple[AppInfo, ...]:
    """The process-cached module catalog. The Apps agent tools read it too."""
    return _scan_apps_catalog()


def catalog_app(app_id: str) -> AppInfo | None:
    """The engine app whose catalog id is exactly ``app_id``; None for any
    other id, one that names the same folder split another way included
    (``a:b/c`` for module ``a.b``'s app ``c``)."""
    try:
        catalog = _scan_apps_catalog()
    except Exception:  # noqa: BLE001 - no engine loaded: no app
        _log.debug("No catalog to find %s in", app_id, exc_info=True)
        return None
    return next((app for app in catalog if app.app_id == app_id), None)


def module_app_dir(app_id: str) -> Path | None:
    """Folder on disk of a catalog app, named by its exact catalog id
    (``<module_path>:<app_name>``): an id split another way finds nothing.

    Read from the browser asset map, so a module that reshapes discovery
    (Bob's nested ``apps/<library>/<name>``) resolves like the Apps page.
    App projects use it to copy a module app ("Edit").
    """
    if catalog_app(app_id) is None:
        return None
    module_path, sep, app_name = app_id.partition(":")
    if not sep or not module_path or not app_name:
        return None
    key = f"{module_path.replace('.', '/')}/{app_name}/manifest.json"
    found = _scan_apps_html_paths().get(key)
    return Path(found).parent if found else None


def loaded_modules() -> list[Any]:
    """Every loaded module, root ABIModule first (the catalog's discovery order)."""
    return list(_iter_loaded_modules())


class AppsFastAPIPrimaryAdapter:
    def __init__(self) -> None:
        self.router = router


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


class AppHtmlAccessTokenRequest(BaseModel):
    """Mint a link for ``/app-html/`` (Bearer or ``?token=``): an IAM grant, not a JWT."""

    workspace_id: str = Field(..., min_length=1, max_length=100)
    expires_minutes: int | None = Field(
        default=None,
        ge=1,
        le=8 * 60,
        description="Lifetime, eight hours at most; defaults to "
        "app_html_access_token_expire_minutes",
    )
    app_id: str | None = Field(
        default=None,
        max_length=512,
        description="The catalog app the link opens (<module_path>:<app>): its path lock "
        "is the app's own folder",
    )
    path_prefix: str | None = Field(
        default=None,
        description="The app's path lock, /app-html/<module/path>/<app>/, when no app_id is given",
    )


class AppHtmlAccessTokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    path_prefix: str | None = None
    # Where the app opens: ``/app-module/<grant>/<module/path>/<app>/`` on the API
    # origin, sandboxed (``module_app_routes.py``). Its files are below it.
    path: str | None = None


def _app_html_root(app: AppInfo) -> str:
    """An engine app's folder under ``/app-html/``: its link's path lock."""
    return f"/app-html/{app.module_path.replace('.', '/')}/{app.app_name}/"


def _app_id_of_prefix(path_prefix: str | None) -> str:
    """The catalog app an ``/app-html/<module/path>/<app>/`` path lock names;
    ``-`` when there is no lock or it names none (a link to no app is refused)."""
    if path_prefix:
        locked = path_prefix.strip().rstrip("/") + "/"
        for app in _scan_apps_catalog():
            if locked == _app_html_root(app):
                return app.app_id
    return "-"


def _link_target(body: AppHtmlAccessTokenRequest) -> tuple[str, str]:
    """The app a link opens and its path lock: the app ``app_id`` names (the
    lock, if given too, must be its folder), else the one ``path_prefix`` names.
    400 for a link that opens no catalog app."""
    if body.app_id:
        app = next((a for a in _scan_apps_catalog() if a.app_id == body.app_id), None)
        if app is None:
            raise HTTPException(status_code=400, detail="app_id names no app")
        root = _app_html_root(app)
        if body.path_prefix and body.path_prefix.strip().rstrip("/") + "/" != root:
            raise HTTPException(status_code=400, detail="path_prefix is not the app's folder")
        return app.app_id, root
    app_id = _app_id_of_prefix(body.path_prefix)
    if app_id == "-":
        raise HTTPException(status_code=400, detail="Name the app: app_id or its path_prefix")
    return app_id, str(body.path_prefix).strip().rstrip("/") + "/"


@router.post(
    "/access-token",
    response_model=AppHtmlAccessTokenResponse,
    dependencies=[declares("module:OpenApp")],
)
async def create_app_html_access_token(
    body: AppHtmlAccessTokenRequest,
    current_user: User = Depends(get_current_user_required),
) -> AppHtmlAccessTokenResponse:
    """Issue a time-limited link to one app, which the user may open in the
    workspace: a revocable IAM grant for this user, never a session, locked to
    the app's folder (``path_prefix``). ``path`` is where the app opens with it,
    sandboxed on the API origin. A script gets its link here with a personal key
    (``abi_pk_``) that has full access: there is no shared deployment key."""
    app_id, path_prefix = _link_target(body)
    scope = app_scope(app_id)
    if scope is None:
        raise HTTPException(status_code=400, detail="Name the app: app_id or its path_prefix")
    await authz.require_scope(scope, user=current_user, workspace=body.workspace_id)
    try:
        token, expires_in = await audited_open(
            app_id,
            lambda: asyncio.to_thread(
                mint_app_html_access_token,
                user_id=current_user.id,
                expires_minutes=body.expires_minutes,
                path_prefix=path_prefix,
            ),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LinkLimitReached as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    from naas_abi.apps.nexus.apps.api.app.services.apps.module_app_routes import grant_root

    return AppHtmlAccessTokenResponse(
        access_token=token,
        expires_in=expires_in,
        path_prefix=path_prefix,
        path=grant_root(token, path_prefix),
    )


class RemoteAppGrantRequest(BaseModel):
    """Open one app of a remote module (``/app-remote/``) in a workspace."""

    workspace_id: str = Field(..., min_length=1, max_length=100)
    module_id: str = Field(..., pattern=MODULE_ID_PATTERN)
    app: str = Field(..., pattern=APP_NAME_PATTERN)


class RemoteAppGrantResponse(BaseModel):
    path: str
    expires_in: int


@router.post(
    "/remote-grant",
    response_model=RemoteAppGrantResponse,
    dependencies=[declares("module:OpenApp")],
)
async def create_remote_app_grant(
    body: RemoteAppGrantRequest,
    current_user: User = Depends(get_current_user_required),
) -> RemoteAppGrantResponse:
    """The app's root under a grant: the page runs sandboxed, from the API
    origin, and the grant in its path is its only credential. IAM must let the
    user use the app in the workspace.

    The grant lasts ``remote_app_grant_expire_minutes`` (eight hours at most),
    not as long as the access token it was asked with (minutes, refreshed in the
    background): it is an IAM grant, bound to its user. A logout or
    ``/remote-grant/revoke`` ends it."""
    await authz.require_scope(
        ModuleScope(APP, body.module_id, body.app),
        user=current_user,
        workspace=body.workspace_id,
    )
    from naas_abi.apps.nexus.apps.api.app.services.apps.remote import access
    from naas_abi.apps.nexus.apps.api.app.services.apps.remote.http_routes import (
        remote_app_grant_url,
    )
    from naas_abi.apps.nexus.apps.api.app.services.apps.remote.port import RemoteApp

    workspace_id = await access.remote_app_workspace(
        current_user.id, RemoteApp(body.module_id, body.app).app_id, body.workspace_id
    )
    try:
        path = await audited_open(
            RemoteApp(body.module_id, body.app).app_id,
            lambda: asyncio.to_thread(
                remote_app_grant_url,
                current_user.id,
                body.module_id,
                body.app,
                None,
                workspace_id,
            ),
        )
    except LinkLimitReached as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    return RemoteAppGrantResponse(
        path=path,
        expires_in=min(nexus_config.settings.remote_app_grant_expire_minutes, 8 * 60) * 60,
    )


@router.post(
    "/remote-grant/revoke",
    status_code=204,
    response_class=Response,
    dependencies=[declares("iam:RevokeKey")],
)
async def revoke_remote_app_grants(
    current_user: User = Depends(get_current_user_required),
) -> Response:
    """End every app grant of the current user (remote and bundled apps), on every device (a logout
    does too). IAM checks ``iam:RevokeKey`` on each: every user holds it on their
    own keys."""
    await links.arevoke_app_links(current_user.id)
    return Response(status_code=204)


class PagesSsoTokenRequest(BaseModel):
    """Mint a short-lived ES256 token for the portal of one app the caller may open.

    ``app_id`` (required) is the app (``module:OpenApp``), ``audience`` its portal
    hostname, registered to the workspace's organization. The email is the
    signed-in user; the body cannot name another.
    """

    workspace_id: str = Field(..., min_length=1, max_length=100)
    audience: str = Field(
        ...,
        min_length=1,
        max_length=255,
        description="Portal hostname, e.g. portal.example.com: the app's host, which the "
        "configuration registers to the workspace's organization (pages_sso_portals)",
    )
    app_id: str = Field(..., min_length=1, max_length=200)


class PagesSsoTokenResponse(BaseModel):
    token: str
    token_type: str = "bearer"
    expires_in: int
    audience: str
    organization_id: str


@router.post(
    "/sso-token",
    response_model=PagesSsoTokenResponse,
    dependencies=[declares("module:OpenApp")],
)
async def create_pages_sso_token(
    body: PagesSsoTokenRequest,
    current_user: User = Depends(get_current_user_required),
) -> PagesSsoTokenResponse:
    """Issue a token so the portal of one app can skip a second login.

    The email is always the signed-in user. The caller must be allowed to open
    the app (``module:OpenApp``), and the audience must be that app's host. On a
    local Nexus on loopback, ``nexus_dev_app_urls`` may add the host of that
    app's dev origin (``dev_app_url``). The audience must also be a hostname the
    configuration registers to the workspace's organization (``pages_sso_portals``).
    The token names the app and the organization, and is signed with ES256
    (``pages_sso.py``): portals verify it with the public key set.
    """
    try:
        # The portal's session would be a credential of its own (oidc/AGENTS.md).
        credentials.refuse_a_limited_credential("sign in to a portal")
    except PermissionDeniedError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    live = _live_settings()
    host = normalize_hostname(body.audience)
    if host is None:
        raise HTTPException(status_code=400, detail="audience must be a hostname")
    app_id = body.app_id.strip()
    scope = app_scope(app_id)
    if scope is None:
        raise HTTPException(status_code=400, detail="app_id names no app")
    await authz.require_scope(scope, user=current_user, workspace=body.workspace_id)
    app = next((item for item in _scan_apps_catalog() if item.app_id == app_id), None)
    if app is None:
        raise HTTPException(status_code=400, detail="app_id names no app")
    dev_url = dev_app_url(
        app_id,
        dev_app_urls=getattr(live, "nexus_dev_app_urls", ""),
        nexus_env=getattr(live, "nexus_env", ""),
        frontend_url=getattr(live, "frontend_url", ""),
    )
    if host not in pages_sso_audiences(app.url, dev_url):
        raise HTTPException(status_code=400, detail="audience is not this app")
    # Looked up after OpenApp: the answers below tell nothing to someone who may
    # not open the app.
    if not live.pages_sso_signing_key:
        raise HTTPException(status_code=503, detail="Pages SSO is not configured")
    organization = await workspace_organization(body.workspace_id)
    if organization is None or host not in portal_hostnames(
        live.pages_sso_portals, organization[0], organization[1]
    ):
        raise HTTPException(status_code=403, detail="Not a portal of this workspace's organization")
    try:
        token, expires_in = mint_pages_sso_token(
            email=str(current_user.email),
            user_id=str(current_user.id),
            organization_id=organization[0],
            app_id=app_id,
            audience=host,
            signing_key=live.pages_sso_signing_key,
            expires_seconds=live.pages_sso_expire_seconds,
        )
    except ValueError as exc:
        _log.warning("Pages SSO: %s", exc)
        raise HTTPException(status_code=503, detail="Pages SSO is not configured") from exc
    return PagesSsoTokenResponse(
        token=token, expires_in=expires_in, audience=host, organization_id=organization[0]
    )


@public_router.get("/pages-sso/jwks.json")
async def pages_sso_jwks() -> dict:
    """The public keys Pages portals verify tokens with: public, as a JWKS is."""
    key = _live_settings().pages_sso_signing_key
    if not key:
        raise HTTPException(status_code=404, detail="Pages SSO is not configured")
    try:
        return public_jwks(key)
    except ValueError as exc:
        _log.warning("Pages SSO: %s", exc)
        raise HTTPException(status_code=404, detail="Pages SSO is not configured") from exc


@router.get(
    "/",
    response_model=AppsResponse,
    dependencies=[guard("ListApps", literal="-")],
)
async def list_apps(
    workspace_id: str,
    current_user: User = Depends(get_current_user_required),
) -> AppsResponse:
    """The apps of the loaded modules and of READY remote modules that the caller
    may open in the workspace (``module:OpenApp``): IAM's decision alone, no
    per-workspace switch."""
    found = (*_scan_apps_catalog(), *await _remote_apps_catalog())
    catalog = await authz.filter_scopes(
        found,
        user=current_user,
        workspace=workspace_id,
        scope_of=lambda app: app_scope(app.app_id),
    )

    results: list[AppInfo] = list(catalog)
    results.sort(key=lambda a: (a.category, a.name.lower()))
    return AppsResponse(apps=results)
