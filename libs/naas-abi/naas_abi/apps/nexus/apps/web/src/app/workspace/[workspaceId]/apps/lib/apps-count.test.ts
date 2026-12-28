import { describe, expect, it } from 'vitest';
import { testTranslator } from '@/i18n/testing';
import { createAppsSchema, toRecord, toTenantRecord, type AppInfo, type ViewConfig } from '../components/types';
import type { AppsFacets } from './apps-facets';
import { visibleAppCount, visibleAppGroups } from './apps-count';

const en = testTranslator('en');
const schema = createAppsSchema({
  property: (key) => en(`apps.properties.${key}`),
  source: (source) => en(`apps.sources.${source}`),
});
/** The page header's badge, as the English page shows it. */
const appsBadge = (count: number, loaded: boolean) => (loaded ? en('apps.count', { count }) : undefined);

const app = (overrides: Partial<AppInfo> & Pick<AppInfo, 'app_id' | 'name'>): AppInfo => ({
  module_path: 'naas_abi_marketplace.domains.demo',
  module_name: 'demo',
  app_name: 'demo',
  category: 'application',
  description: '',
  url: 'https://example.org/app',
  installed: true,
  enabled: true,
  ...overrides,
});

const records = [
  toRecord(app({ app_id: 'a', name: 'Alpha', module_name: 'acme', category: 'ai', keywords: ['ops', 'report'] })),
  toRecord(app({ app_id: 'b', name: 'Bravo', module_name: 'acme', category: 'application', keywords: ['ops'] })),
  toRecord(app({ app_id: 'c', name: 'Charlie', module_name: 'demo', category: 'application' })),
  toTenantRecord({ name: 'Docs', url: 'https://docs.example.org', description: 'External docs' }),
];

const noFacets: AppsFacets = { category: [], module: [] };
type View = Pick<ViewConfig, 'type' | 'filters' | 'sort' | 'groupBy'>;
const gallery: View = { type: 'gallery', filters: [], sort: null, groupBy: null };

const badgeFor = (facets: AppsFacets, view: View, search = '') =>
  appsBadge(visibleAppCount(visibleAppGroups(schema, records, facets, view, search)), true);

describe('Apps header badge (#1724)', () => {
  it('counts every app when nothing filters the list', () => {
    expect(badgeFor(noFacets, gallery)).toBe('4 apps');
  });

  it('counts only the apps a view filter leaves', () => {
    const view: View = {
      ...gallery,
      filters: [{ id: 'f', property: 'module', operator: 'is', value: 'acme' }],
    };
    expect(badgeFor(noFacets, view)).toBe('2 apps');
  });

  it('counts only the apps the sidebar facets and the search leave', () => {
    expect(badgeFor({ category: ['application'], module: [] }, gallery)).toBe('2 apps');
    expect(badgeFor(noFacets, gallery, 'charlie')).toBe('1 app');
  });

  it('counts an app once when a multi-value group-by lists it in two groups', () => {
    const groups = visibleAppGroups(schema, records, noFacets, { ...gallery, groupBy: 'keywords' }, '');
    expect(groups.reduce((n, g) => n + g.records.length, 0)).toBeGreaterThan(4);
    expect(visibleAppCount(groups)).toBe(4);
  });

  it('shows no badge until the apps have loaded, then "0 apps" when none is left', () => {
    expect(appsBadge(0, false)).toBeUndefined();
    expect(appsBadge(0, true)).toBe('0 apps');
  });
});
