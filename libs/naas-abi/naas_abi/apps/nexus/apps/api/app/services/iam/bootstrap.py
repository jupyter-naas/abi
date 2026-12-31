"""Nexus at startup: its catalog and its role data in IAM.

* ``register_catalog`` gives IAM the ``nexus`` action catalog (the built-in
  roles are regenerated from it; its flags say what they leave out: features,
  the owners' deletes) and the platform grants of the shared repository. No
  role brings a feature: ``role_features`` moved what they brought into each
  workspace's policies.
* ``migrate_role_data`` moves what Nexus kept itself into IAM, once: the
  organization and workspace memberships (and the ``owner_id`` fallbacks) as
  role attachments, the superadmin flags as ``builtin.platform_admin``, and a
  container for every organization and workspace. Afterwards IAM is the only
  record: nothing reads those rows for a decision again.
* ``migrate_role_data_before_names`` is the same move for an install from before
  IAM held any role (Nexus kept every membership, its login decided the rest):
  written in the grammar the moves before container paths read
  (``abi:<org>:<ws>``, ``legacy_names``), and recorded with ``before_iam``, which
  tells those moves to give its people what that login gave them
  (``moved_from_before_iam``).
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from naas_abi.apps.nexus.apps.api.app.core.config import settings
from naas_abi.apps.nexus.apps.api.app.services.iam import legacy_names, retired_actions, runtime
from naas_abi.apps.nexus.apps.api.app.services.iam.catalog import NEXUS_CATALOG
from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import (
    MEMBERSHIPS,
    ROLE_NAMES,
    Memberships,
)
from naas_abi.apps.nexus.apps.api.app.services.iam.names import (
    PLATFORM,
    SERVICE,
    WORKSPACE,
    nexus_resource,
    org_container,
    workspace_container,
)
from naas_abi_core import logger
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam import roles
from naas_abi_core.services.iam.names import resource_name
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

MIGRATION_NAME = "iam_roles_v1"
# In the move's report when the install came from before IAM held any role.
BEFORE_IAM = "before_iam"
# The organization roles Nexus held below the organization too (org-wide).
ORG_WIDE_ROLES = ("owner", "admin")


async def nexus_user_exists(user_id: str) -> bool:
    """Whether Nexus has a user with this id: what lets a legacy id become an IAM user."""
    from naas_abi.apps.nexus.apps.api.app.core.database import AsyncSessionLocal
    from naas_abi.apps.nexus.apps.api.app.services.auth.adapters.secondary.postgres import (
        AuthSecondaryAdapterPostgres,
    )

    async with AsyncSessionLocal() as db:
        return await AuthSecondaryAdapterPostgres(db=db).get_user_by_id(user_id) is not None


def shared_repo_grants(
    repo_id: str, dataset_namespaces: Sequence[str] = ()
) -> list[roles.PlatformGrant]:
    """The one repository slides, documents, sheets and the code section share
    (``coding_repo_id``) is a platform container, so no workspace role reaches it.
    Every workspace member reaches it by level (viewers read, members write): the
    routes still keep a project to its workspace by its branch name, and a
    workspace's own repositories are placed in it.

    ``dataset_namespaces``: the engine's dataset namespaces the deployment shares
    (``shared_dataset_namespaces``), read by every workspace's viewers and members.
    Only those: the engine's own namespaces and every other one stay out of reach of
    workspace roles."""
    grants = [
        roles.PlatformGrant(
            "source_control",
            (
                resource_name("source_control", "repo", repo_id),
                resource_name("source_control", "branch", [repo_id], kind="path") + "/*",
                resource_name("source_control", "proposal", [repo_id], kind="path") + "/*",
            ),
        ),
    ]
    names = [n for n in dict.fromkeys(dataset_namespaces) if n]
    if names:
        # Read by every workspace's members: nothing links such a namespace to one
        # workspace, and Nexus only reads them.
        grants.append(
            roles.PlatformGrant(
                "dataset",
                tuple(
                    resource
                    for name in names
                    for resource in (
                        resource_name("dataset", "namespace", name),
                        resource_name("dataset", "dataset", [name], kind="path") + "/*",
                    )
                ),
                member_writes=False,
            )
        )
        # And Nexus's own names of them (``nexus:dataset``): no role reaches a namespace
        # otherwise, a workspace's offer gives the others (#1935).
        grants.append(
            roles.PlatformGrant(
                SERVICE,
                tuple(
                    resource
                    for name in names
                    for resource in (
                        nexus_resource("dataset", id=[name]),
                        nexus_resource("dataset", id=[name]) + "/*",
                    )
                ),
                member_writes=False,
            )
        )
    return grants


def self_grants(personal_workspaces: bool) -> list[roles.SelfGrant]:
    """What every user holds in ``builtin.self`` by the deployment's choice:
    creating a personal workspace (at the platform, in no organization) when
    ``nexus_config.personal_workspaces`` is on; nothing otherwise. Creating an
    organization is never a user's (the platform admins')."""
    if not personal_workspaces:
        return []
    every_workspace = nexus_resource(WORKSPACE, container=PLATFORM, id="-").rsplit("/", 1)[0]
    return [roles.SelfGrant(f"{SERVICE}:CreateWorkspace", (every_workspace + "/*",))]


def apply_access_settings(iam: Any) -> None:
    """The deployment's access choices, at start: the self grants
    (``personal_workspaces``) as the engine, the model-set policies
    (``models.member_set``, ``model_sets``) as ``api``. A failure of the model
    sets is logged: nobody holds a model set until a start makes them."""
    from naas_abi.apps.nexus.apps.api.app.core.workspace_catalog_seed import live_settings
    from naas_abi.apps.nexus.apps.api.app.services.iam import model_sets

    live = live_settings()
    with as_service_account("engine"):
        iam.set_self_grants(self_grants(bool(getattr(live, "personal_workspaces", False))))
    try:
        with as_service_account("api"):
            model_sets.ensure_configured(iam)
    except Exception:  # noqa: BLE001 - the API starts; the sets are made at the next start
        logger.exception("The model-set policies could not be made")
    # The level groups and the generic level policies (#1585), kept as written.
    from naas_abi.apps.nexus.apps.api.app.services.iam.levels import LEVELS

    try:
        LEVELS.forget()
        LEVELS.get(iam)
    except Exception:  # noqa: BLE001 - made on first need otherwise
        logger.exception("The level groups and policies could not be made")
    # The offers written before this version's sections (Orchestrations' actions).
    from naas_abi.apps.nexus.apps.api.app.services.iam.offer_upgrade import upgrade_offers

    try:
        with as_service_account("api"):
            if done := upgrade_offers(iam):
                logger.info(f"Upgraded {done} offers to this version's sections")
    except Exception:  # noqa: BLE001 - kept as written until the next start
        logger.exception("The offers could not be upgraded")
    # The access levels written before they named the parts of a workspace (its projects).
    from naas_abi.apps.nexus.apps.api.app.services.iam.level_upgrade import upgrade_levels

    try:
        with as_service_account("api"):
            if done := upgrade_levels(iam):
                logger.info(f"Upgraded the access levels of {done} policies")
    except Exception:  # noqa: BLE001 - kept as written until the next start
        logger.exception("The access levels could not be upgraded")
    # What each group of the access model is for, given to those made before (schema 9).
    from naas_abi.apps.nexus.apps.api.app.services.iam.group_descriptions import (
        describe_groups,
    )

    try:
        if done := describe_groups(iam):
            logger.info(f"Described {done} groups of the access model")
    except Exception:  # noqa: BLE001 - shown without one until the next start
        logger.exception("The access model's groups could not be described")


async def register_catalog() -> None:
    """Register the ``nexus`` catalog and the shared repository's platform
    grants, as the engine; then the deployment's access settings
    (``apply_access_settings``). First, the actions the catalog no longer declares
    leave the policies that name them (``retired_actions``), or IAM would refuse it."""
    grants = shared_repo_grants(settings.coding_repo_id, settings.shared_dataset_namespaces)

    def work() -> None:
        iam = runtime.iam()
        with as_service_account("engine"):
            retired_actions.strip(iam, NEXUS_CATALOG)
            iam.register_catalog(NEXUS_CATALOG)
            iam.set_platform_grants(grants)
        apply_access_settings(iam)

    await run_in_threadpool(work)


@dataclass
class MigrationReport:
    applied: bool
    orgs: int = 0
    workspaces: int = 0
    granted: int = 0
    kept: int = 0
    platform_admins: int = 0
    notes: list[str] = field(default_factory=list)


async def _recorded(db: AsyncSession) -> bool:
    found = await db.execute(
        text("SELECT 1 FROM iam_migrations WHERE name = :n"), {"n": MIGRATION_NAME}
    )
    return found.first() is not None


@dataclass
class _RoleRows:
    """Nexus's own record of who held what: the rows the move reads."""

    orgs: list[Any]
    workspaces: list[Any]
    org_members: list[Any]
    ws_members: list[Any]
    admins: list[Any]

    def entries(
        self,
        org_scope: Callable[[str], str],
        workspace_scope: Callable[[str | None, str], str],
    ) -> list[tuple[str, str, str]]:
        """``(user id, role, scope)`` of every membership, named by the two
        functions: the owner fallbacks first, an explicit membership row of the
        same user winning over it (it is how ``get_workspace_role`` read them)."""
        ws_org = {str(row[0]): row[1] for row in self.workspaces}
        entries: list[tuple[str, str, str]] = []
        for org_id, owner_id in self.orgs:
            if owner_id:
                entries.append((str(owner_id), "owner", org_scope(str(org_id))))
        for workspace_id, org_id, owner_id in self.workspaces:
            if owner_id:
                entries.append(
                    (str(owner_id), "owner", workspace_scope(_org(org_id), str(workspace_id)))
                )
        explicit: list[tuple[str, str, str]] = []
        for org_id, user_id, role in self.org_members:
            explicit.append((str(user_id), _role(role), org_scope(str(org_id))))
        for workspace_id, user_id, role in self.ws_members:
            explicit.append(
                (
                    str(user_id),
                    _role(role),
                    workspace_scope(_org(ws_org.get(str(workspace_id))), str(workspace_id)),
                )
            )
        # Where a user has both, the explicit row is what they hold today.
        explicit_keys = {(u, scope) for u, _, scope in explicit}
        return [e for e in entries if (e[0], e[2]) not in explicit_keys] + explicit


