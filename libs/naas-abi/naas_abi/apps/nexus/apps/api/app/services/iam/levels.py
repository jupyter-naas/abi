"""Levels as groups (#1585; ADR ``docs/adr/20261120_access_levels_and_groups.md``),
decided per organization (#905: ``services/iam/AGENTS.md``, "Levels per organization").

**Where** someone works is a membership group ("<W> workspace", ``container_defaults``);
**what** they do there is a level, chosen **in each organization**:

| Group | Owner | Holds |
|---|---|---|
| "Viewers" (level) | each organization (a workspace in none: the workspace) | ``builtin.viewer`` and "Viewer access" at ``${my workspaces}`` |
| "Members" (level) | each organization (a workspace in none: the workspace) | ``builtin.member`` and "Member access" at ``${my workspaces}`` |
| "Viewer models" | the platform | the viewer model sets, unscoped: whoever is a Viewer somewhere and a Member nowhere |
| "Member models" | the platform | the member model sets, unscoped: whoever is a Member somewhere |
| "Workspace admins" | the platform | the admin model sets (every model), unscoped: whoever is in a "<W> admins" or "<O> admins" |
| "Platform admins" | the platform | ``builtin.platform_admin``, unscoped (``users.is_superadmin``) |

A level group owned by an organization reaches, through ``${my workspaces}``, only the
person's containers within that organization (core ``names.within_owner``), and only
the admins of the organization and of its workspaces may move someone in or out of it
(core IAM's level-group rule, confined to the group's owner). So an admin of one
organization never changes what a person may do in another. The models are the
platform's (a model is named at the platform, where no group of an organization is
attached): Nexus keeps "Member models" and "Viewer models" in step with the levels
(``Memberships._sync_admin_models``), as it keeps "Workspace admins".

"Organization view" (``GetOrganization``, ``ListOrganizations`` on ``${scope}``) is what
"<O> people" holds, at ``${my workspaces}`` and at O, its bound (``container_defaults``):
the organization is ``no_membership_roles``, so the level's built-in role gives nothing
there, and the bound keeps the level policies to that view.

A level is a pair. The built-in role is the level's actions: IAM generates it from the
catalogs by level (``list``/``read``, ``write``, ``admin``), keeps it in step with every
catalog change, and derives the platform companion of a role reached through
``${my workspaces}``. The generic level policy holds what no role does: the level's
features and the module scopes it may use (``${scope}/module:<type>/*``), never an
instance by name. At W, core IAM bounds it by what "<W> workspace" holds there, "<W>
access" (core "Bounds"): a Member uses W's offered agents and apps and the Member
features W offers, a Viewer W's offered apps. "Workspace admin access" (every feature,
agents, apps, workflows and pipelines) is held by "<W> admins" at ``${my workspaces}``
with ``builtin.admin`` (``container_defaults``), bounded the same way. Neither is
copied per workspace.

Everything here is written as ``api`` for no user: made on first need (``LEVELS.get``,
``LEVELS.of``) and at start (``bootstrap``, ``org_levels``), found again by owner,
marker, name and what it holds, and the level policies' documents kept as this module
writes them (a feature added to the deployment's catalog reaches the admins at the
next start). Before #905 the platform's "Members" and "Viewers" were the level groups
of every organization at once; the move ``org_levels_v1`` (``org_levels.py``) puts each
of their members in the level groups of their organizations, then keeps the platform's
two for the models only ("Member models", "Viewer models").
"""

from __future__ import annotations

import threading
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from naas_abi.apps.nexus.apps.api.app.core.feature_flags import KNOWN_FEATURE_KEYS
from naas_abi_core.engine.call_context import as_service_account
from naas_abi_core.services.iam import module_scopes, roles
from naas_abi_core.services.iam.IAMPorts import (
    IAMConflictError,
    IAMNotFoundError,
    ResourceNotFoundError,
)
from naas_abi_core.services.iam.names import (
    MY_CONTAINERS_SCOPE,
    PLATFORM,
    UNRESOLVED,
    as_container,
    top_container,
)
from naas_abi_core.services.iam.policy import POLICY_VERSION, PolicyDocument

VIEWER = "viewer"
MEMBER = "member"
LEVELS_ORDER = (MEMBER, VIEWER)  # the higher first

