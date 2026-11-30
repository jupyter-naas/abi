import { describe, expect, it } from 'vitest';
import { toRecord, toTenantRecord, type AppInfo } from '../components/types';
import {
  EXTERNAL_GROUP_KEY,
  appsFacetLabel,
  appsFacetOptions,
  filterByFacets,
  groupAppsByModule,
  hasAppsFacets,
  matchesAppsSearch,
  parseAppsFacets,
  parseAppsSidebarLayout,
  toggleValue,
  withAppsFacet,
  withAppsFacets,
} from './apps-facets';

const app = (overrides: Partial<AppInfo> & Pick<AppInfo, 'app_id' | 'name'>): AppInfo => ({
  module_path: 'naas_abi_marketplace.domains.intelligence',
  module_name: 'intelligence',
  app_name: 'wsr',
  category: 'application',
  description: '',
  url: 'https://example.com/app',
  installed: true,
  enabled: true,
  ...overrides,
});

const finance = toRecord(app({
  app_id: 'finance.business_controlling:finance', name: 'Finance', category: 'finance',
  module_path: 'finance.business_controlling', module_name: 'business_controlling', description: 'Pilotage',
}));
const clients = toRecord(app({
  app_id: 'finance.business_controlling:clients', name: 'Clients', category: 'finance',
  module_path: 'finance.business_controlling', module_name: 'business_controlling',
}));
const teamIa = toRecord(app({
  app_id: 'operations.team_ia:dashboard', name: 'Team IA', category: 'operations',
  module_path: 'operations.team_ia', module_name: 'team_ia',
}));
const external = toTenantRecord({ name: 'Wiki', url: 'https://wiki.example.com' } as never);
const records = [finance, clients, teamIa, external];

describe('parseAppsFacets', () => {
  it('reads repeated parameters, trimmed and without duplicates', () => {
    const params = new URLSearchParams('category=finance&category=finance&category= &module=operations.team_ia&open=x');
    expect(parseAppsFacets(params)).toEqual({ category: ['finance'], module: ['operations.team_ia'] });
  });
  it('is empty without parameters', () => {
    const facets = parseAppsFacets(null);
    expect(facets).toEqual({ category: [], module: [] });
    expect(hasAppsFacets(facets)).toBe(false);
  });
});

describe('filterByFacets', () => {
  it('keeps everything when nothing is selected', () => {
    expect(filterByFacets(records, { category: [], module: [] })).toEqual(records);
  });
  it('keeps the records of any selected category', () => {
    expect(filterByFacets(records, { category: ['finance', 'external'], module: [] }).map((r) => r.name))
      .toEqual(['Finance', 'Clients', 'Wiki']);
  });
  it('combines category and module (and leaves out external apps, which have no module)', () => {
    expect(filterByFacets(records, { category: ['finance', 'operations'], module: ['operations.team_ia'] }))
      .toEqual([teamIa]);
    expect(filterByFacets(records, { category: [], module: ['finance.business_controlling'] }))
      .toEqual([finance, clients]);
  });
});

describe('appsFacetOptions', () => {
  it('lists categories and modules with their app counts, sorted by label', () => {
    const options = appsFacetOptions(records);
    expect(options.category).toEqual([
      { value: 'external', label: 'external', detail: '1 app' },
      { value: 'finance', label: 'finance', detail: '2 apps' },
      { value: 'operations', label: 'operations', detail: '1 app' },
    ]);
    expect(options.module).toEqual([
      { value: 'finance.business_controlling', label: 'business_controlling', detail: '2 apps', title: 'finance.business_controlling' },
      { value: 'operations.team_ia', label: 'team_ia', detail: '1 app', title: 'operations.team_ia' },
    ]);
  });
  it('keeps a selected value no app has, so it can be cleared', () => {
    const options = appsFacetOptions([finance], { category: ['gone'], module: ['old.module'] });
    expect(options.category.map((o) => o.value)).toEqual(['finance', 'gone']);
    expect(options.module.find((o) => o.value === 'old.module')).toMatchObject({ label: 'module', detail: '0 apps' });
  });
});

describe('appsFacetLabel', () => {
  const options = appsFacetOptions(records).module;
  it('says All, the one name, or a count', () => {
    expect(appsFacetLabel('category', [], [])).toBe('All categories');
    expect(appsFacetLabel('module', [], options)).toBe('All modules');
    expect(appsFacetLabel('module', ['operations.team_ia'], options)).toBe('team_ia');
    expect(appsFacetLabel('module', ['a', 'b'], options)).toBe('2 modules');
  });
});

describe('URL helpers', () => {
  it('sets one facet and leaves the other parameters', () => {
    expect(withAppsFacet('open=x&category=a', 'category', ['b', 'c'])).toBe('open=x&category=b&category=c');
    expect(withAppsFacet('open=x&category=a', 'category', [])).toBe('open=x');
  });
  it('appends the facets to a path', () => {
    const facets = { category: ['finance'], module: ['operations.team_ia'] };
    expect(withAppsFacets('/workspace/w/apps', facets)).toBe('/workspace/w/apps?category=finance&module=operations.team_ia');
    expect(withAppsFacets('/workspace/w/apps?open=a%3Ab', facets)).toBe('/workspace/w/apps?open=a%3Ab&category=finance&module=operations.team_ia');
    expect(withAppsFacets('/workspace/w/apps', { category: [], module: [] })).toBe('/workspace/w/apps');
  });
  it('toggles a value', () => {
    expect(toggleValue(['a'], 'b')).toEqual(['a', 'b']);
    expect(toggleValue(['a', 'b'], 'a')).toEqual(['b']);
  });
});

describe('matchesAppsSearch', () => {
  it('matches name, description, category and module, case-insensitively', () => {
    expect(matchesAppsSearch(finance, '')).toBe(true);
    expect(matchesAppsSearch(finance, 'PILOT')).toBe(true);
    expect(matchesAppsSearch(teamIa, 'team_ia')).toBe(true);
    expect(matchesAppsSearch(teamIa, 'operations')).toBe(true);
    expect(matchesAppsSearch(teamIa, 'finance')).toBe(false);
  });
});

describe('sidebar layout', () => {
  it('reads the remembered choice, A–Z by default', () => {
    expect(parseAppsSidebarLayout('modules')).toBe('modules');
    expect(parseAppsSidebarLayout('alphabetical')).toBe('alphabetical');
    expect(parseAppsSidebarLayout('anything')).toBe('alphabetical');
    expect(parseAppsSidebarLayout(null)).toBe('alphabetical');
  });

  it('groups by module, groups and apps by name, external apps last', () => {
    const zeta = toRecord(app({
      app_id: 'zeta.module:z', name: 'Zed', category: 'ai', module_path: 'zeta.module', module_name: 'alpha_tools',
    }));
    const groups = groupAppsByModule([external, teamIa, clients, zeta, finance]);
    expect(groups.map((g) => [g.label, g.records.map((r) => r.name)])).toEqual([
      ['alpha_tools', ['Zed']],
      ['business_controlling', ['Clients', 'Finance']],
      ['team_ia', ['Team IA']],
      ['External', ['Wiki']],
    ]);
    expect(groups[1]).toMatchObject({ key: 'finance.business_controlling', title: 'finance.business_controlling' });
    expect(groups[3].key).toBe(EXTERNAL_GROUP_KEY);
  });

  it('has no group without records', () => {
    expect(groupAppsByModule([])).toEqual([]);
  });
});
