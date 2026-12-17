'use client';

import { useAuthStore } from '@/stores/auth';
import { useOrganizationStore } from '@/stores/organization';
import { useWorkspaceStore } from '@/stores/workspace';
import { workspaceAdministration, type WorkspaceAdministration } from '@/lib/workspace-role';

/** Whether the signed-in person administers ``workspaceId`` and its organization
 *  (``lib/workspace-role.ts``). */
export function useWorkspaceAdministration(workspaceId: string | null | undefined): WorkspaceAdministration {
  const workspace = useWorkspaceStore((s) => s.workspaces.find((w) => w.id === workspaceId));
  const organizationRole = useOrganizationStore(
    (s) => s.organizations.find((o) => o.id === workspace?.organizationId)?.currentUserRole
  );
  const platformAdmin = useAuthStore((s) => !!s.user?.is_superadmin);
  return workspaceAdministration({ workspaceRole: workspace?.currentUserRole, organizationRole, platformAdmin });
}