VIEWER_FEATURES: tuple[str, ...] = ("apps",)
MEMBER_FEATURES: tuple[str, ...] = (
    "apps",
    "chat",
    "files",
    "datasets",
    "graph",
    "maps",
    "ontology",
    "search",
    "tasks",
    "vectors",
)
ADMIN_FEATURES: tuple[str, ...] = KNOWN_FEATURE_KEYS

VIEWER_ACCESS = "Viewer access"
MEMBER_ACCESS = "Member access"
WORKSPACE_ADMIN_ACCESS = "Workspace admin access"
ORG_VIEW = "Organization view"

# The level groups of an organization (of a workspace in none), owned by it (#905).
VIEWERS = "Viewers"
MEMBERS = "Members"
# The platform's groups of the models of each level: "Viewers" and "Members" before
# #905, when they were the level groups of every organization at once.
VIEWER_MODELS = "Viewer models"
MEMBER_MODELS = "Member models"
PLATFORM_ADMINS = "Platform admins"

# The built-in role each level holds beside its policy.
WORKSPACE_ADMINS = "Workspace admins"
LEVEL_ROLE: dict[str, str] = {VIEWER: roles.VIEWER, MEMBER: roles.MEMBER}
ROLE_LEVEL: dict[str, str] = {role: level for level, role in LEVEL_ROLE.items()}

_KEPT = (
    " Nexus keeps it (#1585): it is written once for every workspace, and an edit is "
    "replaced at the next start."
)
# What each level policy's description says, around its features: the part before
# them finds the policy again whatever the deployment sets (``_policy``).
_DESCRIBED: dict[str, tuple[str, str]] = {
    VIEWER_ACCESS: (
        "What a Viewer uses where they are a member (with builtin.viewer), within what the "
        "workspace offers: ",
        " and its apps.",
    ),
    MEMBER_ACCESS: (
        "What a Member uses where they are a member (with builtin.member), within what the "
        "workspace offers: ",
        ", its agents and apps.",
    ),
    WORKSPACE_ADMIN_ACCESS: (
        "What a workspace admin uses in their workspace (with builtin.admin), within what it "
        "offers: ",
        ", its agents, apps, workflows and pipelines.",
    ),
    ORG_VIEW: (
        'What an organization\'s people do at it ("<O> people", and its bound there): ',
        "see it and list it, nothing it holds.",
    ),
}
# The level each configurable level policy is (``feature_flags.level_features``).
_CONFIGURED: dict[str, str] = {VIEWER_ACCESS: VIEWER, MEMBER_ACCESS: MEMBER}
_DEFAULT_FEATURES: dict[str, tuple[str, ...]] = {
    VIEWER_ACCESS: VIEWER_FEATURES,
    MEMBER_ACCESS: MEMBER_FEATURES,
    WORKSPACE_ADMIN_ACCESS: ADMIN_FEATURES,
}


def level_features(name: str) -> tuple[str, ...]:
    """The features the level policy ``name`` gives: the deployment's
    (``feature_flags.level_features``), else the default; every feature for a
    workspace admin."""
    level = _CONFIGURED.get(name)
    if level is not None:
        from naas_abi.apps.nexus.apps.api.app.core.workspace_catalog_seed import live_settings

        flags = getattr(live_settings(), "feature_flags", None)
        configured = getattr(flags, "level_features", None) or {}
        if level in configured:
            return tuple(configured[level])
    return _DEFAULT_FEATURES[name]


def description(name: str) -> str:
    """The description of the level policy ``name``, its features named."""
    before, after = _DESCRIBED[name]
    if name == ORG_VIEW:
        return before + after + _KEPT
    features = level_features(name)
    named = (
        "every feature"
        if name == WORKSPACE_ADMIN_ACCESS
        else ("the " + ", ".join(features) + " features" if features else "no feature")
    )
    return before + named + after + _KEPT


GROUP_DESCRIPTIONS: dict[str, str] = {
    VIEWERS: (
        "The Viewer level in this organization: builtin.viewer and Viewer access in each of "
        "one's workspaces of it."
    ),
    MEMBERS: (
        "The Member level in this organization: builtin.member and Member access in each of "
        "one's workspaces of it."
    ),
    VIEWER_MODELS: "The models of a Viewer: whoever is a Viewer somewhere and a Member nowhere.",
    MEMBER_MODELS: "The models of a Member: whoever is a Member in some organization.",
    PLATFORM_ADMINS: "The platform admins (users.is_superadmin): builtin.platform_admin.",
    WORKSPACE_ADMINS: (
        "Everyone in a workspace's or an organization's admins group: every model. Nexus "
        "keeps its members in step with those groups."
    ),
}


