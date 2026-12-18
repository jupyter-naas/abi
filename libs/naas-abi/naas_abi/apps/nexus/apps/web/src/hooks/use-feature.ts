'use client';

import { useMemo } from 'react';
import { mergeFeatureFlags, type FeatureKey } from '@/lib/feature-access';
import { useWorkspaceStore } from '@/stores/workspace';

/** Every feature, on or off, in the current workspace (the role's, then the workspace's flags). */
export function useFeatures(): Record<FeatureKey, boolean> {
  const currentWorkspace = useWorkspaceStore((state) => state.getCurrentWorkspace());
  const role = currentWorkspace?.currentUserRole;
  const flags = currentWorkspace?.featureFlags;
  return useMemo(() => mergeFeatureFlags(role, flags), [role, flags]);
}

export function useFeature(feature: FeatureKey): boolean {
  return useFeatures()[feature] === true;
}