async def _read_role_rows(db: AsyncSession) -> _RoleRows:
    return _RoleRows(
        orgs=list((await db.execute(text("SELECT id, owner_id FROM organizations"))).all()),
        workspaces=list(
            (await db.execute(text("SELECT id, organization_id, owner_id FROM workspaces"))).all()
        ),
        org_members=list(
            (
                await db.execute(
                    text("SELECT organization_id, user_id, role FROM organization_members")
                )
            ).all()
        ),
        ws_members=list(
            (
                await db.execute(text("SELECT workspace_id, user_id, role FROM workspace_members"))
            ).all()
        ),
        admins=list(
            (
                await db.execute(text("SELECT id FROM users WHERE is_superadmin = :t"), {"t": True})
            ).all()
        ),
    )


async def _record(db: AsyncSession, report: MigrationReport, **extra: Any) -> None:
    await db.execute(
        text("INSERT INTO iam_migrations (name, applied_at, report) VALUES (:n, :at, :r)"),
        {
            "n": MIGRATION_NAME,
            "at": datetime.now(UTC).replace(tzinfo=None),
            "r": json.dumps({**report.__dict__, **extra}),
        },
    )
    await db.commit()


async def migrate_role_data(db: AsyncSession, *, apply: bool = True) -> MigrationReport:
    """Move memberships, owners and superadmin flags into IAM, once.

    Rows already held in IAM win (a role changed through the new API is never
    undone by an old row). Returns what was done; ``apply=False`` reports
    without changing anything.
    """
    if await _recorded(db):
        return MigrationReport(applied=False, notes=["already applied"])

    rows = await _read_role_rows(db)
    entries = rows.entries(org_container, workspace_container)

    report = MigrationReport(
        applied=apply,
        orgs=len(rows.orgs),
        workspaces=len(rows.workspaces),
        platform_admins=len(rows.admins),
    )
    if not apply:
        report.notes.append(f"would grant {len(entries)} roles")
        return report

    def admins_of_platform(iam: Any) -> None:
        with as_service_account("api"):
            for (user_id,) in rows.admins:
                principal = MEMBERSHIPS._principal_id(iam, str(user_id))
                iam.attach_policy(roles.PLATFORM_ADMIN, principal)

    for org_id, _ in rows.orgs:
        await MEMBERSHIPS.register_org(str(org_id))
    for workspace_id, org_id, _ in rows.workspaces:
        await MEMBERSHIPS.register_workspace(_org(org_id), str(workspace_id))
    await run_in_threadpool(lambda: admins_of_platform(runtime.iam()))
    report.granted, report.kept = await MEMBERSHIPS.seed(entries, replace=False)
    await _record(db, report)
    logger.info(f"Nexus role data moved into IAM: {report}")
    return report