def features_statement(features: Sequence[str]) -> dict[str, Any]:
    return {
        "sid": "Features",
        "effect": "Allow",
        "actions": ["nexus:UseFeature"],
        "resources": [f"${{scope}}/nexus:feature/{key}" for key in features],
    }


# The module scopes each level uses (``${scope}/module:<type>/*``), within its
# workspace's offer.
LEVEL_INSTANCES: dict[str, tuple[str, ...]] = {
    VIEWER_ACCESS: (module_scopes.APP,),
    MEMBER_ACCESS: (module_scopes.AGENT, module_scopes.APP),
    # A workspace admin runs what the workspace offers and reads every run of it
    # (Orchestrations: a schedule's runs too).
    WORKSPACE_ADMIN_ACCESS: (
        module_scopes.AGENT,
        module_scopes.APP,
        module_scopes.WORKFLOW,
        module_scopes.PIPELINE,
        module_scopes.JOB,
    ),
}


def instances_statement(types: Sequence[str]) -> dict[str, Any]:
    service = module_scopes.SERVICE
    actions = [f"{service}:{module_scopes.USE_ACTION[t]}" for t in types]
    actions += [
        f"{service}:{module_scopes.RUNS_ACTION[t]}" for t in types if t in module_scopes.RUNS_ACTION
    ]
    actions += [
        f"{service}:{module_scopes.ALL_RUNS_ACTION[t]}"
        for t in types
        if t in module_scopes.ALL_RUNS_ACTION
    ]
    return {
        "sid": "Instances",
        "effect": "Allow",
        "actions": actions,
        "resources": [f"${{scope}}/{service}:{t}/*" for t in types],
    }


def search_sources_statement() -> dict[str, Any]:
    """Every search source, by type, for a level that searches: the workspace's
    offer names which (``OfferSearchSources``)."""
    return {
        "sid": "SearchSources",
        "effect": "Allow",
        "actions": ["nexus:UseSearchSource"],
        "resources": ["${scope}/nexus:search_source/*"],
    }


def models_statement() -> dict[str, Any]:
    """Every chat model, by type, for a level that chats: the workspace's offer names
    which (``OfferModels``; ``*`` every one), the person's model set which of those
    they may use (``model_sets``)."""
    return {
        "sid": "Models",
        "effect": "Allow",
        "actions": ["nexus:UseModel"],
        "resources": ["${scope}/nexus:model/*"],
    }


def ontologies_statement() -> dict[str, Any]:
    """Every ontology file, by type, for a level that reads ontologies: the workspace's
    offer names which (``OfferOntologies``)."""
    return {
        "sid": "Ontologies",
        "effect": "Allow",
        "actions": ["nexus:UseOntology"],
        "resources": ["${scope}/nexus:ontology_file/*"],
    }


def org_view_statement() -> dict[str, Any]:
    """What "Organization view" allows: seeing the organization, and listing it."""
    return {
        "sid": "Organization",
        "effect": "Allow",
        "actions": ["nexus:GetOrganization", "nexus:ListOrganizations"],
        "resources": ["${scope}"],
    }


def viewer_my_files() -> bool:
    """Whether a Viewer reads their My Files: the deployment's
    ``feature_flags.viewer_my_files`` (on by default)."""
    from naas_abi.apps.nexus.apps.api.app.core.workspace_catalog_seed import live_settings

    flags = getattr(live_settings(), "feature_flags", None)
    return bool(getattr(flags, "viewer_my_files", True))


# What a Viewer reads of their own files through the platform companion of their role
# (``catalog.files.PLATFORM_ACCESS``): My Files and their platform storage.
MY_FILES_READ = (
    "nexus:ListMyFiles",
    "nexus:GetMyFile",
    "nexus:ListUserStorage",
    "nexus:GetUserStorage",
)


def no_my_files_statement() -> dict[str, Any]:
    """A Deny of My Files, for "Viewer access" on a deployment that keeps it from
    Viewers (``viewer_my_files`` off). A Deny may name what lies outside its scope."""
    from naas_abi.apps.nexus.apps.api.app.services.iam.names import nexus_resource

    return {
        "sid": "NoMyFiles",
        "effect": "Deny",
        "actions": list(MY_FILES_READ),
        "resources": [
            nexus_resource(type_name, id=("-",)).rsplit("/", 1)[0] + "/*"
            for type_name in ("my_file", "user_storage")
        ],
    }


