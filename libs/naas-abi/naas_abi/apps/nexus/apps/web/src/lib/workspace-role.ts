/** Whether a workspace role (``currentUserRole``) administers the workspace. */
export function isWorkspaceAdminRole(role: string | null | undefined): boolean {
  return role === 'owner' || role === 'admin';
}
