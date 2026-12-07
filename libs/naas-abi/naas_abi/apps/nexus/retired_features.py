"""Feature keys Nexus no longer has, still accepted in a configuration's ``feature_flags``.

``tasks`` (Workspace Tasks) was removed. A configuration that still names it in
``enabled_features``, ``level_features``, ``role_baseline``, ``organization_overrides`` or
``workspace_overrides`` starts: the key is removed before the lists are read, with one
warning for each setting that names it. Shared by the mounted (``naas_abi`` module) and the
standalone Nexus configuration."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

_log = logging.getLogger(__name__)

RETIRED_FEATURES: tuple[str, ...] = ("tasks",)
_SETTINGS = (
    "enabled_features",
    "level_features",
    "role_baseline",
    "organization_overrides",
    "workspace_overrides",
)
# One warning for each setting, in a process that reads the configuration more than once.
_warned: set[str] = set()


def _without(value: Any) -> tuple[Any, bool]:
    """``value`` without the retired keys: in lists of features, and as the keys of a
    ``{feature: bool}`` map. Whether one was there."""
    if isinstance(value, list):
        kept = [item for item in value if item not in RETIRED_FEATURES]
        return kept, len(kept) != len(value)
    if isinstance(value, Mapping):
        found = False
        kept_map: dict[Any, Any] = {}
        for key, item in value.items():
            if key in RETIRED_FEATURES and isinstance(item, bool):
                found = True
                continue
            kept_map[key], dropped = _without(item)
            found = found or dropped
        return kept_map, found
    return value, False


def drop_retired_features(data: Any) -> Any:
    """``feature_flags`` as given, without the retired feature keys (a ``mode="before"``
    validator of the models that read it)."""
    if not isinstance(data, Mapping):
        return data
    data = dict(data)
    for name in _SETTINGS:
        if data.get(name) is None:
            continue
        data[name], found = _without(data[name])
        if found and name not in _warned:
            _warned.add(name)
            _log.warning(
                "feature_flags.%s names the feature %s, which Nexus no longer has "
                "(Workspace Tasks was removed): it does nothing and can be removed "
                "from the configuration.",
                name,
                " and ".join(repr(key) for key in RETIRED_FEATURES),
            )
    return data


__all__ = ["RETIRED_FEATURES", "drop_retired_features"]