def level_document(name: str) -> PolicyDocument:
    """The document of a generic level policy (``VIEWER_ACCESS``, ``MEMBER_ACCESS``,
    ``WORKSPACE_ADMIN_ACCESS``): its features, the module scopes it uses and the
    search sources, every one of a type (the workspace's bound names which). The
    actions of the level are the built-in role's, held beside it. "Viewer access"
    denies My Files when the deployment keeps it from Viewers. "Organization view"
    (``ORG_VIEW``): the organization's view only."""
    if name == ORG_VIEW:
        return PolicyDocument.from_dict(
            {"version": POLICY_VERSION, "statements": [org_view_statement()]}
        )
    statements = [
        features_statement(level_features(name)),
        instances_statement(LEVEL_INSTANCES[name]),
    ]
    if "search" in level_features(name):
        statements.append(search_sources_statement())
    if "ontology" in level_features(name):
        statements.append(ontologies_statement())
    if "chat" in level_features(name):
        statements.append(models_statement())
    if name == VIEWER_ACCESS and not viewer_my_files():
        statements.append(no_my_files_statement())
    return PolicyDocument.from_dict({"version": POLICY_VERSION, "statements": statements})


@dataclass(frozen=True)
class Levels:
    """The platform's groups and generic level policies, by id. ``viewers`` and
    ``members`` are the platform's groups of before #905: the level groups of every
    organization at once until the move ``org_levels_v1``, then the models of each
    level ("Viewer models", "Member models"). A level is an organization's
    (``TopLevels``, ``LEVELS.of``)."""

    viewers: str
    members: str
    platform_admins: str
    workspace_admins: str
    viewer_access: str
    member_access: str
    workspace_admin_access: str
    org_view: str

    def group_of(self, level: str) -> str:
        return {VIEWER: self.viewers, MEMBER: self.members}[level]

    def level_of_group(self, group_id: str) -> str | None:
        return {self.viewers: VIEWER, self.members: MEMBER}.get(group_id)

    @property
    def level_groups(self) -> tuple[str, str]:
        return (self.members, self.viewers)


@dataclass(frozen=True)
class TopLevels:
    """The level groups of one top container (an organization, or a workspace in no
    organization), owned by it: "Viewers" and "Members"."""

    top: str
    viewers: str
    members: str

    def group_of(self, level: str) -> str:
        return {VIEWER: self.viewers, MEMBER: self.members}[level]

    def level_of_group(self, group_id: str) -> str | None:
        return {self.viewers: VIEWER, self.members: MEMBER}.get(group_id)

    @property
    def level_groups(self) -> tuple[str, str]:
        return (self.members, self.viewers)


def top_of(container: str | None) -> str | None:
    """The container whose levels apply in ``container``: its organization (an
    organization itself), or a workspace in no organization itself. None for the
    platform or a name that is not a container's."""
    found = as_container(container)
    if found in (PLATFORM, UNRESOLVED):
        return None
    return top_container(found)


def _pages(listing: Any, **kwargs: Any) -> list[Any]:
    found: list[Any] = []
    after: str | None = None
    while True:
        page = listing(limit=500, after=after, **kwargs)
        found += list(page.items)
        after = page.next_after
        if not after:
            return found


def _policy(iam: Any, name: str, *, make: bool = True) -> str | None:
    """The platform's level policy ``name``: found by owner, name and the start of
    its description, else made (``make``); its document and description rewritten
    when they are not this deployment's (``level_features``)."""
    wanted = level_document(name)
    described = description(name)
    for policy in _pages(iam.list_policies):
        if (policy.owner_scope, policy.name) == (PLATFORM, name) and str(
            policy.description or ""
        ).startswith(_DESCRIBED[name][0]):
            if make and (
                policy.document.to_dict() != wanted.to_dict() or policy.description != described
            ):
                iam.update_policy(
                    policy.id,
                    expected_revision=policy.revision,
                    document=wanted,
                    description=described,
                )
            return str(policy.id)
    return str(iam.create_policy(name, wanted, description=described).id) if make else None


def _group(iam: Any, name: str, *, level: bool, make: bool = True) -> str | None:
    """The platform's group ``name`` (a level group when ``level``): found, else made
    (``make``)."""
    for group in _pages(iam.list_groups):
        if (
            group.owner_scope == PLATFORM
            and group.name == name
            and group.status != "deleted"
            and bool(getattr(group, "level_group", False)) == level
        ):
            return str(group.id)
    if not make:
        return None
    from naas_abi.apps.nexus.apps.api.app.services.iam.group_descriptions import described

    return str(
        iam.create_group(
            name, level=level, description=described(name, owner=PLATFORM, level=level)
        ).id
    )


