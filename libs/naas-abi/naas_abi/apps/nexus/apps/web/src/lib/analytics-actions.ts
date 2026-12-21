import type { EventName } from '@/components/analytics/types';

interface AnalyticsAction {
  event: EventName;
  workspaceId?: string;
  organizationId?: string;
}

/** Record successful user actions without collecting request bodies or query values. */
export function analyticsAction(method: string, path: string | null): AnalyticsAction | null {
  if (!path) return null;
  if (method === 'POST' && path === '/api/files/upload') return { event: 'file_uploaded' };
  if (method === 'POST' && path === '/api/workspaces') return { event: 'workspace_created' };

  const workspace = /^\/api\/workspaces\/([^/]+)(\/members\/invite)?$/.exec(path);
  if (workspace) {
    const [, workspaceId, invite] = workspace;
    if (method === 'POST' && invite) return { event: 'invite_sent', workspaceId };
    if (method === 'PATCH' && !invite) return { event: 'workspace_updated', workspaceId };
  }

  const organization = /^\/api\/organizations\/([^/]+)\/members\/invite$/.exec(path);
  if (method === 'POST' && organization) return { event: 'invite_sent', organizationId: organization[1] };

  if (method === 'GET' && /^(?:\/api\/chat\/conversations\/[^/]+\/export|\/api\/ontology\/export|\/api\/sheets\/projects\/[^/]+\/export\/xlsx)$/.test(path)) {
    return { event: 'export_clicked' };
  }
  return null;
}
