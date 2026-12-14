"""Features added after the offers were written, offered once by every offer that offers
features: the platform's ("Platform access"), each organization's and each workspace's.

A feature new to ``KNOWN_FEATURE_KEYS`` is in no offer written before it: nobody would
reach it until a platform admin, then an organization's and a workspace's admins, each
turned it on. A feature listed here is turned on in those offers at the first start that
knows it, once (``iam_migrations``): an admin who turns it off later keeps it off.

Who uses it stays the levels' (``levels.level_features``): a workspace admin uses every
feature, a Member and a Viewer those of their level (``orchestrations`` is in neither,
``vectors`` a Member's) unless the deployment's ``level_features`` says otherwise.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import (
    FEATURES_SID,
    in_offer_form,
    offer_of,
    offer_section,
    with_offer,
)
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

_log = logging.getLogger(__name__)

# Each feature introduced, and the migration that offers it once.
INTRODUCED: dict[str, str] = {
    "orchestrations": "feature_orchestrations_offered_v1",
    "vectors": "feature_vectors_offered_v1",
}


def offers_features(document: Any) -> bool:
    """Whether ``document`` is an offer that offers at least one feature."""
    raw = document.to_dict() if hasattr(document, "to_dict") else document
    statements = (raw or {}).get("statements") or ()
    return in_offer_form(document) and any(
        isinstance(s, dict) and offer_section(s.get("sid")) == FEATURES_SID and s.get("resources")
        for s in statements
    )


def offer_everywhere(iam: Any, key: str, *, pages: Callable[..., list[Any]] | None = None) -> int:
    """Add ``key`` to every offer that offers features and lacks it; how many changed."""
    from naas_abi.apps.nexus.apps.api.app.services.iam.levels import _pages

    done = 0
    for policy in (pages or _pages)(iam.list_policies):
        if not offers_features(policy.document):
            continue
        offer = offer_of(policy.document)
        if key in offer.features:
            continue
        iam.update_policy(
            policy.id,
            expected_revision=policy.revision,
            document=with_offer(policy.document, replace(offer, features=offer.features | {key})),
        )
        done += 1
    return done


async def _recorded(db: AsyncSession, name: str) -> bool:
    found = await db.execute(text("SELECT 1 FROM iam_migrations WHERE name = :n"), {"n": name})
    return found.first() is not None


async def migrate(db: AsyncSession) -> dict[str, int]:
    """Offer each introduced feature everywhere, once; what each changed."""
    from fastapi.concurrency import run_in_threadpool
    from naas_abi.apps.nexus.apps.api.app.services.iam import platform_offer, runtime
    from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ
    from naas_abi_core.engine.call_context import as_service_account

    changed: dict[str, int] = {}
    for key, name in INTRODUCED.items():
        if await _recorded(db, name):
            continue

        def run(key: str = key) -> int:
            with as_service_account("api"):
                return offer_everywhere(runtime.iam(), key)

        count = await run_in_threadpool(run)
        await db.execute(
            text("INSERT INTO iam_migrations (name, applied_at, report) VALUES (:n, :at, :r)"),
            {
                "n": name,
                "at": datetime.now(UTC).replace(tzinfo=None),
                "r": json.dumps({"feature": key, "offers": count}),
            },
        )
        await db.commit()
        changed[key] = count
        _log.info(f"Offered {key} in {count} offers")
    if changed:
        platform_offer.forget()
        AUTHZ.forget_offers()
    return changed
