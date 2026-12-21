import type { EventName } from '@/components/analytics/types';

interface AnalyticsAction {
  event: EventName;
  workspaceId?: string;
  organizationId?: string;
}

/**
 * Record the successful user actions no service event covers, without collecting
 * request bodies or query values. Uploads, workspace changes and invitations are not
 * tracked here: the services record them (object storage, `nexus:CreateWorkspace`,
 * `nexus:UpdateWorkspace`, `nexus:CreateUser`...), and Usage reads those (#2136).
 * A download stays the browser's own fact.
 */
export function analyticsAction(method: string, path: string | null): AnalyticsAction | null {
  if (!path) return null;
  if (method === 'GET' && /^(?:\/api\/chat\/conversations\/[^/]+\/export|\/api\/ontology\/export|\/api\/sheets\/projects\/[^/]+\/export\/xlsx)$/.test(path)) {
    return { event: 'export_clicked' };
  }
  return null;
}
