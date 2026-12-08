"""Each organization's own offer, under the platform's limit, once (``organization_offer_v1``;
ADR ``20261208_organization_offer_layer``).

"<O> access" was both the platform's limit on organization O and what O offered its
workspaces: the platform's policy, which O's admins could not write. Now "<O> access" is the
platform's alone, and "<O> offer", owned by O and a sub-policy of it, says what O offers its
workspaces (``container_defaults``). An organization made since has both; for each one
recorded before, the move:

1. makes "<O> offer" from the Allows of "<O> access" (``container_defaults.make_org_offer``;
   one an earlier attempt made is found again);
2. attaches it to "<O> admins" below O, then detaches "<O> access" there (attached first: a
   failure in between leaves both, never neither). An organization whose admins did not hold
   "<O> access" (adopted from the sets' move, attached to nothing) gets no attachment either;
3. puts every policy owned by O or one of its workspaces whose parent was "<O> access" under
   "<O> offer": the workspaces' "<W> access", and O's own policies;
4. records "<O> offer" with the organization (``container_defaults.offer_policy_id``).

Nobody gains or loses access: "<O> offer" allows what "<O> access" allows and sits under it,
whose Denies still apply through the chain. Recorded in ``iam_migrations`` once nothing
failed; an organization that failed is retried at the next start. As ``api``. Idempotent.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.coordination.runtime import INVALIDATION
from naas_abi.apps.nexus.apps.api.app.services.iam import offer_moves
from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import (
    CHANNEL,
    CONTAINER_DEFAULTS,
    DefaultsRecord,
    SqlDefaultsStore,
    _pages,
    make_org_offer,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.names import (
    is_org_container,
    org_below,
    org_of,
)
from naas_abi_core.engine.call_context import as_service_account
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

logger = logging.getLogger(__name__)

MIGRATION_NAME = "organization_offer_v1"


@dataclass
class Report:
    # ``{organization container: its "<O> offer"}``, made or found.
    offers: dict[str, str] = field(default_factory=dict)
    reparented: int = 0
    attached: int = 0
    detached: int = 0
    failed: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "offers": dict(sorted(self.offers.items())),
            "reparented": self.reparented,
            "attached": self.attached,
            "detached": self.detached,
            "failed": dict(sorted(self.failed.items())),
        }


def _within(owner: str, container: str) -> bool:
    return owner == container or owner.startswith(container + "/")


def apply(iam: Any, organizations: Mapping[str, tuple[DefaultsRecord, str]]) -> Report:
    """``organizations``: ``{organization container: (its record, its name)}``. As ``api``."""
    report = Report()
    with as_service_account("api"):
        policies = _pages(iam.list_policies)
        for container, (record, label) in sorted(organizations.items()):
            access = record.access_policy_id
            if not access or not is_org_container(container):
                continue
            try:
                offer = record.offer_policy_id or make_org_offer(iam, container, label, access)
                admins = record.admins_group_id
                if admins:
                    below = org_below(org_of(container) or "")
                    held = {
                        (a.policy_id, a.scope) for a in iam.list_attachments(principal_id=admins)
                    }
                    if (access, below) in held:
                        if (offer, below) not in held:
                            iam.attach_policy(offer, admins, below)
                            report.attached += 1
                        iam.detach_policy(access, admins, below)
                        report.detached += 1
                for policy in policies:
                    if (
                        policy.parent_id != access
                        or str(policy.id) == offer
                        or not _within(str(policy.owner_scope), container)
                    ):
                        continue
                    current = iam.get_policy(policy.id)
                    if current.parent_id != access:
                        continue
                    iam.update_policy(current.id, expected_revision=current.revision, parent=offer)
                    report.reparented += 1
                report.offers[container] = offer
            except Exception as exc:  # noqa: BLE001 - reported, retried at the next start
                logger.exception(f"{container}: no offer of its own yet")
                report.failed[container] = str(exc)
    return report


async def organizations(db: AsyncSession) -> dict[str, tuple[DefaultsRecord, str]]:
    """Every organization Nexus recorded (``container_defaults``), with its name."""
    names = {
        str(row[0]): str(row[1] or row[0])
        for row in (await db.execute(text("SELECT id, name FROM organizations"))).all()
    }
    found: dict[str, tuple[DefaultsRecord, str]] = {}
    for record in await SqlDefaultsStore(db).all():
        org_id = org_of(record.container)
        if is_org_container(record.container) and org_id:
            found[record.container] = (record, names.get(org_id, org_id))
    return found


async def migrate(db: AsyncSession, iam: Any) -> Report | None:
    """Once: each organization recorded has its "<O> offer", its admins hold it and what was
    under "<O> access" is under it. None when recorded."""
    if await offer_moves.recorded(db, MIGRATION_NAME):
        return None
    found = await organizations(db)
    report = await run_in_threadpool(apply, iam, found)
    store = SqlDefaultsStore(db)
    for container, offer in report.offers.items():
        record = found[container][0]
        if record.offer_policy_id == offer:
            continue
        updated = replace(record, offer_policy_id=offer)
        await store.put(updated)
        CONTAINER_DEFAULTS.remember(updated)
    await db.commit()
    for container in report.offers:
        INVALIDATION.tell_others(CHANNEL, container)
    if report.failed:
        logger.warning(
            "Organization offers: %d organizations not converted yet (next start): %s",
            len(report.failed),
            report.failed,
        )
        return report
    await offer_moves.record(db, MIGRATION_NAME, report.to_dict())
    logger.info("Organization offers: %s", report.to_dict())
    return report


__all__ = ["MIGRATION_NAME", "Report", "apply", "migrate", "organizations"]
