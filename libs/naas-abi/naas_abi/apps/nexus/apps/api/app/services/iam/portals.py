"""Portals of a workspace (#2047, ADR ``20261217_external_viewer_level``): what a client's
External viewers use there, one agent and one app.

A portal is a group the workspace owns, "<W> portal <name>", holding two policies, both
attached at W (not at ``${my workspaces}``):

| Policy | Owner | What |
|---|---|---|
| "Portal access" | the platform (``levels``) | see W, one's own conversations, Workspace Files read |
| "<W> portal <name>" | W | ``module:UseAgent`` on its agent, ``module:OpenApp`` on its app |

The level (External viewer) gives the features, within W's offer; the portal the
actions. Its agent and app must be in W's offer ("<W> access"): a portal adds no module
to a workspace. Checked when the portal is made, and when used (``Authz.decide_scope``,
``scope_allowed_in_any``): the portal's policy is outside W's bound. A person is put in
a portal as a capability seat of W (``Memberships.take_seat``, audited with who asked),
and in W's membership group at the External viewer level when they have no level yet;
a Viewer or a Member is refused (``PortalLevelConflict``): a level applies in every
workspace, so theirs would apply in W.

Written as ``api`` once the route authorized its caller; idempotent: found by owner
and name.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from naas_abi.apps.nexus.apps.api.app.services.iam import runtime
from naas_abi.apps.nexus.apps.api.app.services.iam.container_defaults import CONTAINER_DEFAULTS
from naas_abi.apps.nexus.apps.api.app.services.iam.group_descriptions import PORTAL
from naas_abi.apps.nexus.apps.api.app.services.iam.levels import EXTERNAL_VIEWER, LEVELS
from naas_abi.apps.nexus.apps.api.app.services.iam.workspace_offer import (
    item_pattern,
    offer_of,
)
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam import module_scopes
from naas_abi_core.services.iam.IAMPorts import (
    IAMNotFoundError,
    PermissionDeniedError,
    ResourceNotFoundError,
)
from naas_abi_core.services.iam.policy import POLICY_VERSION
from starlette.concurrency import run_in_threadpool

MARK = " portal "
# The sids of a portal's own statements (its agent, its app).
AGENT_SID = "PortalAgent"
APP_SID = "PortalApp"
POLICY_DESCRIPTION = (
    "What the people of one of the workspace's portals use there: its agent and its app."
)


class PortalError(ValueError):
    """A portal that cannot be: a name, an agent or an app the workspace does not offer."""


class PortalLevelConflict(PortalError):
    """A person whose level is above External viewer: a level applies in every workspace
    one belongs to, so putting a Viewer or a Member in W's portal would give them that
    level in W (every agent, the datasets, the graph, the members), not the portal."""

    def __init__(self, user_id: str, level: str) -> None:
        self.user_id = user_id
        self.level = level
        super().__init__(
            f"This person is a {level.replace('_', ' ').capitalize()}: only an External "
            "viewer, or someone with no level yet (who becomes one), joins a portal. A "
            "level applies in every workspace, so they would hold theirs in this one."
        )


class PortalAdminConflict(PortalLevelConflict):
    """Someone who administers the platform, an organization or a workspace, with no
    level: made External viewer by a workspace's admin, they would be held to a portal
    that only their organization's admin could undo."""

    def __init__(self, user_id: str) -> None:
        self.user_id = user_id
        self.level = "admin"
        PortalError.__init__(
            self,
            "This person is an admin (of the platform, an organization or a workspace): "
            "only an External viewer, or someone with no level and no admin role, joins a "
            "portal.",
        )


@dataclass(frozen=True)
class Portal:
    workspace_id: str
    container: str
    name: str
    group_id: str
    policy_id: str
    agent: tuple[str, str] | None
    app: tuple[str, str] | None


def portal_group_name(label: str, name: str) -> str:
    """ "<W> portal <name>"."""
    return f"{label}{MARK}{name}"


def _item(ref: str | None) -> tuple[str, str] | None:
    """``<module>/<name>`` (an agent's or an app's scope id) as (module, name)."""
    if not ref:
        return None
    module, _, name = ref.strip().strip("/").rpartition("/")
    if not module or not name or name == "*":
        raise PortalError(f"{ref!r} is not <module>/<name>")
    return module, name


def portal_document(agent: tuple[str, str], app: tuple[str, str] | None) -> dict[str, Any]:
    """The portal's own allow-list: its agent, its app (each a module scope's item)."""
    statements = [
        {
            "sid": AGENT_SID,
            "effect": "Allow",
            "actions": [f"{module_scopes.SERVICE}:{module_scopes.USE_ACTION[module_scopes.AGENT]}"],
            "resources": [item_pattern("agents", *agent)],
        }
    ]
    if app is not None:
        statements.append(
            {
                "sid": APP_SID,
                "effect": "Allow",
                "actions": [
                    f"{module_scopes.SERVICE}:{module_scopes.USE_ACTION[module_scopes.APP]}"
                ],
                "resources": [item_pattern("apps", *app)],
            }
        )
    return {"version": POLICY_VERSION, "statements": statements}


