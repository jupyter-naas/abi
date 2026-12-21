'use client';

import { useFeatures } from '@/hooks/use-feature';
import { useWorkspaceStore } from '@/stores/workspace';
import { navEntries, type NavFeature } from '../nav-registry';

/** What a phone surface offers: the features turned on, less those the workspace's own flags
 *  take off a phone (`phoneFlag`: Apps, #2115). */
export function usePhoneNavEntries(surface: 'phone-tabs' | 'phone-more'): NavFeature[] {
  const workspaceFlags = useWorkspaceStore((s) => s.getCurrentWorkspace()?.featureFlags);
  return navEntries(surface, useFeatures(), workspaceFlags);
}
