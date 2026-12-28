import { describe, expect, it } from 'vitest';
import { analyticsAction } from './analytics-actions';

describe('tracked analytics actions', () => {
  it('records explicit exports only', () => {
    expect(analyticsAction('GET', '/api/sheets/projects/report/export/xlsx')).toEqual({ event: 'export_clicked' });
    expect(analyticsAction('GET', '/api/chat/conversations/conv-1/export')).toEqual({ event: 'export_clicked' });
  });

  it('leaves to the services the writes they record', () => {
    // Native EventService records cover these (#2136): no duplicate tracker event.
    expect(analyticsAction('POST', '/api/files/upload')).toBeNull();
    expect(analyticsAction('POST', '/api/workspaces')).toBeNull();
    expect(analyticsAction('PATCH', '/api/workspaces/ws-1')).toBeNull();
    expect(analyticsAction('POST', '/api/workspaces/ws-1/members/invite')).toBeNull();
    expect(analyticsAction('POST', '/api/organizations/org-1/members/invite')).toBeNull();
  });

  it('ignores background reads and analytics requests', () => {
    expect(analyticsAction('GET', '/api/workspaces/ws-1')).toBeNull();
    expect(analyticsAction('POST', '/api/analytics/events')).toBeNull();
    expect(analyticsAction('GET', '/api/auth/usage')).toBeNull();
    expect(analyticsAction('POST', null)).toBeNull();
  });
});
