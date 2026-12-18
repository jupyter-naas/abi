'use client';

import { useMemo } from 'react';
import { isFeatureEnabled, mergeFeatureFlags, type FeatureKey } from '@/lib/feature-access';
import { useWorkspaceStore } from '@/stores/workspace';

export function useFeature(feature: FeatureKey): boolean {
  const currentWorkspace = useWorkspaceStore((state) => state.getCurrentWorkspace());
  return isFeatureEnabled({
    feature,
    role: currentWorkspace?.currentUserRole,
    workspaceFlags: currentWorkspace?.featureFlags,
  });
}

/** Every feature, on or off, in the current workspace: for a list of features (the navigation). */
export function useFeatures(): Record<FeatureKey, boolean> {
  const role = useWorkspaceStore((state) => state.getCurrentWorkspace()?.currentUserRole);
  const flags = useWorkspaceStore((state) => state.getCurrentWorkspace()?.featureFlags);
  return useMemo(() => mergeFeatureFlags(role, flags), [role, flags]);
}