def _items_of(document: Any) -> tuple[tuple[str, str] | None, tuple[str, str] | None]:
    """The agent and the app a portal's document names."""
    found: dict[str, tuple[str, str]] = {}
    for statement in getattr(document, "statements", None) or document.get("statements", []):
        sid = getattr(statement, "sid", None) or (
            statement.get("sid") if isinstance(statement, dict) else None
        )
        resources = getattr(statement, "resources", None) or (
            statement.get("resources", []) if isinstance(statement, dict) else []
        )
        for resource in resources:
            parts = str(resource).split(":", 1)[-1].split("/")
            if len(parts) >= 3:
                found[str(sid)] = (parts[1], parts[2])
    return found.get(AGENT_SID), found.get(APP_SID)


def _pages(listing: Any, **kwargs: Any) -> list[Any]:
    found: list[Any] = []
    after: str | None = None
    while True:
        page = listing(limit=500, after=after, **kwargs)
        found += list(page.items)
        after = page.next_after
        if not after:
            return found


def _label(iam: Any, members_group_id: str) -> str:
    """W's label, as its membership group "<W> workspace" names it."""
    return str(iam.get_group(members_group_id).name).removesuffix(" workspace")


def _attach(iam: Any, policy_id: str, group_id: str, scope: str) -> None:
    held = iam.list_attachments(principal_id=group_id)
    if not any((a.policy_id, a.scope) == (policy_id, scope) for a in held):
        iam.attach_policy(policy_id, group_id, scope)


def ensure_portal(
    iam: Any,
    workspace_id: str,
    container: str,
    *,
    members_group_id: str,
    access_policy_id: str | None,
    name: str,
    agent: tuple[str, str],
    app: tuple[str, str] | None,
) -> Portal:
    """The portal ``name`` of W (made, or its agent and app set when it exists). As
    ``api``. ``PortalError`` for an agent or an app W does not offer."""
    name = " ".join(name.split())
    if not name:
        raise PortalError("A portal needs a name")
    if access_policy_id is not None:
        offer = offer_of(iam.get_policy(access_policy_id).document)
        if not offer.offers("agents", *agent):
            raise PortalError(f"The workspace does not offer the agent {'/'.join(agent)}")
        if app is not None and not offer.offers("apps", *app):
            raise PortalError(f"The workspace does not offer the app {'/'.join(app)}")
    levels = LEVELS.get(iam)
    full = portal_group_name(_label(iam, members_group_id), name)
    document = portal_document(agent, app)
    group_id = next(
        (
            str(g.id)
            for g in _pages(iam.list_groups, scope=container)
            if g.owner_scope == container and g.name == full and g.status != "deleted"
        ),
        None,
    ) or str(iam.create_group(full, scope=container, description=PORTAL).id)
    policy = next(
        (
            p
            for p in _pages(iam.list_policies, scope=container)
            if (p.owner_scope, p.name) == (container, full)
        ),
        None,
    )
    if policy is None:
        policy_id = str(
            iam.create_policy(full, document, description=POLICY_DESCRIPTION, scope=container).id
        )
    else:
        policy_id = str(policy.id)
        if _items_of(policy.document) != (agent, app):
            iam.update_policy(policy_id, expected_revision=policy.revision, document=document)
    _attach(iam, levels.portal_access, group_id, container)
    _attach(iam, policy_id, group_id, container)
    return Portal(workspace_id, container, name, group_id, policy_id, agent, app)


def portals_of(iam: Any, workspace_id: str, container: str, members_group_id: str) -> list[Portal]:
    """W's portals: the groups it owns holding "Portal access" at W, by name. As ``api``."""
    levels = LEVELS.get(iam)
    prefix = portal_group_name(_label(iam, members_group_id), "")
    found: list[Portal] = []
    for group in _pages(iam.list_groups, scope=container):
        if group.owner_scope != container or group.status == "deleted":
            continue
        if not str(group.name).startswith(prefix):
            continue
        held = iam.list_attachments(principal_id=group.id)
        if not any((a.policy_id, a.scope) == (levels.portal_access, container) for a in held):
            continue
        own = next(
            (a.policy_id for a in held if a.policy_id != levels.portal_access),
            None,
        )
        agent, app = _items_of(iam.get_policy(own).document) if own else (None, None)
        found.append(
            Portal(
                workspace_id,
                container,
                str(group.name).removeprefix(prefix),
                str(group.id),
                str(own or ""),
                agent,
                app,
            )
        )
    return sorted(found, key=lambda p: p.name)


