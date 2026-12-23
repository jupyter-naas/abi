"""When a theme changes, and when its measured capacities are stale.

Capacities (characters per slot, ``layouts/<layout>/capacities/<theme>.json``) depend
on the fonts and the type scale only: colours and logos never move a line break. So:

- ``theme_fingerprint`` changes with anything in ``theme.json`` (an HTTP ETag, a cache key);
- ``measurement_fingerprint`` changes only with what a measurement depends on. A
  measurement records the fingerprint it was made for (``"fingerprint"`` next to
  ``"slots"``); ``capacities_stale`` tells a consumer to measure again (#2204, #2205).

A pull, not an event: the theme is derived on every read from the branding, so whoever
holds capacities compares fingerprints when it reads the theme, and nothing needs to be
told of a branding save.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from naas_abi.apps.nexus.slides.theme.model import Theme


def _digest(data: Any) -> str:
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def theme_fingerprint(theme: Theme) -> str:
    return _digest(theme.to_json())


def measurement_fingerprint(theme: Theme) -> str:
    data = theme.to_json()
    return _digest({"fonts": data["fonts"], "type_scale": data["type_scale"]})


def capacities_stale(theme: Theme, measured: dict[str, Any] | None) -> bool:
    """Whether a capacities file (``{"theme", "fingerprint", "slots"}``) was measured for
    another version of the theme. One without a fingerprint is stale."""
    if not measured:
        return True
    return measured.get("fingerprint") != measurement_fingerprint(theme)
