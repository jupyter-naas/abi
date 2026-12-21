import { describe, expect, it } from 'vitest';
import { testTranslator } from '@/i18n/testing';

const t = testTranslator('en');
import {
  OBSERVABILITY_VIEWS,
  SYSTEM_VIEWS,
  isSystemView,
  legacyDataPath,
  legacySystemTabPath,
  movedTracesPath,
  searchParamsQuery,
  systemTracePath,
  systemTracesPath,
  systemViewPath,
  tracesModeOf,
} from './system-tabs';

describe('system views', () => {
  it('lists the pages in order, the Activity group last, Access gone to Platform › Access and Data to the services', () => {
    expect(SYSTEM_VIEWS.map((v) => v.id)).toEqual([
      'overview',
      'services',
      'modules',
      'agents',
      'orchestrations',
      'nats',
      'traces',
      'events',
      'requests',
    ]);
    expect(isSystemView('access')).toBe(false);
    expect(isSystemView('data')).toBe(false);
    expect(isSystemView('nats')).toBe(true);
  });

  it('gives System views a path under /settings/system, and Activity /settings/activity', () => {
    expect(systemViewPath('overview')).toBe('/settings/system');
    expect(systemViewPath('nats')).toBe('/settings/system/nats');
    expect(systemViewPath('traces')).toBe('/settings/system/traces');
    expect(systemViewPath('events')).toBe('/settings/activity');
    expect(t('settings.platform.system.views.events.title')).toBe('Activity');
    // Requests (#1873, the Activity log before) is an Activity page of its own.
    expect(systemViewPath('requests')).toBe('/settings/activity/requests');
    expect(systemTracePath('a b')).toBe('/settings/system/traces?trace=a%20b');
  });

  it('groups Activity, Requests and Traces as Observability, each at the URL it had', () => {
    expect(OBSERVABILITY_VIEWS.map(systemViewPath)).toEqual([
      '/settings/activity',
      '/settings/activity/requests',
      '/settings/system/traces',
    ]);
  });

  it('opens Traces in Search by default and in Live with ?view=live', () => {
    expect(systemTracesPath()).toBe('/settings/system/traces');
    expect(systemTracesPath('search')).toBe('/settings/system/traces');
    expect(systemTracesPath('live')).toBe('/settings/system/traces?view=live');
    expect(tracesModeOf('live')).toBe('live');
    expect(tracesModeOf('search')).toBe('search');
    expect(tracesModeOf(null)).toBe('search');
    expect(tracesModeOf('nope')).toBe('search');
  });

  it('sends the old Live traffic and Traces pages to Traces under System, their query kept', () => {
    const go = (old: 'traffic' | 'traces', query: string) => movedTracesPath(old, new URLSearchParams(query));
    expect(go('traces', '')).toBe('/settings/system/traces');
    expect(go('traces', 'trace=abc&span=d')).toBe('/settings/system/traces?trace=abc&span=d');
    expect(go('traces', 'service=ops&lookback=24h')).toBe('/settings/system/traces?service=ops&lookback=24h');
    expect(go('traffic', '')).toBe('/settings/system/traces?view=live');
    // A link that already names a mode keeps it.
    expect(go('traffic', 'view=search')).toBe('/settings/system/traces?view=search');
  });

  it('sends a link to the old Data tab to the service page, the place in it kept', () => {
    const go = (query: string) => legacyDataPath(new URLSearchParams(query));
    expect(go('service=cache')).toBe('/settings/data/cache');
    expect(go('service=document&in=%5B%5D&item=ns%2Fa')).toBe('/settings/data/documents?in=%5B%5D&item=ns%2Fa');
    expect(go('service=secret')).toBe('/settings/resources/secrets');
    expect(go('')).toBe('/settings/data/knowledge-graph');
  });

  it('turns an old ?tab= link into its page, keeping the other parameters', () => {
    const go = (query: string) => legacySystemTabPath(new URLSearchParams(query));
    expect(go('')).toBe('/settings/system');
    expect(go('tab=nope')).toBe('/settings/system');
    expect(go('tab=jobs&run=ops.billing%2Fsync%3A4')).toBe(
      '/settings/system/orchestrations?run=ops.billing%2Fsync%3A4'
    );
    expect(go('tab=traces&trace=abc&span=d')).toBe('/settings/system/traces?trace=abc&span=d');
    expect(go('tab=traffic')).toBe('/settings/system/traces?view=live');
    expect(go('tab=access')).toBe('/settings/access');
    expect(go('tab=data&service=cache')).toBe('/settings/data/cache');
  });
});

describe('searchParamsQuery', () => {
  it('keeps every value, repeated keys included, and drops undefined ones', () => {
    expect(searchParamsQuery({ trace: 'abc', tag: ['a', 'b'], none: undefined }).toString()).toBe(
      'trace=abc&tag=a&tag=b'
    );
    expect(searchParamsQuery({}).toString()).toBe('');
  });
});
