import { describe, expect, it } from 'vitest';
import { analyticsAction } from './analytics-actions';

describe('tracked analytics actions', () => {
  it('recognizes completed writes and explicit exports', () => {
    expect(analyticsAction('POST', '/api/files/upload')).toEqual({ event: 'file_uploaded' });
    expect(analyticsAction('POST', '/api/workspaces')).toEqual({ event: 'workspace_created' });
    expect(analyticsAction('PATCH', '/api/workspaces/ws-1')).toEqual({ event: 'workspace_updated', workspaceId: 'ws-1' });
    expect(analyticsAction('POST', '/api/workspaces/ws-1/members/invite')).toEqual({ event: 'invite_sent', workspaceId: 'ws-1' });
    expect(analyticsAction('POST', '/api/organizations/org-1/members/invite')).toEqual({ event: 'invite_sent', organizationId: 'org-1' });
    expect(analyticsAction('GET', '/api/sheets/projects/report/export/xlsx')).toEqual({ event: 'export_clicked' });
  });

  it('ignores background reads and analytics requests', () => {
    expect(analyticsAction('GET', '/api/workspaces/ws-1')).toBeNull();
    expect(analyticsAction('POST', '/api/analytics/events')).toBeNull();
    expect(analyticsAction('GET', '/api/auth/usage')).toBeNull();
    expect(analyticsAction('POST', null)).toBeNull();
  });
});
