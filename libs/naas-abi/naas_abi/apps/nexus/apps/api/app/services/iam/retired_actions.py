"""What the ``nexus`` catalog no longer declares, removed from the policies that name it,
before the catalog registers.

IAM refuses a catalog version that drops an action a customer policy still names
(``IAMService.register_catalog``), and a policy saved with an action no catalog declares,
or with a wildcard that matches none, is refused. So, before catalog 25 registers (Workspace
Tasks removed), every customer policy loses, in each statement:

- the actions ``RETIRED_ACTIONS``, and any pattern that matched one of them and matches no
  action still declared (``nexus:*Tasks``; ``*:ListTasks`` stays: ``work:ListTasks``
  matches it);
- the resources of the ``tasks`` feature (``.../nexus:feature/tasks``, in offers and level
  policies) and of the ``task`` type (``.../nexus:task/...``).

A statement left with no action or no resource goes; a policy left with no statement is
deleted (it granted nothing that still exists). Managed policies are IAM's: it rewrites them.

It runs while the registered ``nexus`` catalog still declares a retired action: once the
new catalog is registered, never again. A policy it could not change is logged; the
registration then fails as before, and the next start tries again. As the engine, the
account that registers the catalog.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from naas_abi_core.services.iam.catalog import ActionCatalog
from naas_abi_core.services.iam.IAMPorts import RevisionConflictError
from naas_abi_core.services.iam.names import matches
from naas_abi_core.services.iam.policy import PolicyDocument, Statement

logger = logging.getLogger(__name__)

SERVICE = "nexus"
# Catalog 25: Workspace Tasks removed.
RETIRED_ACTIONS: tuple[str, ...] = (
    "nexus:ListTasks",
    "nexus:UpdateTasks",
    "nexus:ManageTasks",
)
_RETIRED_RESOURCES = (
    re.compile(r"(?:^|/)nexus:feature/tasks$"),
    re.compile(r"(?:^|/)nexus:task(?:/|$)"),
)
_ATTEMPTS = 3


@dataclass
class Report:
    # Policies rewritten, and those deleted (nothing left), by id.
    updated: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)

    def __bool__(self) -> bool:
        return bool(self.updated or self.deleted or self.failed)


def _retired_action(pattern: str, declared: Sequence[str]) -> bool:
    if not any(matches(pattern, action) for action in RETIRED_ACTIONS):
        return False
    return not any(matches(pattern, action) for action in declared)


def _retired_resource(pattern: str) -> bool:
    return any(found.search(pattern) for found in _RETIRED_RESOURCES)


def without_retired(
    document: PolicyDocument, declared: Sequence[str]
) -> tuple[PolicyDocument | None, bool]:
    """``document`` without the retired actions and resources, and whether it changed.
    None when no statement is left. ``declared``: the qualified actions the catalogs
    declare once the new ``nexus`` catalog is registered."""
    statements: list[Statement] = []
    changed = False
    for statement in document.statements:
        actions = tuple(a for a in statement.actions if not _retired_action(a, declared))
        resources = tuple(r for r in statement.resources if not _retired_resource(r))
        if actions == statement.actions and resources == statement.resources:
            statements.append(statement)
            continue
        changed = True
        if actions and resources:
            statements.append(
                Statement(
                    effect=statement.effect,
                    actions=actions,
                    resources=resources,
                    sid=statement.sid,
                )
            )
    if not changed:
        return document, False
    if not statements:
        return None, True
    return PolicyDocument(statements=tuple(statements), version=document.version), True


def _declares_retired(catalogs: Iterable[ActionCatalog]) -> bool:
    for catalog in catalogs:
        if catalog.service == SERVICE:
            return any(catalog.qualified(a.name) in RETIRED_ACTIONS for a in catalog.actions)
    return False


def _declared(catalogs: Iterable[ActionCatalog], new: ActionCatalog) -> list[str]:
    kept = [c for c in catalogs if c.service != new.service] + [new]
    return [c.qualified(a.name) for c in kept for a in c.actions]


def _customer_policies(iam: Any) -> list[Any]:
    found: list[Any] = []
    after: str | None = None
    while True:
        page = iam.list_policies(limit=500, after=after)
        found += [p for p in page.items if not p.managed]
        after = page.next_after
        if not after:
            return found


def _strip_one(iam: Any, policy_id: str, declared: Sequence[str], report: Report) -> None:
    for _ in range(_ATTEMPTS):
        policy = iam.get_policy(policy_id)
        document, changed = without_retired(policy.document, declared)
        if not changed:
            return
        try:
            if document is None:
                iam.delete_policy(policy.id)
                report.deleted.append(policy.id)
            else:
                iam.update_policy(policy.id, expected_revision=policy.revision, document=document)
                report.updated.append(policy.id)
            return
        except RevisionConflictError:
            continue  # another start changed it: read it again
    raise RevisionConflictError(f"{policy_id} kept changing")


def strip(iam: Any, new: ActionCatalog) -> Report:
    """Remove the retired actions and resources from every customer policy, while the
    registered ``nexus`` catalog still declares a retired action. In the caller's
    context (the engine, before it registers ``new``)."""
    report = Report()
    catalogs = iam.list_catalogs()
    if not _declares_retired(catalogs):
        return report
    declared = _declared(catalogs, new)
    for policy in _customer_policies(iam):
        if without_retired(policy.document, declared)[1]:
            try:
                _strip_one(iam, policy.id, declared, report)
            except Exception as exc:  # noqa: BLE001 - logged; the next start tries again
                report.failed[policy.id] = f"{type(exc).__name__}: {exc}"
    if report.failed:
        logger.warning(
            "Workspace Tasks' actions are still in %d policies (%s): the nexus catalog "
            "will not register until they are removed",
            len(report.failed),
            report.failed,
        )
    if report.updated or report.deleted:
        logger.info(
            "Workspace Tasks' actions and resources removed from %d policies; "
            "%d policies granted nothing else and were deleted (%s)",
            len(report.updated),
            len(report.deleted),
            ", ".join(report.deleted) or "none",
        )
    return report


__all__ = ["RETIRED_ACTIONS", "Report", "strip", "without_retired"]
