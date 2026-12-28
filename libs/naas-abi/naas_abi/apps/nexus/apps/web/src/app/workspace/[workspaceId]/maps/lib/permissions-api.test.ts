import { describe, expect, it } from 'vitest';

import { msg } from '@/i18n/message';
import { accessSummaryText } from './permissions-api';

const NAMES = new Map([
  ['ws-fr', 'Forvis Mazars en France'],
  ['ws-valeo', 'Valeo'],
  ['ws-x', 'X'],
]);

describe('accessSummaryText', () => {
  it('describes deployment items', () => {
    expect(accessSummaryText({ owner: '', all_workspaces: true, workspace_ids: [] }, NAMES)).toEqual(msg('maps.access.summary.all'));
    expect(accessSummaryText({ owner: '', all_workspaces: false, workspace_ids: ['ws-fr', 'ws-valeo'] }, NAMES)).toBe(
      'Forvis Mazars en France, Valeo',
    );
    expect(accessSummaryText({ owner: '', all_workspaces: false, workspace_ids: ['ws-fr', 'ws-valeo', 'ws-x'] }, NAMES)).toEqual(
      msg('maps.access.summary.count', { count: 3 }),
    );
    expect(accessSummaryText({ owner: '', all_workspaces: false, workspace_ids: [] }, NAMES)).toEqual(msg('maps.access.summary.none'));
  });

  it('describes custom items from their owner', () => {
    expect(accessSummaryText({ owner: 'ws-fr', all_workspaces: false, workspace_ids: [] }, NAMES)).toEqual(
      msg('maps.access.summary.thisOnly'),
    );
    expect(accessSummaryText({ owner: 'ws-fr', all_workspaces: false, workspace_ids: ['ws-valeo'] }, NAMES)).toEqual(
      msg('maps.access.summary.sharedWith', { name: 'Valeo' }),
    );
    expect(accessSummaryText({ owner: 'ws-fr', all_workspaces: false, workspace_ids: ['ws-valeo', 'ws-x'] }, NAMES)).toEqual(
      msg('maps.access.summary.sharedWithCount', { count: 2 }),
    );
  });
});
