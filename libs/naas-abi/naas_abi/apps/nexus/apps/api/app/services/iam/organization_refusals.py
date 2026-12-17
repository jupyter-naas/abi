"""What its organization's access denies, out of each workspace's offer, once
(``workspace_offers_without_organization_denies_v1``; issue #2052).

A workspace was made offering every enabled feature of the deployment
(``container_defaults.new_workspace_offer``), whatever its organization's access allowed
or denied. In an organization whose "<O> access" denies a feature (an access level capped
to none, a Deny written by hand), its "<W> access" named that feature anyway, and a write
of it could then be refused by IAM's "grant only what you hold" (the caller's holdings deny
it, and the chain does not take it back where "<W> access" is not under "<O> access"), even
to a workspace or platform admin: no dataset closure, no agent added, no feature taken
back.

A new workspace's offer is met with its organization's now (``container_defaults``), and
every write of "<W> access" drops first what the organization's access denies
(``FeatureAccessService._healed``). This move cleans the offers written before, once: from
each recorded "<W> access" of a workspace in an organization, what a Deny of its
organization's access (or of a policy above it) names for the section's action
(``workspace_offer.without_denied``: module items, features, search sources, ontology files,
models). A wildcard a Deny reaches only in part (every model with one model denied, a whole
module with one of its agents denied), which IAM refuses to write as well, is named item by
item: what the deployment has of it (``container_defaults.deployment_known``) within the
organization's allow-lists, less what is denied. One that cannot be named (the models or the
modules not listed in full, or listed empty: a module whose worker is not seen yet) is left
and the workspace counted as failed, so the move is not recorded and runs again at the next
start (issue #2055). What the deployment has is read only when a wildcard needs it. Every
other name and statement is kept as it is (``with_offer``); a name beyond the
organization's allow-list, which the chain bounds, stays too. Nobody loses access: what an
organization denies granted nothing in its workspaces. A name taken out stays out when the
organization lifts its Deny later, as for a new workspace: the workspace's admins offer it
again.

What is removed is logged per workspace and recorded with the move in ``iam_migrations``
once nothing failed; a workspace that fails is retried at the next start. As ``api``.
Idempotent. It runs after ``organization_access`` (``main._offer_moves``), which gives each
organization its one access policy.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.iam import offer_moves
from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import (
    deployment_known,
    organization_chain,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.names import (
    is_workspace_container,
    org_container,
    org_of,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import (
    Known,
    in_offer_form,
    offer_of,
    partly_denied,
    refused_part,
    with_offer,
    without_denied,
)
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam.IAMPorts import IAMNotFoundError, ResourceNotFoundError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

logger = logging.getLogger(__name__)

MIGRATION_NAME = "workspace_offers_without_organization_denies_v1"


@dataclass
class Report:
    # ``{workspace container: {section: [what was removed]}}``.
    cleaned: dict[str, dict[str, list[str]]] = field(default_factory=dict)
    kept: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "cleaned": dict(sorted(self.cleaned.items())),
            "kept": len(self.kept),
            "failed": dict(sorted(self.failed.items())),
        }


def _offers(
    iam: Any, policies: Mapping[str, str], report: Report
) -> Iterator[tuple[str, Any, list[Any]]]:
    """Each workspace's "<W> access" of ``policies`` in offer form, with its organization's
    chain (``organization_chain``): ``(container, policy, above)``. A workspace in no
    organization, an access policy gone or no allow-list yet (the access migration's) is
    kept as it is (``report.kept``). As the caller (``api``)."""
    for container, policy_id in sorted(policies.items()):
        if not is_workspace_container(container):
            continue
        org_id = org_of(container)
        organization_access = policies.get(org_container(org_id)) if org_id else None
        if not organization_access:
            report.kept.append(container)
            continue
        try:
            policy = iam.get_policy(policy_id)
        except (IAMNotFoundError, ResourceNotFoundError):
            report.kept.append(container)
            continue
        if not in_offer_form(policy.document):
            report.kept.append(container)
            continue
        yield container, policy, organization_chain(iam, organization_access)


def partly_denied_anywhere(iam: Any, policies: Mapping[str, str]) -> list[str]:
    """The workspaces whose offer holds a wildcard their organization denies in part:
    only then is what the deployment has read (``deployment_known``: the modules over
    NATS, the model registry), never at a start that does not need it. As ``api``."""
    found: list[str] = []
    with as_service_account("api"):
        for container, policy, above in _offers(iam, policies, Report()):
            if partly_denied(offer_of(policy.document), above, container):
                found.append(container)
    return found


def apply(iam: Any, policies: Mapping[str, str], known: Known | None = None) -> Report:
    """Each workspace's "<W> access" of ``policies`` (``{container: access policy id}``, the
    organizations' among them) without what its organization's access denies, a wildcard
    a Deny reaches in part named item by item from ``known``. A workspace in no
    organization, an access policy gone or no allow-list yet (the access migration's) is
    kept as it is; one whose wildcard cannot be named (what the deployment has not known,
    or listed empty: a module whose worker is not seen yet) keeps it, is cleaned of the
    rest and failed, retried at the next start (issue #2055). As ``api``."""
    report = Report()
    with as_service_account("api"):
        for container, policy, above in _offers(iam, policies, report):
            try:
                offer = offer_of(policy.document)
                met = without_denied(offer, above, container, known)
                left = partly_denied(met, above, container)
                if met != offer:
                    iam.update_policy(
                        policy.id,
                        expected_revision=policy.revision,
                        document=with_offer(policy.document, met),
                    )
                    removed = refused_part(offer, met)
                    report.cleaned[container] = removed
                    logger.info(
                        f"{container} ({policy.name}): removed what its organization denies: "
                        f"{removed}"
                    )
                if left:
                    # IAM still refuses to write it: named at a start that lists them.
                    logger.warning(
                        f"{container} ({policy.name}): its organization denies part of "
                        f"{left}, not named item by item yet (the deployment's list is not "
                        "readable or empty)"
                    )
                    report.failed[container] = f"partly denied, not named yet: {left}"
                elif met == offer:
                    report.kept.append(container)
            except Exception as exc:  # noqa: BLE001 - reported, retried at the next start
                logger.exception(f"{container}: what its organization denies is not removed")
                report.failed[container] = str(exc)
    return report


async def migrate(db: AsyncSession, iam: Any, known: Known | None = None) -> Report | None:
    """Once: what its organization's access denies, out of every recorded workspace's offer
    (``known``: what the deployment has; read only when a workspace's wildcard is denied
    in part, when not given). None when recorded; not recorded while a workspace failed."""
    if await offer_moves.recorded(db, MIGRATION_NAME):
        return None
    policies = await offer_moves.access_policies(db)
    if known is None and await run_in_threadpool(partly_denied_anywhere, iam, policies):
        known = await deployment_known()
    report = await run_in_threadpool(apply, iam, policies, known)
    if report.cleaned:
        from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ

        AUTHZ.forget_offers()  # what the workspaces' lists show (``filter_scopes``)
    if report.failed:
        logger.warning(
            "Workspace offers without their organization's denies: %d not cleaned yet "
            "(next start): %s",
            len(report.failed),
            report.failed,
        )
        return report
    await offer_moves.record(db, MIGRATION_NAME, report.to_dict())
    logger.info("Workspace offers without their organization's denies: %s", report.to_dict())
    return report


__all__ = ["MIGRATION_NAME", "Report", "apply", "migrate", "partly_denied_anywhere"]
