"""Workspaces. A workspace is a container in its organization,
``abi:nexus:organization/<org>/nexus:workspace/<ws>``, or at the platform,
``abi:nexus:workspace/<ws>``, when it belongs to none: its own actions are decided
on that name, and what it holds is ``<workspace>/nexus:...``. A role attached at
one brings the platform companions (an organization's own level does not)."""

from naas_abi.apps.nexus.apps.api.app.services.iam.catalog.dsl import action, rtype
from naas_abi.apps.nexus.apps.api.app.services.iam.catalog.events import (
    CONFIGURATION_CHANGE,
    GROUP_MEMBERSHIP_CHANGE,
    POLICY_CHANGE,
    identity,
)

TYPES = (
    # A workspace sits in its organization, or at the platform in none.
    rtype(
        "workspace",
        container=True,
        platform_companions=True,
        parents=("nexus:organization", "-"),
    ),
    rtype("server"),
    rtype("resource_access"),
)

ACTIONS = (
    action("ListWorkspaces", "list", "workspace"),
    # Checked on the new workspace's name as placed: only the organization's owners
    # and admins add a workspace to it; a personal one (in none) is every user's.
    action(
        "CreateWorkspace",
        "admin",
        "workspace",
        creates=True,
        events=identity("ConfigureWorkspaceAgent", "CreateWorkspace"),
    ),
    action("GetWorkspace", "read", "workspace"),
    action("GetWorkspaceStats", "read", "workspace"),
    action("GetWorkspaceConfiguration", "admin", "workspace"),
    action("UpdateWorkspace", "admin", "workspace", events=identity("UpdateWorkspace")),
    action("UpdateWorkspaceTheme", "admin", "workspace", events=identity("UpdateWorkspace")),
    # A workspace in no organization (the platform admin's, owners of before); one in
    # an organization is deleted with ``DeleteOrganizationWorkspace`` (#1585).
    action(
        "DeleteWorkspace",
        "admin",
        "workspace",
        owner_only=True,
        deletes=True,
        description=(
            "Delete a workspace in no organization; in one, DeleteOrganizationWorkspace decides."
        ),
        # Its agents and apps are deleted with it, each logged (#1956).
        events=identity(
            "ConfigureWorkspaceAgent",
            "ConfigureWorkspaceApp",
            "DeleteWorkspace",
            "RemoveUserFromWorkspace",
        ),
    ),
    # ``member`` is declared with the organizations: one type, named at the
    # org's or the workspace's level.
    action("ListWorkspaceMembers", "list", "member"),
    action(
        "InviteWorkspaceMember",
        "admin",
        "member",
        events=(*GROUP_MEMBERSHIP_CHANGE, *identity("AddUserToOrganization", "CreateUser")),
    ),
    action("UpdateWorkspaceMember", "admin", "member", events=GROUP_MEMBERSHIP_CHANGE),
    action("RemoveWorkspaceMember", "admin", "member", events=GROUP_MEMBERSHIP_CHANGE),
    action("ListServers", "list", "server", feature="settings"),
    action("CreateServer", "admin", "server", feature="settings", events=CONFIGURATION_CHANGE),
    action("UpdateServer", "admin", "server", feature="settings", events=CONFIGURATION_CHANGE),
    action("DeleteServer", "admin", "server", feature="settings", events=CONFIGURATION_CHANGE),
    action("GetResourceAccess", "admin", "resource_access"),
    action("UpdateResourceAccess", "admin", "resource_access", events=POLICY_CHANGE),
)

# A personal workspace (at the platform, in no organization) is no user's to create
# by default (catalog 16): ``nexus_config.personal_workspaces`` gives every user
# ``CreateWorkspace`` on ``abi:nexus:workspace/*`` as a self grant
# (``bootstrap.self_grants``). In an organization, its admins create workspaces.