# The platform's groups of each level's models, by their name since #905 and before.
_MODEL_GROUP_NAMES: dict[str, tuple[str, str]] = {
    VIEWER: (VIEWER_MODELS, VIEWERS),
    MEMBER: (MEMBER_MODELS, MEMBERS),
}


def _model_group(iam: Any, level: str, *, make: bool = True) -> Any | None:
    """The platform's group of ``level``'s models: "Member models" (or "Viewer
    models"), else the platform's "Members" (or "Viewers") of before #905, marked or
    not; the oldest when several. Made when none (``make``) as before #905, a level
    group with its level held at ``${my workspaces}`` (``ensure_levels``): the access
    move of an older install (``access_model_v1``) puts people there, and the move
    ``org_levels_v1`` turns it into the models' group at the same start."""
    names = _MODEL_GROUP_NAMES[level]
    found = sorted(
        (
            g
            for g in _pages(iam.list_groups)
            if g.owner_scope == PLATFORM and g.name in names and g.status != "deleted"
        ),
        key=lambda g: (names.index(g.name), str(g.id)),
    )
    if found:
        return found[0]
    if not make:
        return None
    return iam.create_group(names[1], level=True)


def find_levels(iam: Any) -> Levels | None:
    """The levels as they are, made by no one: None until a start (or a change of
    memberships) made them. What a read uses, which writes nothing. As ``api``."""
    with as_service_account("api"):
        viewers = _model_group(iam, VIEWER, make=False)
        members = _model_group(iam, MEMBER, make=False)
        found = (
            str(viewers.id) if viewers is not None else None,
            str(members.id) if members is not None else None,
            _group(iam, PLATFORM_ADMINS, level=False, make=False),
            _group(iam, WORKSPACE_ADMINS, level=False, make=False),
            _policy(iam, VIEWER_ACCESS, make=False),
            _policy(iam, MEMBER_ACCESS, make=False),
            _policy(iam, WORKSPACE_ADMIN_ACCESS, make=False),
            _policy(iam, ORG_VIEW, make=False),
        )
    if any(item is None for item in found):
        return None
    return Levels(*(str(item) for item in found))


def _hold(iam: Any, policy_id: str, group_id: str, scope: str | None) -> None:
    if not any(
        (a.policy_id, a.scope) == (policy_id, scope)
        for a in iam.list_attachments(principal_id=group_id)
    ):
        iam.attach_policy(policy_id, group_id, scope)


def ensure_levels(iam: Any) -> Levels:
    """Find or make the platform's groups ("Member models", "Viewer models",
    "Workspace admins", "Platform admins") and the level policies, and what they hold
    (the model sets of ``model_sets``, unscoped: their names are the platform's).
    A platform "Members" or "Viewers" still marked as a level group (before the move
    ``org_levels_v1``) keeps its level at ``${my workspaces}``, as before #905; once
    moved it holds the models only. Idempotent. As ``api`` for no user (IAM's
    thread)."""
    from naas_abi.apps.nexus.apps.api.app.services.iam.model_sets import (
        level_model_policy_ids,
    )

    with as_service_account("api"):
        viewers = _model_group(iam, VIEWER)
        members = _model_group(iam, MEMBER)
        levels = Levels(
            viewers=str(viewers.id),
            members=str(members.id),
            platform_admins=str(_group(iam, PLATFORM_ADMINS, level=False)),
            workspace_admins=str(_group(iam, WORKSPACE_ADMINS, level=False)),
            viewer_access=str(_policy(iam, VIEWER_ACCESS)),
            member_access=str(_policy(iam, MEMBER_ACCESS)),
            workspace_admin_access=str(_policy(iam, WORKSPACE_ADMIN_ACCESS)),
            org_view=str(_policy(iam, ORG_VIEW)),
        )
        for group, role, policy in (
            (viewers, roles.VIEWER, levels.viewer_access),
            (members, roles.MEMBER, levels.member_access),
        ):
            if getattr(group, "level_group", False):  # not moved yet (``org_levels``)
                _hold(iam, role, str(group.id), MY_CONTAINERS_SCOPE)
                _hold(iam, policy, str(group.id), MY_CONTAINERS_SCOPE)
        for group_id, level in (
            (levels.viewers, "viewer"),
            (levels.members, "member"),
            (levels.workspace_admins, "admin"),
        ):
            for model_policy in level_model_policy_ids(iam, level):  # type: ignore[arg-type]
                _hold(iam, model_policy, group_id, None)
        _hold(iam, roles.PLATFORM_ADMIN, levels.platform_admins, None)
        if not models_moved(iam, levels) and _unused(iam, levels):
            # Nobody relies on them as levels yet (a new install, a test's world):
            # the models' groups at once, moving no one (#905).
            convert_platform_groups(iam, levels)
    return levels


