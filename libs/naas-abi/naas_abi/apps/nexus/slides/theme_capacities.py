"""The capacities of any theme: committed for the built-in ones, measured once for the
others (#2205).

    capacities = capacities_for_theme(theme, store=ObjectStorageCapacityStore(storage))
    contract = DeckContract(catalog, capacities, renderer=RenderCheck(theme))

Capacities depend on the layouts, the element stylesheets, the fonts and the type
scale only (``slides.theme.measurement_fingerprint``), never on colours or logos. So:

1. a theme whose measurement fingerprint is a built-in theme's (an organization that
   kept the default fonts and sizes) reads that theme's committed files
   (``layouts/<id>/capacities/<theme>.json``), as long as they are not stale;
2. any other is looked up in a store (``port.CapacityStorePort``), by the fingerprint
   of the layouts and of its measurement: two workspaces with the same fonts share one
   measurement, and a branding change of fonts or sizes is a new key, so a stale entry
   is never read (``capacities_stale`` is the key changing);
3. a miss is measured in the sealed browser (``measure_capacities``, about 1 s) and
   stored.

The Nexus API's store is the platform's object storage
(``adapters.secondary.object_storage_capacity_store``), so every replica reads what
one measured; ``DirectoryCapacityStore`` (a folder on disk) is for development and
tests, ``MemoryCapacityStore`` for one process.

Without a browser, the specs' capacities are used, the smallest measured on the built-in
themes; the render check (level 3) still refuses whatever overflows.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import tempfile
import threading
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from naas_abi.apps.nexus.slides.browser import BrowserUnavailable
from naas_abi.apps.nexus.slides.capacities import (
    CAPACITIES_DIR,
    Capacities,
    read_measured_capacities,
    resolve_capacities,
)
from naas_abi.apps.nexus.slides.port import CapacityStorePort, SealedBrowserPort
from naas_abi.apps.nexus.slides.render import layout_catalog, stylesheet
from naas_abi.apps.nexus.slides.spec import LAYOUTS_DIR, LayoutCatalog
from naas_abi.apps.nexus.slides.theme import measurement_fingerprint
from naas_abi.apps.nexus.slides.themes import (
    BUILTIN_THEMES,
    ThemeInput,
    as_theme,
    builtin_theme,
)

logger = logging.getLogger(__name__)


__all__ = [
    "CapacityStorePort",
    "DirectoryCapacityStore",
    "MemoryCapacityStore",
    "capacities_for_theme",
    "capacity_key",
    "catalog_fingerprint",
]

_KEY = re.compile(r"^[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*$")


def capacity_key(key: str) -> str:
    """``key``, when it is a capacities key (hex fingerprints joined by ``-``): the
    name of a file or an object, so nothing else is accepted."""
    if not _KEY.match(key):
        raise ValueError(f"not a capacities key: {key!r}")
    return key


class MemoryCapacityStore(CapacityStorePort):
    def __init__(self) -> None:
        self._data: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    def get(self, key: str) -> dict[str, Any] | None:
        with self._lock:
            return self._data.get(key)

    def put(self, key: str, measured: Mapping[str, Any]) -> None:
        with self._lock:
            self._data[key] = dict(measured)


class DirectoryCapacityStore(CapacityStorePort):
    """One ``<key>.json`` per measurement in ``directory``, written atomically; read
    through a memory copy. Development and tests: on a server, each replica would
    measure once for itself (the object storage store is shared)."""

    def __init__(self, directory: Path) -> None:
        self.directory = Path(directory)
        self._memory = MemoryCapacityStore()

    def _path(self, key: str) -> Path:
        return self.directory / f"{capacity_key(key)}.json"

    def get(self, key: str) -> dict[str, Any] | None:
        found = self._memory.get(key)
        if found is not None:
            return found
        try:
            data = json.loads(self._path(key).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict):
            return None
        self._memory.put(key, data)
        return data

    def put(self, key: str, measured: Mapping[str, Any]) -> None:
        self._memory.put(key, measured)
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            handle, name = tempfile.mkstemp(dir=self.directory, suffix=".tmp")
            with os.fdopen(handle, "w", encoding="utf-8") as out:
                json.dump(dict(measured), out, indent=2)
                out.write("\n")
            os.replace(name, self._path(key))
        except OSError as error:  # the memory copy still serves this process
            logger.warning("Slides capacities: cannot write %s: %s", key, error)


def catalog_fingerprint(
    catalog: LayoutCatalog, layout_dirs: Sequence[Path] = (LAYOUTS_DIR,)
) -> str:
    """What a measurement depends on besides the theme: the specs, the layouts'
    templates and the element stylesheets."""
    digest = hashlib.sha256(stylesheet().encode("utf-8"))
    for layout_id, spec in sorted(catalog.items()):
        digest.update(json.dumps(spec.model_dump(mode="json"), sort_keys=True).encode())
        for directory in layout_dirs:
            template = Path(directory) / layout_id / "slide.html"
            if template.is_file():
                digest.update(template.read_bytes())
                break
    return digest.hexdigest()[:16]


def _committed(theme_id: str) -> dict[str, Any] | None:
    """A built-in theme's committed measurements, when every file was measured for the
    theme as it is now."""
    fingerprint = measurement_fingerprint(builtin_theme(theme_id))
    for path in LAYOUTS_DIR.glob(f"*/{CAPACITIES_DIR}/{theme_id}.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("fingerprint") != fingerprint:
            return None
    return read_measured_capacities(theme_id) or None


def capacities_for_theme(
    theme: ThemeInput,
    *,
    layout_dirs: Sequence[Path] = (LAYOUTS_DIR,),
    store: CapacityStorePort | None = None,
    browser: SealedBrowserPort | None = None,
) -> Capacities:
    """The capacities ``theme`` gives the layouts of ``layout_dirs`` (module docstring)."""
    data = as_theme(theme)
    layout_dirs = tuple(Path(d) for d in layout_dirs)
    catalog = layout_catalog(layout_dirs)
    fingerprint = measurement_fingerprint(data)
    if layout_dirs == (LAYOUTS_DIR,):
        for builtin in BUILTIN_THEMES:
            if measurement_fingerprint(builtin_theme(builtin)) != fingerprint:
                continue
            committed = _committed(builtin)
            if committed:
                return resolve_capacities(catalog, committed)
    store = store if store is not None else _DEFAULT_STORE
    key = f"{catalog_fingerprint(catalog, layout_dirs)}-{fingerprint}"
    found = store.get(key)
    if found and found.get("fingerprint") == fingerprint:
        return resolve_capacities(catalog, found["slots"])
    if browser is None:
        from naas_abi.apps.nexus.slides.adapters.secondary.chromium_pool import (
            default_pool,
        )

        browser = default_pool()
    from naas_abi.apps.nexus.slides.measure import measure_capacities

    try:
        measured = browser.run(
            lambda page: measure_capacities(data, catalog, page=page)
        )
    except BrowserUnavailable as error:
        logger.warning(
            "Slides capacities of theme %s: no browser to measure them (%s); the"
            " layouts' own capacities apply",
            data.id,
            error,
        )
        return resolve_capacities(catalog)
    store.put(key, {"theme": data.id, "fingerprint": fingerprint, "slots": measured})
    return resolve_capacities(catalog, measured)


_DEFAULT_STORE: CapacityStorePort = MemoryCapacityStore()
