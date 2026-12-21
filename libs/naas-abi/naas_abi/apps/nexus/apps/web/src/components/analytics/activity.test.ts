import { testTranslator } from '@/i18n/testing';
import { describe, expect, it } from 'vitest';
import { DEFAULT_ACTIVITY_SELECTION, activityParams, feedRows, serviceLabel, toggleCategory } from './activity';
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
    expect(typeof label === 'string' ? label : testTranslator('en')(label.key as never)).toBe('Files');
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
