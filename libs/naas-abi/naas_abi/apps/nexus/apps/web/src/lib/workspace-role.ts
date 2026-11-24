/** Whether a role (a workspace's or an organization's ``currentUserRole``) administers it. */
export function isWorkspaceAdminRole(role: string | null | undefined): boolean {
  return role === 'owner' || role === 'admin';
}

export interface WorkspaceAdministration {
  /** Administers the workspace: its admins, its organization's admins (they hold
   *  the admin role below the organization) and the platform admin. */
  workspaceAdmin: boolean;
  /** Administers the workspace's organization (``UpdateOrganization``). */
  organizationAdmin: boolean;
}

/**
 * Who administers a workspace and its organization, as far as the web knows it:
 * roles and the platform admin. Someone given more by a policy alone is not
 * seen here; the API stays the authority, this only hides what it would refuse.
 */
export function workspaceAdministration({
  workspaceRole,
  organizationRole,
  platformAdmin = false,
}: {
  workspaceRole?: string | null;
  organizationRole?: string | null;
  platformAdmin?: boolean;
}): WorkspaceAdministration {
  const organizationAdmin = platformAdmin || isWorkspaceAdminRole(organizationRole);
  return { workspaceAdmin: organizationAdmin || isWorkspaceAdminRole(workspaceRole), organizationAdmin };
}
