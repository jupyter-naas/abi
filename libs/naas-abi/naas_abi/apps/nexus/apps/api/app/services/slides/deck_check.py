"""The deck contract on a save (#2205): schema, structure and render, on the deck's
theme, before ``deck.json`` is committed.

    await require_valid_deck(request, document, template)            # 422 with the report
    await require_valid_deck(request, document, template, base=saved)  # changed slides only

- **Capacities** (levels 1 and 2) are the theme's: committed for a built-in theme or one
  with the same fonts and sizes, else measured once and kept in the platform's object
  storage (``naas_abi/nexus/slides/capacities/``, ``slides.theme_capacities``), keyed
  by what they depend on, so a branding change of fonts or sizes measures again by
  itself and every replica reads what one measured. Without an engine (tests,
  scripts), ``storage/slides/capacities/`` on disk.
- **The render** (level 3) is measured in the process's warm Chromium pool
  (``default_pool``), started with the API and closed at shutdown.
- **Without Chromium** the save is refused with a 503 that says so: a deck is never
  saved unchecked. ``slides_render_check: optional`` (``SLIDES_RENDER_CHECK``), for
  development only, checks levels 1 and 2 and logs the skip.

The pictures are rendered as the caller resolves them (``assets``: a drive path to a
``data:`` URI, ``drive_assets.deck_assets``), so a picture too small for its box is
refused (``image-resolution``); without a resolver they are empty tiles.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from naas_abi.apps.nexus.apps.api.app.core.config import settings
from naas_abi.apps.nexus.apps.api.app.services.slides.templates import SlidesTemplate
from naas_abi.apps.nexus.slides.browser import BrowserUnavailable
from naas_abi.apps.nexus.slides.contract import DeckContract
from naas_abi.apps.nexus.slides.port import CapacityStorePort, SealedBrowserPort
from naas_abi.apps.nexus.slides.render import AssetResolver, layout_catalog, sealed_assets
from naas_abi.apps.nexus.slides.render_check import RenderCheck, measurement_stamp
from naas_abi.apps.nexus.slides.report import Report
from naas_abi.apps.nexus.slides.spec import LAYOUTS_DIR
from naas_abi.apps.nexus.slides.theme import Theme, theme_fingerprint
from naas_abi.apps.nexus.slides.theme_capacities import (
    DirectoryCapacityStore,
    capacities_for_theme,
)

logger = logging.getLogger(__name__)

RENDER_UNAVAILABLE = (
    "Slides checks the render of every save in headless Chromium, which this server "
    "cannot run ({reason}). Install it (playwright install --with-deps chromium, or "
    "set SLIDES_CHROMIUM to a Chrome or Chromium); for development only, "
    "SLIDES_RENDER_CHECK=optional saves after the schema and structure checks."
)
REFUSED = "The deck was not saved: {count} problem(s) to fix."

_STORE: CapacityStorePort | None = None
_CONTRACTS: dict[tuple[str, tuple[str, ...]], DeckContract] = {}
_LOCK = threading.Lock()


def _engine_object_storage() -> Any:
    """The engine's object storage, or None when no engine is loaded."""
    try:
        from naas_abi import ABIModule

        return ABIModule.get_instance().engine.services.object_storage
    except Exception:  # noqa: BLE001 - no engine: a test or a script
        return None


def capacity_store() -> CapacityStorePort:
    """Where measured capacities are kept: the platform's object storage, shared by
    every replica; a folder on disk when no engine is loaded."""
    global _STORE
    with _LOCK:
        if _STORE is None:
            storage = _engine_object_storage()
            if storage is not None:
                from naas_abi.apps.nexus.slides.adapters.secondary.object_storage_capacity_store import (  # noqa: E501
                    ObjectStorageCapacityStore,
                )

                _STORE = ObjectStorageCapacityStore(storage)
            else:
                _STORE = DirectoryCapacityStore(Path.cwd() / "storage" / "slides" / "capacities")
        return _STORE


def default_browser() -> SealedBrowserPort:
    from naas_abi.apps.nexus.slides.adapters.secondary.chromium_pool import default_pool

    return default_pool()


def slides_browser(request: Request | None = None) -> SealedBrowserPort:
    """The sealed browser of the render check: the app's (``app.state.slides_browser``),
    else the process's pool."""
    found = getattr(request.app.state, "slides_browser", None) if request else None
    return found if found is not None else default_browser()


