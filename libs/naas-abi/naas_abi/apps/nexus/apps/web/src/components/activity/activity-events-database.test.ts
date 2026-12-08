import { describe, expect, it } from 'vitest';
import type { PlatformEvent } from '@/app/settings/system/events/bfo-event-projection';
import { EVENT_VIEWS, eventGroups, eventRecord } from './activity-events-database';

const KV = 'http://ontology.naas.ai/abi/keyvalue/KeyValueSet';
const BUS_ERROR = 'http://ontology.naas.ai/abi/bus/BusError';

const event = (seq: number, fields: Partial<PlatformEvent> = {}): PlatformEvent => ({
  _uri: `http://ontology.naas.ai/abi/event/${seq}`,
  _class_uri: KV,
  _seq: seq,
  _stored_at: '2026-12-08T11:30:00+00:00',
  ...fields,
});

describe('the Events database', () => {
  it('reads an event as a row: its type, service, actor and workspace, by name when known', () => {
    const named = eventRecord(
      event(3, {
        _class_uri: BUS_ERROR,
        actor_user_id: 'usr_a',
        _workspace: 'w1',
        _identity: { actor: { user_id: 'usr_a', name: 'Ada' }, workspace: { workspace_id: 'w1', name: 'Research' } },
      }),
    );
    expect(named).toMatchObject({
      type: 'BusError',
      service: 'bus',
      actorId: 'usr_a',
      actor: 'Ada',
      workspaceId: 'w1',
      workspace: 'Research',
      seq: 3,
      error: true,
      time: '2026-12-08T11:30:00+00:00',
    });
    expect(eventRecord(event(4, { user_id: 'usr_b' }))).toMatchObject({ actor: 'usr_b', workspace: null, error: false });
  });

  it('starts newest first, by service and by actor', () => {
    const views = EVENT_VIEWS.defaultViews();
    expect(views.map((v) => [v.name, v.type, v.groupBy, v.sort])).toEqual([
      ['Events', 'table', null, { property: 'seq', direction: 'desc' }],
      ['By service', 'list', 'service', { property: 'seq', direction: 'desc' }],
      ['By actor', 'list', 'actor', { property: 'seq', direction: 'desc' }],
    ]);
  });

  it('sorts and groups the events loaded; without a sort they stay as the server sent them', () => {
    const records = [event(2), event(9, { _class_uri: BUS_ERROR }), event(5)].map(eventRecord);
    const view = { id: 'v', ...EVENT_VIEWS.defaultViews()[0] };

    expect(eventGroups(records, view)[0].records.map((r) => r.seq)).toEqual([9, 5, 2]);
    expect(eventGroups(records, { ...view, sort: null })[0].records.map((r) => r.seq)).toEqual([2, 9, 5]);
    expect(eventGroups(records, { ...view, groupBy: 'service' }).map((g) => [g.key, g.records.length])).toEqual([
      ['bus', 1],
      ['keyvalue', 2],
    ]);
  });
});
