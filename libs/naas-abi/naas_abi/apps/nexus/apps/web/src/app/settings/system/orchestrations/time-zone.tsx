'use client';

/**
 * The timezone Orchestrations shows its dates and times in: the workspace's organization's
 * (Organization Settings › General › Timezone), the browser's outside an organization
 * (Platform Settings, a personal workspace) or when the name is unknown here.
 */
import { createContext, useContext } from 'react';
import { safeTimeZone } from '@/components/analytics/format';
import { useOrganizationStore } from '@/stores/organization';
import { useWorkspaceStore } from '@/stores/workspace';

const TimeZoneContext = createContext<string | undefined>(undefined);

export const OrchestrationsTimeZone = TimeZoneContext.Provider;

/** The timezone the page's dates and times are shown in (undefined: the browser's). */
export function useTimeZone(): string | undefined {
  return useContext(TimeZoneContext);
}

/** The current workspace's organization's timezone, when it has one. */
export function useOrgTimeZone(): string | undefined {
  const organizationId = useWorkspaceStore(
    (s) => s.workspaces.find((w) => w.id === s.currentWorkspaceId)?.organizationId,
  );
  const timezone = useOrganizationStore((s) =>
    organizationId ? s.organizations.find((o) => o.id === organizationId)?.timezone : undefined,
  );
  return safeTimeZone(timezone);
}