async def migrate_role_data_before_names(db: AsyncSession) -> MigrationReport:
    """The move of the role data for an install from before IAM held any role:
    Nexus kept every membership, and its own login decided who used what.

    The moves before container paths (``feature_overrides``, ``role_features``,
    ``policy_tree``) read the roles IAM holds, in their grammar: the roles are
    attached there (``abi:<org>:-`` and ``abi:<org>:<ws>``, an organization's owner
    or admin org-wide too, ``abi:<org>:*``, as Nexus mirrored them), as ``api`` for
    no user, the only account IAM takes that grammar from. No container is
    registered: the move of the names does it, and rewrites these. The superadmin
    flags become ``builtin.platform_admin``. A role IAM already holds at a scope
    wins. Recorded as ``MIGRATION_NAME`` with ``before_iam``, so
    ``migrate_role_data`` finds it done, and the moves before container paths give
    these people what the login of then gave them (``moved_from_before_iam``).
    """
    if await _recorded(db):
        return MigrationReport(applied=False, notes=["already applied"])

    rows = await _read_role_rows(db)
    entries = rows.entries(legacy_names.org_scope, legacy_names.workspace_scope)
    report = MigrationReport(
        applied=True,
        orgs=len(rows.orgs),
        workspaces=len(rows.workspaces),
        platform_admins=len(rows.admins),
    )

    def work(iam: Any) -> tuple[int, int]:
        granted = kept = 0
        with as_service_account("api"):
            for (user_id,) in rows.admins:
                iam.attach_policy(
                    roles.PLATFORM_ADMIN, MEMBERSHIPS._principal_id(iam, str(user_id))
                )
            for user_id, role, scope in entries:
                principal = MEMBERSHIPS._principal_id(iam, user_id)
                held = {
                    a.policy_id
                    for a in iam.list_attachments(principal_id=principal)
                    if a.scope == scope and a.policy_id in roles.ROLES
                }
                if held:
                    kept += 1
                else:
                    iam.attach_policy(f"builtin.{role}", principal, scope)
                    granted += 1
                if scope.endswith(":-") and role in ORG_WIDE_ROLES:
                    wide = f"{scope[: -len('-')]}*"
                    if not any(
                        a.policy_id == f"builtin.{role}" and a.scope == wide
                        for a in iam.list_attachments(principal_id=principal)
                    ):
                        iam.attach_policy(f"builtin.{role}", principal, wide)
        return granted, kept

    report.granted, report.kept = await run_in_threadpool(lambda: work(runtime.iam()))
    await _record(db, report, **{BEFORE_IAM: True})
    logger.info(f"Nexus role data of an install from before IAM moved into IAM: {report}")
    return report


async def moved_from_before_iam(db: AsyncSession) -> bool:
    """Whether the role data came from an install from before IAM held any role
    (``migrate_role_data_before_names``): its people used what the login of then
    gave them, which the moves before container paths keep."""
    row = (
        await db.execute(
            text("SELECT report FROM iam_migrations WHERE name = :n"), {"n": MIGRATION_NAME}
        )
    ).first()
    if row is None or not row[0]:
        return False
    try:
        report = json.loads(row[0])
    except (TypeError, ValueError):
        return False
    return isinstance(report, dict) and report.get(BEFORE_IAM) is True


def _org(raw: Any) -> str | None:
    return str(raw) if raw else None


def _role(raw: Any) -> str:
    return str(raw) if str(raw) in ROLE_NAMES else "member"


__all__ = [
    "MEMBERSHIPS",
    "Memberships",
    "MigrationReport",
    "migrate_role_data",
    "migrate_role_data_before_names",
    "moved_from_before_iam",
    "register_catalog",
]