class Portals:
    """The portals of a workspace, as the routes use them: each call is authorized by
    the route first; IAM is written as ``api``, people's seats through
    ``Memberships`` (checked as ``by``, audited)."""

    async def _where(self, workspace_id: str) -> tuple[str, Any]:
        from naas_abi.apps.nexus.apps.api.app.services.iam.authz import AUTHZ

        container = await AUTHZ.container_of(workspace_id)
        record = await CONTAINER_DEFAULTS.grouped_record(container) if container else None
        if container is None or record is None or not record.members_group_id:
            raise PortalError(f"Workspace {workspace_id} has no groups to hold a portal")
        return container, record

    async def _run(self, work: Any) -> Any:
        def run() -> Any:
            with as_service_account("api"):
                return work(runtime.iam())

        return await run_in_threadpool(run)

    async def create(
        self, workspace_id: str, *, name: str, agent: str, app: str | None = None
    ) -> Portal:
        """Make (or set) the portal ``name`` of W: its agent (``<module>/<agent>``)
        and app (``<module>/<app>``), both of W's offer."""
        found_agent = _item(agent)
        if found_agent is None:
            raise PortalError("A portal needs an agent")
        found_app = _item(app)
        container, record = await self._where(workspace_id)
        return await self._run(
            lambda iam: ensure_portal(
                iam,
                workspace_id,
                container,
                members_group_id=str(record.members_group_id),
                access_policy_id=record.access_policy_id,
                name=name,
                agent=found_agent,
                app=found_app,
            )
        )

    async def list(self, workspace_id: str) -> list[Portal]:
        container, record = await self._where(workspace_id)
        return await self._run(
            lambda iam: portals_of(iam, workspace_id, container, str(record.members_group_id))
        )

    async def _portal(self, workspace_id: str, group_id: str) -> Portal:
        for portal in await self.list(workspace_id):
            if portal.group_id == group_id:
                return portal
        raise PortalError(f"{group_id} is not a portal of workspace {workspace_id}")

    async def add(self, workspace_id: str, group_id: str, user_id: str, *, by: Any) -> bool:
        """Put the person in the portal: in W at the External viewer level when they
        have no level yet, in W's membership group, then in the portal group. Each
        checked as ``by``, audited. True when they joined the portal.
        ``PortalLevelConflict`` for a Viewer or a Member: their level would apply in W."""
        from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import (
            CAPABILITY,
            MEMBERSHIP,
            MEMBERSHIPS,
            MembershipDenied,
            Seat,
        )

        portal = await self._portal(workspace_id, group_id)
        membership = Seat(portal.container, MEMBERSHIP)
        held = await MEMBERSHIPS.level_of(user_id)
        if held is not None and held != EXTERNAL_VIEWER:
            raise PortalLevelConflict(user_id, held)
        if held is None and await MEMBERSHIPS.holds_admin(user_id):
            raise PortalAdminConflict(user_id)
        level = None if held else EXTERNAL_VIEWER
        # W's membership and the level, as an invitation checks them; the portal group
        # as IAM checks its member change (as ``by``, held-checked).
        await MEMBERSHIPS.check_seats(user_id, [membership], level=level, by=by)
        leveled = joined = False
        try:
            if level is not None:
                await MEMBERSHIPS.set_level(user_id, level, by=by, where=[portal.container])
                leveled = True
            joined = await MEMBERSHIPS.take_seat(user_id, membership, by=by, level=None)
            try:
                return await MEMBERSHIPS.take_seat(
                    user_id, Seat(portal.container, CAPABILITY, portal.group_id), by=by, level=None
                )
            except (PermissionDeniedError, ResourceNotFoundError, IAMNotFoundError) as exc:
                raise MembershipDenied(str(exc)) from exc
        except BaseException:
            # One change: what this call made is taken back (as Nexus), the refusal kept.
            if joined:
                await MEMBERSHIPS.leave_seat(user_id, membership, by=None)
            if leveled:
                await MEMBERSHIPS.clear_level(user_id)
            raise

    async def remove(self, workspace_id: str, group_id: str, user_id: str, *, by: Any) -> bool:
        """Take the person out of the portal (they stay in W: ``RemoveWorkspaceMember``
        takes them out of it). Checked as ``by``, audited."""
        from naas_abi.apps.nexus.apps.api.app.services.iam.memberships import (
            CAPABILITY,
            MEMBERSHIPS,
            Seat,
        )

        portal = await self._portal(workspace_id, group_id)
        return await MEMBERSHIPS.leave_seat(
            user_id, Seat(portal.container, CAPABILITY, portal.group_id), by=by
        )


PORTALS = Portals()

__all__ = [
    "PORTALS",
    "Portal",
    "PortalAdminConflict",
    "PortalError",
    "PortalLevelConflict",
    "Portals",
    "ensure_portal",
    "portal_document",
    "portal_group_name",
    "portals_of",
]
