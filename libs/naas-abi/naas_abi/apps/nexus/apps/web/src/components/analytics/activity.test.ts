// @vitest-environment jsdom
import { testText } from '@/i18n/testing';
import { mount } from '@/lib/testing/mount';
import { describe, expect, it } from 'vitest';
import { ActivityFeedList, DEFAULT_ACTIVITY_SELECTION, activityParams, feedRows, serviceLabel, toggleCategory } from './activity';
import type { ActivityEvent } from './types';
import { ALL } from './scope';

describe('activity filters', () => {
  it('asks for a person’s own actions by default and lifts the categories when all are on', () => {
    expect(activityParams(DEFAULT_ACTIVITY_SELECTION)).toEqual({ categories: 'activity,interaction' });
    expect(
      activityParams({ categories: ['system', 'access', 'interaction', 'activity'], type: 'http://x/A|kind', outcome: 'denied' }),
    ).toEqual({ categories: 'all', types: 'http://x/A|kind', outcomes: 'denied' });
    expect(activityParams({ categories: ['access'], type: ALL, outcome: ALL })).toEqual({ categories: 'access' });
  });

  it('never leaves no category on', () => {
    expect(toggleCategory(['activity'], 'activity')).toEqual(['activity']);
    expect(toggleCategory(['activity'], 'system')).toEqual(['activity', 'system']);
    expect(toggleCategory(['activity', 'interaction'], 'activity')).toEqual(['interaction']);
  });

  it('names services in plain words', () => {
    const label = serviceLabel('object_storage');
    expect(testText()(label)).toBe('Files');
    expect(serviceLabel('triple_store')).toBe('Triple store');
    expect(serviceLabel('nexus')).toBe('Nexus');
  });
});

describe('feed pages', () => {
  it('shows a record once when a newer one shifted the next page', () => {
    const row = (id: string) => ({ id }) as ActivityEvent;
    expect(feedRows([[row('c'), row('b')], [row('b'), row('a')]]).map((e) => e.id)).toEqual(['c', 'b', 'a']);
  });
});

describe('a row’s details', () => {
  const event = (id: string, extra: Partial<ActivityEvent>): ActivityEvent => ({
    id,
    event_type: 'http://x/PageViewed',
    kind: 'page_viewed',
    label: `Event ${id}`,
    service: 'nexus',
    category: 'interaction',
    outcome: 'success',
    timestamp: '2026-12-20T14:00:00Z',
    user_id: 'u-ann',
    user_email: 'ann@acme.test',
    workspace_id: 'ws-1',
    workspace_name: 'General',
    page_path: null,
    ...extra,
  });

  it('name the workspace with its organization where the feed gives one (#2215)', async () => {
    const events = [
      event('a', { organization_name: 'Acme' }),
      event('b', { workspace_id: 'ws-2', organization_name: 'Globex' }),
      event('c', { organization_name: null }),
      event('d', { workspace_id: null, workspace_name: null, organization_name: null }),
    ];
    const m = await mount(ActivityFeedList, { events, timeZone: 'UTC', showPeople: true });
    const details = Array.from(m.host.querySelectorAll('li .truncate')).map((row) => row.textContent);
    await m.unmount();
    expect(details).toEqual([
      'ann@acme.test · General · Acme',
      'ann@acme.test · General · Globex',
      'ann@acme.test · General',
      'ann@acme.test',
    ]);
  });
});
