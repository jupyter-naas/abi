"""A workspace's cap of the work service, as Nexus writes it (Access › Services, ``access_levels.statements``): one
Deny of every work action above the level, on ``${scope}/work:*``. The Nexus tests check that both agree."""

from __future__ import annotations

from typing import Any

from naas_abi_core.services.work.iam_catalog import CATALOG

_RANK = {"list": 0, "read": 0, "write": 1, "admin": 2}


def cap_statements(level: str) -> list[dict[str, Any]]:
    """The cap of ``service:work`` at ``level`` (``read`` or ``write``)."""
    above = sorted(
        CATALOG.qualified(a.name)
        for a in CATALOG.actions
        if _RANK[a.level] > _RANK[level]
    )
    return [
        {
            "sid": "Cap",
            "effect": "Deny",
            "actions": above,
            "resources": [f"${{scope}}/{CATALOG.service}:*"],
        }
    ]
