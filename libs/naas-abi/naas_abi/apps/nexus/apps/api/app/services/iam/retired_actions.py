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

A statement left with no action or no resource goes. A policy left with no statement is
not deleted: it may be attached, waiting in an invitation, a parent, or a container's access
policy (its offer), which IAM or the container's record still names. It gets a document
that grants nothing (an Allow on ``%00``, a name nothing has): an offer the empty offer
``container_defaults.nothing_document()``, another policy the same statement under
``RETIRED_SID``, written from ``${scope}`` or, where IAM refuses that (attached unscoped),
on the platform's absolute name. Managed policies are IAM's: it rewrites them.

It runs while the registered ``nexus`` catalog still declares a retired action: once the
new catalog is registered, never again. A policy it could not change is logged; the
registration then fails as before, and the next start tries again. As the engine, the
account that registers the catalog.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from naas_abi_core import logger
from naas_abi_core.services.iam.catalog import ActionCatalog
from naas_abi_core.services.iam.IAMPorts import RevisionConflictError
from naas_abi_core.services.iam.names import PLATFORM, matches
from naas_abi_core.services.iam.policy import POLICY_VERSION, PolicyDocument, Statement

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
# The statement of a policy that kept nothing else.
RETIRED_SID = "WorkspaceTasksRemoved"
_NOTHING = "module:agent/%00"


@dataclass
class Report:
    # Policies rewritten, and those of them left granting nothing, by id.
    updated: list[str] = field(default_factory=list)
    emptied: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)

    def __bool__(self) -> bool:
        return bool(self.updated or self.failed)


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


def _grants_nothing(sid: str, resource: str) -> dict[str, Any]:
    return {
        "version": POLICY_VERSION,
        "statements": [
            {
                "sid": sid,
                "effect": "Allow",
                "actions": ["module:UseAgent"],
                "resources": [resource],
            }
        ],
    }


def nothing_left(document: PolicyDocument) -> list[dict[str, Any]]:
    """What a policy that kept no statement is written as, in the order to try: each
    grants nothing. An offer stays an offer (the empty one). Written from ``${scope}``
    first (a policy owned by a container, or attached at a scope, must be), then on the
    platform's absolute name (a policy attached unscoped may not name ``${scope}``)."""
    from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import (
        nothing_document,
    )
    from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import in_offer_form

    if in_offer_form(document):
        return [nothing_document()]
    return [
        _grants_nothing(RETIRED_SID, "${scope}/" + _NOTHING),
        _grants_nothing(RETIRED_SID, PLATFORM + _NOTHING),
    ]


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


def _write(iam: Any, policy: Any, candidates: Sequence[Any]) -> None:
    """The first of ``candidates`` IAM takes. A ``ValueError`` (the scope rules of where
    the policy is attached) tries the next; the last one's is raised."""
    for index, document in enumerate(candidates):
        try:
            iam.update_policy(policy.id, expected_revision=policy.revision, document=document)
            return
        except RevisionConflictError:
            raise
        except ValueError:
            if index == len(candidates) - 1:
                raise


def _strip_one(iam: Any, policy_id: str, declared: Sequence[str], report: Report) -> None:
    for _ in range(_ATTEMPTS):
        policy = iam.get_policy(policy_id)
        document, changed = without_retired(policy.document, declared)
        if not changed:
            return
        try:
            _write(
                iam,
                policy,
                [document] if document is not None else nothing_left(policy.document),
            )
        except RevisionConflictError:
            continue  # another start changed it: read it again
        report.updated.append(policy.id)
        if document is None:
            report.emptied.append(policy.id)
        return
    raise RevisionConflictError(f"{policy_id} kept changing")


def strip(iam: Any, new: ActionCatalog) -> Report:
    """Remove the retired actions and resources from every customer policy, while the
    registered ``nexus`` catalog still declares a retired action. In the caller's
    context (the engine, before it registers ``new``)."""
    catalogs = iam.list_catalogs()
    if not _declares_retired(catalogs):
        return Report()
    return strip_policies(iam, _declared(catalogs, new))


def strip_policies(iam: Any, declared: Sequence[str]) -> Report:
    """``strip`` with no check of the registered catalog: every customer policy, against
    the qualified actions ``declared``."""
    report = Report()
    for policy in _customer_policies(iam):
        if without_retired(policy.document, declared)[1]:
            try:
                _strip_one(iam, policy.id, declared, report)
            except Exception as exc:  # noqa: BLE001 - logged; the next start tries again
                report.failed[policy.id] = f"{type(exc).__name__}: {exc}"
    if report.failed:
        logger.warning(
            f"Workspace Tasks' actions are still in {len(report.failed)} policies "
            f"({report.failed}): the nexus catalog will not register until they are removed"
        )
    if report.updated:
        # Through the core logger (as the other start steps): the API's standard logging
        # keeps WARNING and above only.
        logger.info(
            f"Workspace Tasks' actions and resources removed from {len(report.updated)} "
            f"policies; {len(report.emptied)} of them granted nothing else and now grant "
            f"nothing ({', '.join(report.emptied) or 'none'})"
        )
    return report


__all__ = [
    "RETIRED_ACTIONS",
    "RETIRED_SID",
    "Report",
    "nothing_left",
    "strip",
    "strip_policies",
    "without_retired",
]