def layout_dirs(template: SlidesTemplate) -> tuple[Path, ...]:
    """The layouts a deck on ``template`` renders with: its own first."""
    own = (template.layouts_dir,) if template.layouts_dir else ()
    return (*own, LAYOUTS_DIR)


def deck_contract(theme: Theme, dirs: tuple[Path, ...], browser: SealedBrowserPort) -> DeckContract:
    """Levels 1 to 3 on ``theme`` and the layouts of ``dirs`` (one per theme and
    layouts, kept: its shapes are parsed once)."""
    key = (theme_fingerprint(theme), tuple(str(d) for d in dirs))
    with _LOCK:
        found = _CONTRACTS.get(key)
    if found is not None and found.renderer is not None and found.renderer.browser is browser:
        return found
    capacities = capacities_for_theme(
        theme, layout_dirs=dirs, store=capacity_store(), browser=browser
    )
    contract = DeckContract(
        layout_catalog(dirs),
        capacities,
        renderer=RenderCheck(theme, browser=browser, layout_dirs=dirs),
    )
    with _LOCK:
        if len(_CONTRACTS) > 64:
            _CONTRACTS.clear()
        _CONTRACTS[key] = contract
    return contract


def render_stamp(document: Mapping[str, Any], template: SlidesTemplate) -> dict[str, str] | None:
    """What the render check of ``document`` on ``template`` measures it on
    (``render_check.measurement_stamp``): a checked save records it in ``project.json``
    (``render_check``), and the next save measures again only the slides that changed
    when its base's stamp is still this. None when the render check is optional: a
    save may then be unmeasured, and the next one measures the whole deck."""
    if settings.slides_render_check == "optional":
        return None
    return measurement_stamp(document, template.theme, layout_dirs(template))


def check_deck(
    document: Mapping[str, Any],
    template: SlidesTemplate,
    *,
    browser: SealedBrowserPort,
    base: Mapping[str, Any] | None = None,
    assets: AssetResolver = sealed_assets,
) -> Report:
    """Levels 1 to 3 of ``document`` on the template's theme and layouts (its own
    first), its pictures as ``assets`` resolves them. ``base``: a deck saved on the
    same ``render_stamp``, whose unchanged slides are not measured again. Raises
    ``BrowserUnavailable`` when the render cannot be measured and the check is
    required."""
    dirs = layout_dirs(template)
    contract = deck_contract(template.theme, dirs, browser)
    report = contract.check_schema(document)
    if report.ok:
        report = contract.check_structure(document)
    if not report.ok:
        return report
    render = RenderCheck(
        template.theme, browser=browser, engine=contract.engine, layout_dirs=dirs, assets=assets
    )
    try:
        return render.check(document, base=base)
    except BrowserUnavailable as error:
        if settings.slides_render_check != "optional":
            raise
        logger.warning("Slides render check skipped (slides_render_check: optional): %s", error)
        return report


async def require_valid_deck(
    request: Request,
    document: Mapping[str, Any],
    template: SlidesTemplate,
    *,
    base: Mapping[str, Any] | None = None,
    assets: AssetResolver = sealed_assets,
) -> None:
    """Raise 422 with the report when ``document`` fails the contract, 503 when its
    render cannot be checked."""
    try:
        report = await run_in_threadpool(
            check_deck,
            document,
            template,
            browser=slides_browser(request),
            base=base,
            assets=assets,
        )
    except BrowserUnavailable as error:
        raise HTTPException(
            status_code=503, detail=RENDER_UNAVAILABLE.format(reason=error)
        ) from error
    if not report.ok:
        raise HTTPException(
            status_code=422,
            detail={
                "message": REFUSED.format(count=len(report.violations)),
                "report": report.to_dict(),
            },
        )


def start_render_pool() -> None:
    """Warm the Chromium pool in the background (API start)."""
    from naas_abi.apps.nexus.slides.adapters.secondary.chromium_pool import default_pool

    try:
        default_pool().start(wait=False)
    except Exception as error:  # noqa: BLE001 - a save reports it, the API still starts
        logger.warning("Slides render check: Chromium did not start: %s", error)


def stop_render_pool() -> None:
    from naas_abi.apps.nexus.slides.adapters.secondary.chromium_pool import default_pool

    default_pool().close()
