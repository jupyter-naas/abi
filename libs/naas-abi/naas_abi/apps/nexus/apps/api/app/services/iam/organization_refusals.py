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
module with one of its agents denied) is named item by item only where "<W> access" is not
under its organization's, where IAM refuses to write it as it is: what the deployment has of
it (``container_defaults.deployment_known``, read only then) within the organization's
allow-lists, less what is denied. Under its organization's, IAM takes the denied part back
through the chain: the wildcard is kept. One that cannot be named (the models or the modules
not listed in full, or listed empty: a module whose worker is not seen yet) is left and the
workspace counted as failed, so the move is not recorded and runs again at the next start
(issue #2055), up to ``MAX_ATTEMPTS`` starts: then it is recorded with those workspaces as
``pending``, a warning naming them. Each policy is read once per start, each
organization's chain once. Every other name and statement is kept as it is (``with_offer``); a name beyond the
organization's allow-list, which the chain bounds, stays too. Nobody loses access: what an
organization denies granted nothing in its workspaces. A name taken out stays out when the
organization lifts its Deny later, as for a new workspace: the workspace's admins offer it
again.

What is removed is logged per workspace and recorded with the move in ``iam_migrations``
once nothing failed (or after ``MAX_ATTEMPTS`` starts); a workspace that fails is retried at
the next start. As ``api``.
Idempotent. It runs after ``organization_access`` (``main._offer_moves``), which gives each
organization its one access policy.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.iam import offer_moves
from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import (
    deployment_known,
    is_under,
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
# Its starts that left a workspace failed (``{"attempts": n}``), until it is recorded.
ATTEMPTS_NAME = f"{MIGRATION_NAME}.attempts"
# The starts it retries a failed workspace before it is recorded with it pending.
MAX_ATTEMPTS = 5


@dataclass
class Report:
    # ``{workspace container: {section: [what was removed]}}``.
    cleaned: dict[str, dict[str, list[str]]] = field(default_factory=dict)
    kept: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)
    # Recorded after ``MAX_ATTEMPTS`` starts with these still failed (``failed``'s).
    pending: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        found: dict[str, Any] = {
            "cleaned": dict(sorted(self.cleaned.items())),
            "kept": len(self.kept),
            "failed": dict(sorted(self.failed.items())),
        }
        if self.pending:
            found["pending"] = dict(sorted(self.pending.items()))
        return found


@dataclass(frozen=True)
class _Entry:
    """A workspace's "<W> access" as read once: its container, the policy, its organization's
    chain and whether "<W> access" is under it in IAM."""

    container: str
    policy: Any
    above: list[Any]
    under: bool

    def unnamed(self) -> dict[str, list[str]]:
        """Its wildcards its organization denies in part that IAM refuses to write as they
        are: only where "<W> access" is not under its organization's (the chain does not
        take the denied part back)."""
        if self.under:
            return {}
        return partly_denied(offer_of(self.policy.document), self.above, self.container)


def read(iam: Any, policies: Mapping[str, str], report: Report) -> list[_Entry]:
    """Each workspace's "<W> access" of ``policies`` (``{container: access policy id}``, the
    organizations' among them) in offer form, read once, its organization's chain read
    once per organization. A workspace in no organization, an access policy gone or no
    allow-list yet (the access migration's) is kept as it is (``report.kept``). As ``api``."""
    entries: list[_Entry] = []
    chains: dict[str, list[Any]] = {}
    with as_service_account("api"):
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
            if organization_access not in chains:
                chains[organization_access] = organization_chain(iam, organization_access)
            entries.append(
                _Entry(
                    container,
                    policy,
                    chains[organization_access],
                    is_under(iam, policy, organization_access),
                )
            )
    return entries


def clean(iam: Any, entries: Sequence[_Entry], known: Known | None, report: Report) -> None:
    """Each of ``entries`` without what its organization's access denies. A wildcard a Deny
    reaches in part is named item by item from ``known`` where "<W> access" is not under
    its organization's (IAM refuses it as it is there); one that cannot be named (what the
    deployment has not known, or listed empty: a module whose worker is not seen yet) is
    kept, the rest cleaned and the workspace failed, retried at the next start (issue
    #2055). Under its organization's, IAM accepts it: kept as it is. As ``api``."""
    with as_service_account("api"):
        for entry in entries:
            container, policy = entry.container, entry.policy
            try:
                offer = offer_of(policy.document)
                met = without_denied(
                    offer, entry.above, container, known, name_wildcards=not entry.under
                )
                left = {} if entry.under else partly_denied(met, entry.above, container)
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


def apply(iam: Any, policies: Mapping[str, str], known: Known | None = None) -> Report:
    """``read`` then ``clean``, in one go (``known`` given). As ``api``."""
    report = Report()
    clean(iam, read(iam, policies, report), known, report)
    return report


async def migrate(db: AsyncSession, iam: Any, known: Known | None = None) -> Report | None:
    """Once: what its organization's access denies, out of every recorded workspace's offer.
    Each policy is read once; what the deployment has (``known``, when not given) only when
    a workspace's wildcard needs naming. None when recorded. Not recorded while a workspace
    failed, retried at the next start; after ``MAX_ATTEMPTS`` starts (counted in
    ``iam_migrations``, ``ATTEMPTS_NAME``) recorded with what is still failed as
    ``pending``, and a warning: a module whose worker never shows, a registry that lists
    no model, would otherwise cost every start a pass."""
    if await offer_moves.recorded(db, MIGRATION_NAME):
        return None
    policies = await offer_moves.access_policies(db)
    report = Report()
    entries = await run_in_threadpool(read, iam, policies, report)
    if known is None and any(entry.unnamed() for entry in entries):
        known = await deployment_known()
    await run_in_threadpool(clean, iam, entries, known, report)
    if report.cleaned:
        from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ

        AUTHZ.forget_offers()  # what the workspaces' lists show (``filter_scopes``)
    if report.failed:
        attempts = int((await offer_moves.report_of(db, ATTEMPTS_NAME) or {}).get("attempts", 0))
        attempts += 1
        if attempts < MAX_ATTEMPTS:
            await offer_moves.rewrite(db, ATTEMPTS_NAME, {"attempts": attempts})
            logger.warning(
                "Workspace offers without their organization's denies: %d not cleaned yet "
                "(attempt %d of %d, next start): %s",
                len(report.failed),
                attempts,
                MAX_ATTEMPTS,
                report.failed,
            )
            return report
        report.pending = dict(report.failed)
        logger.warning(
            "Workspace offers without their organization's denies: recorded after %d starts "
            "with %d workspaces not cleaned, left to their administrators (a wildcard their "
            "organization denies in part that the deployment's list never named, or an "
            "error): %s",
            attempts,
            len(report.pending),
            report.pending,
        )
    await offer_moves.record(db, MIGRATION_NAME, report.to_dict())
    logger.info("Workspace offers without their organization's denies: %s", report.to_dict())
    return report


__all__ = [
    "ATTEMPTS_NAME",
    "MAX_ATTEMPTS",
    "MIGRATION_NAME",
    "Report",
    "apply",
    "clean",
    "migrate",
    "read",
]
