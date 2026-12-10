'use client';

/**
 * Who changes a workspace's collections (the API decides too, 403 otherwise): its owners and
 * admins create collections and delete vectors in the workspace's own; dropping a collection is
 * the platform admin's.
 */
import { useAuthStore } from '@/stores/auth';
import { useWorkspaceStore } from '@/stores/workspace';

/** Whether a workspace role may change its collections: owners and admins. */
export function canWriteVectors(role: string | null | undefined): boolean {
  return role === 'owner' || role === 'admin';
}

/** `canWriteVectors` for the person in the current workspace. */
export function useCanWriteVectors(): boolean {
  return useWorkspaceStore((s) => canWriteVectors(s.getCurrentWorkspace()?.currentUserRole));
}

/** Whether the person may drop a collection: the platform admin. */
export function useCanDropCollections(): boolean {
  return useAuthStore((s) => !!s.user?.is_superadmin);
}