_ROLES_OF_BEFORE = (roles.OWNER, roles.ADMIN, roles.MEMBER, roles.VIEWER)


def _unused(iam: Any, levels: Levels) -> bool:
    """Whether the platform's level groups of before #905 hold nobody, and nobody
    holds a role of before attached to them (whom the access move of an older
    install, ``access_model_v1``, would put there). As ``api``."""
    with as_service_account("api"):
        if iam.list_group_members(levels.viewers) or iam.list_group_members(levels.members):
            return False
        return not any(
            a.principal_id.startswith("usr_") and a.scope and a.scope != MY_CONTAINERS_SCOPE
            for role in _ROLES_OF_BEFORE
            for a in iam.list_attachments(policy_id=role)
        )


@dataclass
class Conversion:
    """What ``convert_platform_groups`` did: ``(principal, top container, level)``
    joined, the people of the platform's groups who belong to no organization (their
    level of before reached nothing), the groups made the models', and ``accounts``:
    ``(service account, level)`` whose level is now attached to them (a service account
    joins no organization's group)."""

    joined: list[tuple[str, str, str]]
    nowhere: list[str]
    converted: list[str]
    accounts: list[tuple[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "joined": [list(j) for j in self.joined],
            "nowhere": list(self.nowhere),
            "converted": list(self.converted),
            "accounts": [list(a) for a in self.accounts],
        }


def convert_platform_groups(iam: Any, levels: Levels) -> Conversion:
    """The move of #905 (``org_levels_v1``), in IAM's thread: each person of the
    platform's "Members" (or "Viewers") still marked as a level group joins the
    "Members" (or "Viewers") of each organization they belong to (of each workspace
    in no organization they are a member of), unless they have a level there already
    (one given since, which stays); a Member of before is not a Viewer anywhere. A
    service account, which joins no organization's group, holds its level's role and
    policy at ``${my workspaces}`` itself, as it held them through the group. Then
    the platform's two hold the models only: their level at ``${my workspaces}``
    detached, the level marker cleared, renamed "Member models" and "Viewer models".
    Nobody's decisions change: the level reached their membership containers, each
    within one organization, and still does, through that organization's group; the
    models are held as before. A group already moved is left. Idempotent. As ``api``
    for no user."""
    done = Conversion([], [], [])
    with as_service_account("api"):
        marked = {
            level: group_id
            for level, group_id in ((MEMBER, levels.members), (VIEWER, levels.viewers))
            if getattr(iam.get_group(group_id), "level_group", False)
        }
        members_of = {level: list(iam.list_group_members(g)) for level, g in marked.items()}
        members = set(members_of.get(MEMBER, ()))
        tops: dict[str, TopLevels] = {}
        for level in (MEMBER, VIEWER):
            for principal_id in members_of.get(level, ()):
                if level == VIEWER and principal_id in members:
                    continue  # the higher wins, as it did
                if not principal_id.startswith("usr_"):
                    # A service account: what the group gave it, attached to it.
                    role = roles.MEMBER if level == MEMBER else roles.VIEWER
                    policy = levels.member_access if level == MEMBER else levels.viewer_access
                    for held in (role, policy):
                        _hold(iam, held, principal_id, MY_CONTAINERS_SCOPE)
                    done.accounts.append((principal_id, level))
                    continue
                where = sorted(
                    {
                        top
                        for m in iam.list_memberships(principal_id)
                        if (top := top_of(m.container)) is not None
                    }
                )
                if not where:
                    done.nowhere.append(principal_id)
                    continue
                mine = {str(g.id) for g in iam.list_principal_groups(principal_id)}
                for top in where:
                    if top not in tops:
                        tops[top] = ensure_top_levels(iam, top, levels)
                    groups = tops[top]
                    if groups.members in mine or groups.viewers in mine:
                        continue  # a level given in the organization since
                    iam.add_group_member(groups.group_of(level), principal_id)
                    done.joined.append((principal_id, top, level))
        for level, group_id in marked.items():
            role = roles.MEMBER if level == MEMBER else roles.VIEWER
            policy = levels.member_access if level == MEMBER else levels.viewer_access
            for held in (role, policy):
                if any(
                    (a.policy_id, a.scope) == (held, MY_CONTAINERS_SCOPE)
                    for a in iam.list_attachments(principal_id=group_id)
                ):
                    iam.detach_policy(held, group_id, MY_CONTAINERS_SCOPE)
            iam.mark_group(group_id, level=False)
            iam.update_group(group_id, name=_MODEL_GROUP_NAMES[level][0])
            done.converted.append(group_id)
    return done


def models_moved(iam: Any, levels: Levels) -> bool:
    """Whether the platform's groups of before #905 hold the models only (the move
    ``org_levels_v1`` made): no longer level groups. As ``api``."""
    with as_service_account("api"):
        return not any(
            getattr(iam.get_group(group_id), "level_group", False)
            for group_id in (levels.viewers, levels.members)
        )


_LEVEL_OF_ROLE = {roles.VIEWER: VIEWER, roles.MEMBER: MEMBER}


def level_group_level(iam: Any, group: Any) -> str | None:
    """The level a group of an organization (or of a workspace in none) gives: a
    level group it owns holding ``builtin.member`` (or ``builtin.viewer``) at
    ``${my workspaces}``. None for any other group. As ``api``."""
    if (
        not getattr(group, "level_group", False)
        or group.owner_scope == PLATFORM
        or group.status == "deleted"
        or top_of(group.owner_scope) != group.owner_scope
    ):
        return None
    with as_service_account("api"):
        held = iam.list_attachments(principal_id=group.id)
    found = {
        _LEVEL_OF_ROLE[a.policy_id]
        for a in held
        if a.policy_id in _LEVEL_OF_ROLE and a.scope == MY_CONTAINERS_SCOPE
    }
    return MEMBER if MEMBER in found else (VIEWER if found else None)


_NAMED_LEVEL = {MEMBERS: MEMBER, VIEWERS: VIEWER}


def _top_level_groups(iam: Any, top: str) -> dict[str, list[str]]:
    """The level groups ``top`` owns, by the level each gives, oldest first (ids are
    ULIDs: every process sorts them alike). A level group is told by the role it holds
    at ``${my workspaces}``, else, before that is attached (another process made it a
    moment ago), by its name ("Members", "Viewers")."""
    found: dict[str, list[str]] = {VIEWER: [], MEMBER: []}
    with as_service_account("api"):
        groups = _pages(iam.list_groups, scope=top)
    for group in sorted(groups, key=lambda g: str(g.id)):
        if (
            group.owner_scope != top
            or group.status == "deleted"
            or not getattr(group, "level_group", False)
        ):
            continue
        level = level_group_level(iam, group) or _NAMED_LEVEL.get(str(group.name))
        if level is not None:
            found[level].append(str(group.id))
    return found


def find_top_levels(iam: Any, top: str) -> TopLevels | None:
    """The level groups of ``top`` as they are, made by no one: None until made. The
    oldest of each when several (``ensure_top_levels`` merges the others into it)."""
    found = _top_level_groups(iam, top)
    if not found[VIEWER] or not found[MEMBER]:
        return None
    return TopLevels(top, viewers=found[VIEWER][0], members=found[MEMBER][0])


def _hold_once(iam: Any, policy_id: str, group_id: str) -> None:
    """``policy_id`` attached to the group at ``${my workspaces}``, once: another
    process attaching it at the same time is no failure."""
    try:
        _hold(iam, policy_id, group_id, MY_CONTAINERS_SCOPE)
    except IAMConflictError:
        pass


def _merge_into(iam: Any, keep: str, extra: str) -> None:
    """The people of a duplicate level group join the oldest, and the duplicate goes
    (a process that made it a moment ago finds the oldest and uses it). A duplicate
    already gone is no failure."""
    try:
        members = list(iam.list_group_members(extra))
    except (IAMNotFoundError, ResourceNotFoundError):
        return
    held = set(iam.list_group_members(keep))
    for member in members:
        if member not in held:
            iam.add_group_member(keep, member)
    try:
        iam.delete_group(extra)
    except (IAMNotFoundError, ResourceNotFoundError):
        pass


def ensure_top_levels(iam: Any, top: str, levels: Levels) -> TopLevels:
    """Find or make the level groups of ``top`` (an organization, or a workspace in
    none: ``top_of``), owned by it and marked as level groups, each holding its
    built-in role and its level policy at ``${my workspaces}``. The oldest group of a
    level is the one: a group this call made is dropped when an older one shows up
    (two processes made them at once), and a duplicate of before is merged into the
    oldest, its people with it. Its attachments are made when missing (another process
    may not have made them yet). Idempotent. As ``api`` for no user (IAM's thread)."""
    if top_of(top) != top:
        raise ValueError(f"{top} is not an organization or a workspace in none")
    with as_service_account("api"):
        found = _top_level_groups(iam, top)
        made = False
        for level, name in ((VIEWER, VIEWERS), (MEMBER, MEMBERS)):
            if not found[level]:
                iam.create_group(name, scope=top, level=True)
                made = True
        if made:
            found = _top_level_groups(iam, top)
        for level, role, policy in (
            (VIEWER, roles.VIEWER, levels.viewer_access),
            (MEMBER, roles.MEMBER, levels.member_access),
        ):
            keep, *extras = found[level]
            for extra in extras:
                _merge_into(iam, keep, extra)
            _hold_once(iam, role, keep)
            _hold_once(iam, policy, keep)
    return TopLevels(top, viewers=found[VIEWER][0], members=found[MEMBER][0])


class LevelRegistry:
    """The levels of this process's IAM, made once (``ensure_levels``) and remembered
    for the IAM service that made them (a test installs another); and the level groups
    of each organization (``of``), made on first need."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._levels: Levels | None = None
        self._tops: dict[str, TopLevels] = {}
        self._of: int | None = None

    def _same(self, iam: Any) -> None:
        if self._of is not None and self._of != id(iam):
            from naas_abi.apps.nexus.apps.api.app.services.iam import model_sets

            model_sets.forget()  # another IAM (a test's): its own policies
            self._levels = None
            self._tops.clear()
            self._of = None

    def get(self, iam: Any) -> Levels:
        with self._lock:
            self._same(iam)
            if self._levels is None:
                self._levels = ensure_levels(iam)
                self._of = id(iam)
            return self._levels

    def peek(self, iam: Any) -> Levels | None:
        """The levels when made (remembered, else found), never making them: for a
        read, which writes nothing."""
        with self._lock:
            if self._levels is not None and self._of == id(iam):
                return self._levels
        return find_levels(iam)

    def of(self, iam: Any, top: str) -> TopLevels:
        """The level groups of ``top`` (``top_of``), made on first need."""
        with self._lock:
            levels = self.get(iam)
            found = self._tops.get(top)
            if found is None:
                found = ensure_top_levels(iam, top, levels)
                self._tops[top] = found
            return found

    def peek_of(self, iam: Any, top: str) -> TopLevels | None:
        """The level groups of ``top`` when made, never making them."""
        with self._lock:
            if self._of == id(iam) and top in self._tops:
                return self._tops[top]
        found = find_top_levels(iam, top)
        if found is not None:
            with self._lock:
                if self._of in (None, id(iam)):
                    self._of = id(iam)
                    self._tops[top] = found
        return found

    def forget_top(self, top: str) -> None:
        """``top`` was deleted, with the groups it owned."""
        with self._lock:
            self._tops.pop(top, None)

    def forget(self) -> None:
        with self._lock:
            self._levels = None
            self._tops.clear()
            self._of = None


LEVELS = LevelRegistry()

__all__ = [
    "ADMIN_FEATURES",
    "LEVELS",
    "MEMBER_MODELS",
    "VIEWER_MODELS",
    "Conversion",
    "TopLevels",
    "convert_platform_groups",
    "ensure_top_levels",
    "find_top_levels",
    "level_group_level",
    "models_moved",
    "top_of",
    "LEVEL_ROLE",
    "MEMBER",
    "MEMBERS",
    "MEMBER_ACCESS",
    "MEMBER_FEATURES",
    "PLATFORM_ADMINS",
    "ROLE_LEVEL",
    "VIEWER",
    "VIEWERS",
    "VIEWER_ACCESS",
    "VIEWER_FEATURES",
    "WORKSPACE_ADMINS",
    "WORKSPACE_ADMIN_ACCESS",
    "LevelRegistry",
    "Levels",
    "ensure_levels",
    "find_levels",
    "level_document",
]
