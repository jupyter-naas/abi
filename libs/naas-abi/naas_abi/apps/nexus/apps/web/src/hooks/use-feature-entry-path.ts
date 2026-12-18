'use client';

import { useCallback } from 'react';
import { featureEntryPath } from '@/lib/feature-return-path';
import { useWorkspaceStore } from '@/stores/workspace';

/**
 * Where an entry point opens a feature, from its default page: the feature's last page in
 * this tab (`featureEntryPath`), unless the caller may no longer open it (checked once the
 * workspace is loaded, as the workspace guard does). Read at call time, so a click opens
 * the page left a moment ago.
 */
export function useFeatureEntryPath(): (defaultPath: string) => string {
  const workspace = useWorkspaceStore((s) => s.getCurrentWorkspace());
  const loaded = !!workspace;
  const role = workspace?.currentUserRole;
  const workspaceFlags = workspace?.featureFlags;
  return useCallback(
    (defaultPath: string) =>
      featureEntryPath(defaultPath, loaded ? { role, workspaceFlags } : undefined),
    [loaded, role, workspaceFlags],
  );
}
