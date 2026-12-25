"""The created ontologies the workspaces offer, opened in their organizations, once
(``created_ontologies_bound_v1``, issue #2295).

An organization's "<O> access" bounds what its workspaces offer: an ontology file it does
not allow is closed in every one of them. Nexus gave a created ontology (its IRI) to the
workspace that made it and to the ones it was given or shared with, in their offers alone,
so in an organization whose access names no ontology (any made since ``ontologies_offer``,
from "Default organization access") nobody but the platform's administrators read it.
Giving one now opens it in the organization too (``container_defaults.open_ontologies``);
this does the same for the ones given before: each created ontology a workspace offers
(``OfferOntologies``, ``OfferOntologiesOrg``), and nothing else, is added to the policies
above its access. Module files stay as each organization chose.

Recorded in ``iam_migrations`` once nothing failed. As ``api``. Idempotent: an IRI already
allowed is not written again.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.iam import offer_moves
from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import open_ontologies
from naas_abi.apps.nexus.apps.api.app.services.iam.names import is_workspace_container
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import offer_of
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam.IAMPorts import IAMNotFoundError, ResourceNotFoundError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

logger = logging.getLogger(__name__)

MIGRATION_NAME = "created_ontologies_bound_v1"


@dataclass
class Report:
    opened: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"opened": self.opened, "failed": self.failed}


def apply(iam: Any, policies: dict[str, str]) -> Report:
    """For each workspace of ``policies`` (``{container: access policy id}``), the created
    ontologies it offers opened in the policies above its access, one write per
    organization. As ``api``."""
    from naas_abi.apps.nexus.apps.api.app.services.ontology.ontology_source import (
        is_created_id,
    )

    report = Report()
    with as_service_account("api"):
        wanted: dict[str, set[str]] = {}
        for container, policy_id in sorted(policies.items()):
            if not is_workspace_container(container):
                continue
            try:
                policy = iam.get_policy(policy_id)
            except (IAMNotFoundError, ResourceNotFoundError):
                continue
            offer = offer_of(policy.document)
            refs = {ref for ref in offer.ontologies | offer.ontologies_org if is_created_id(ref)}
            if refs and policy.parent_id:
                wanted.setdefault(str(policy.parent_id), set()).update(refs)
        for parent, refs in sorted(wanted.items()):
            try:
                if open_ontologies(iam, parent, refs):
                    report.opened.append(parent)
            except Exception as exc:  # noqa: BLE001 - reported, retried at the next start
                report.failed[parent] = str(exc)
    return report


async def migrate(db: AsyncSession, iam: Any) -> Report | None:
    """Once: the created ontologies opened in their organizations. None when recorded."""
    if await offer_moves.recorded(db, MIGRATION_NAME):
        return None
    policies = await offer_moves.access_policies(db)
    report = await run_in_threadpool(apply, iam, policies)
    if report.failed:
        logger.warning(
            "Created ontologies: %d organizations not opened yet (next start): %s",
            len(report.failed),
            report.failed,
        )
        return report
    await offer_moves.record(db, MIGRATION_NAME, report.to_dict())
    logger.info("Created ontologies opened in their organizations: %s", report.to_dict())
    return report


__all__ = ["MIGRATION_NAME", "Report", "apply", "migrate"]
