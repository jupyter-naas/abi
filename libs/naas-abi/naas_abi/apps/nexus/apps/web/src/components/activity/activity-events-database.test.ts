import { describe, expect, it } from 'vitest';
import type { PlatformEvent } from '@/app/settings/system/events/bfo-event-projection';
import { readSavedViews } from '@/components/database-view/use-database-views';
import { testTranslator } from '@/i18n/testing';
import {
  adminEventViews,
  adminEventsSchema,
  changeOutcome,
  eventGroups,
  eventRecord,
  eventsDatabase,
  eventViews,
  type EventsText,
} from './activity-events-database';

// The database's words in English, as a page under the English catalog has them.
const t = testTranslator('en');
const EN: EventsText = {
  property: (key) => t(`activity.events.db.properties.${key}`),
  viewType: (type) => t(`activity.events.db.viewTypes.${type}`),
  view: (name) => t(`activity.events.db.views.${name}`),
};
const EVENT_VIEWS = eventViews(EN);
const ADMIN_EVENT_VIEWS = adminEventViews(EN);
const ADMIN_EVENTS_SCHEMA = adminEventsSchema(EN);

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

  it('starts newest first, by service and by actor, and as a graph', () => {
    const views = EVENT_VIEWS.defaultViews();
    expect(views.map((v) => [v.name, v.type, v.groupBy, v.sort])).toEqual([
      ['Events', 'table', null, { property: 'seq', direction: 'desc' }],
      ['By service', 'list', 'service', { property: 'seq', direction: 'desc' }],
      ['By actor', 'list', 'actor', { property: 'seq', direction: 'desc' }],
      ['Graph', 'graph', null, { property: 'seq', direction: 'desc' }],
    ]);
  });

  it('adds a Graph view, once, to a set saved before it was one (version 1)', () => {
    const mine = { id: 'mine', name: 'Mine', type: 'table', visible: ['time'], filters: [], sort: null, groupBy: null };
    const old = readSavedViews(JSON.stringify({ views: [mine], activeViewId: 'mine' }), EVENT_VIEWS);
    expect(old.views.map((v) => [v.name, v.type])).toEqual([
      ['Mine', 'table'],
      ['Graph', 'graph'],
    ]);
    expect(old.views[1].id).toEqual(expect.any(String));
    expect(old.activeViewId).toBe('mine');

    // Saved since (version 2): as saved, a Graph view removed stays removed.
    const now = readSavedViews(JSON.stringify({ views: [mine], activeViewId: 'mine', version: 2 }), EVENT_VIEWS);
    expect(now.views.map((v) => v.name)).toEqual(['Mine']);
    // A version 1 set that has one already keeps it alone.
    const graph = { ...mine, id: 'g', name: 'My graph', type: 'graph' };
    expect(readSavedViews(JSON.stringify({ views: [mine, graph] }), EVENT_VIEWS).views.map((v) => v.name)).toEqual(['Mine', 'My graph']);
    // Nothing saved, or nothing readable: the defaults.
    expect(readSavedViews(null, EVENT_VIEWS).views).toHaveLength(4);
    expect(readSavedViews('{', EVENT_VIEWS).views).toHaveLength(4);
  });

  it('sorts and groups the events loaded; without a sort they stay as the server sent them', () => {
    const records = [event(2), event(9, { _class_uri: BUS_ERROR }), event(5)].map((e) => eventRecord(e));
    const view = { id: 'v', ...EVENT_VIEWS.defaultViews()[0] };

    expect(eventGroups(records, view)[0].records.map((r) => r.seq)).toEqual([9, 5, 2]);
    expect(eventGroups(records, { ...view, sort: null })[0].records.map((r) => r.seq)).toEqual([2, 9, 5]);
    expect(eventGroups(records, { ...view, groupBy: 'service' }).map((g) => [g.key, g.records.length])).toEqual([
      ['bus', 1],
      ['keyvalue', 2],
    ]);
  });

  it('names a type as the API does ("Other change"), else by its IRI', () => {
    const other = 'http://ontology.naas.ai/abi/AdminChange';
    expect(eventRecord(event(1, { _class_uri: other }), new Map([[other, 'Other change']])).type).toBe('Other change');
    expect(eventRecord(event(1, { _class_uri: other })).type).toBe('AdminChange');
  });
});

describe('the Administration database (#1875, #1862)', () => {
  const POLICY = 'http://ontology.naas.ai/abi/iam/PolicyChange';
  const change = (seq: number, fields: Partial<PlatformEvent> = {}) =>
    event(seq, {
      _class_uri: POLICY,
      operation: 'create_policy',
      target_service: 'iam',
      resource_id: 'pol-1',
      phase: 'succeeded',
      ...fields,
    });

  it("reads what a change did and how it ended; a failure is an error", () => {
    expect(eventRecord(change(1))).toMatchObject({
      operation: 'create_policy',
      target: 'iam',
      resource: 'pol-1',
      outcome: 'succeeded',
      error: false,
    });
    const failed = eventRecord(change(2, { phase: 'failed', error_type: 'PermissionDeniedError' }));
    expect(failed).toMatchObject({ outcome: 'failed (PermissionDeniedError)', error: true });
    expect(changeOutcome(change(3, { phase: 'requested' }))).toBe('requested');
    // Another event: none of it.
    expect(eventRecord(event(4))).toMatchObject({ operation: null, resource: null, outcome: null });
  });

  it("starts on a table of the changes, newest first by time, saved apart from the whole log's", () => {
    const [table, ...rest] = ADMIN_EVENT_VIEWS.defaultViews();
    expect([table.name, table.type, table.visible, table.sort]).toEqual([
      'Changes',
      'table',
      ['time', 'actor', 'service', 'target', 'operation', 'resource', 'outcome'],
      { property: 'time', direction: 'desc' },
    ]);
    expect(rest.map((v) => [v.name, v.type, v.groupBy])).toEqual([
      ['By service', 'list', 'service'],
      ['By actor', 'list', 'actor'],
      ['Graph', 'graph', null],
    ]);
    expect(eventsDatabase('admin', EN).views.propertyKeys).toEqual(ADMIN_EVENT_VIEWS.propertyKeys);
    expect(eventsDatabase('admin', EN).views.defaultViews()[0].name).toBe('Changes');
    expect(eventsDatabase('platform', EN).views.propertyKeys).toEqual(EVENT_VIEWS.propertyKeys);
    // The whole log's views know none of the changes' properties.
    expect(EVENT_VIEWS.propertyKeys).not.toContain('outcome');
  });

  it('groups the changes by service, and sorts them by time', () => {
    const records = [
      change(1, { created_at: '2026-12-09T10:00:00+00:00' }),
      change(2, { _class_uri: 'http://ontology.naas.ai/abi/sysadmin/JobChange', created_at: '2026-12-09T12:00:00+00:00' }),
      change(3, { created_at: '2026-12-09T11:00:00+00:00' }),
    ].map((e) => eventRecord(e));
    const view = { id: 'v', ...ADMIN_EVENT_VIEWS.defaultViews()[0] };
    expect(eventGroups(records, view, ADMIN_EVENTS_SCHEMA)[0].records.map((r) => r.seq)).toEqual([2, 3, 1]);
    expect(eventGroups(records, { ...view, groupBy: 'service' }, ADMIN_EVENTS_SCHEMA).map((g) => [g.key, g.records.length])).toEqual([
      ['iam', 2],
      ['sysadmin', 1],
    ]);
  });
});
