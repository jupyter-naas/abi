import { describe, expect, it } from 'vitest';
import {
  ALL,
  ANALYTICS_PERIODS,
  DEFAULT_PERIOD,
  analyticsBasePath,
  analyticsQuery,
  analyticsScopeKey,
  analyticsUrl,
  filteredTimeZone,
  initialAnalyticsFilters,
  isAnalyticsPeriod,
  narrowFilters,
  periodGranularity,
  scopeHasOrganizations,
  scopeHasWorkspaces,
  type AnalyticsFilters,
  type AnalyticsScope,
} from './scope';

const org: AnalyticsScope = { kind: 'organization', orgId: 'org-1' };
const platform: AnalyticsScope = { kind: 'platform' };
const ws: AnalyticsScope = { kind: 'workspace', workspaceId: 'ws-1' };
const filters = (over: Partial<AnalyticsFilters> = {}): AnalyticsFilters => ({ ...initialAnalyticsFilters(), ...over });

describe('analytics scope → URL', () => {
  it('reads an organization under /api/organizations/{id}/analytics and a workspace under /api/workspaces/{id}/analytics', () => {
    expect(analyticsBasePath(org)).toBe('/api/organizations/org-1/analytics');
    expect(analyticsBasePath(ws)).toBe('/api/workspaces/ws-1/analytics');
    expect(analyticsUrl(org, '/overview', filters())).toBe('/api/organizations/org-1/analytics/overview?period=today');
    expect(analyticsUrl(ws, 'overview', filters())).toBe('/api/workspaces/ws-1/analytics/overview?period=today');
  });

  it('reads the platform under /api/admin/analytics, filtered by organization first (#2192)', () => {
    expect(analyticsUrl(platform, '/access')).toBe('/api/admin/analytics/access');
    expect(analyticsUrl(platform, '/overview', filters())).toBe('/api/admin/analytics/overview?period=today');
    const picked = filters({ organizationId: 'org-1', workspaceId: 'ws-9', userId: 'u-1' });
    expect(analyticsQuery(platform, picked)).toBe('period=today&organization_id=org-1&workspace_id=ws-9&user_id=u-1');
    // An organization takes no organization filter: it is the path.
    expect(analyticsQuery(org, picked)).toBe('period=today&workspace_id=ws-9&user_id=u-1');
  });

  it('asks /access without a query', () => {
    expect(analyticsUrl(org, '/access')).toBe('/api/organizations/org-1/analytics/access');
    expect(analyticsUrl(ws, '/access')).toBe('/api/workspaces/ws-1/analytics/access');
  });

  it('encodes the ids in the path', () => {
    expect(analyticsBasePath({ kind: 'organization', orgId: 'a/b c' })).toBe('/api/organizations/a%2Fb%20c/analytics');
    expect(analyticsBasePath({ kind: 'workspace', workspaceId: '../x' })).toBe('/api/workspaces/..%2Fx/analytics');
  });

  it('sends the period, then the workspace (organization only) and the user filters', () => {
    const picked = filters({ period: 'this_week', workspaceId: 'ws-9', userId: 'u-1' });
    expect(analyticsQuery(org, picked)).toBe('period=this_week&workspace_id=ws-9&user_id=u-1');
    // A workspace takes no workspace filter: it is the path.
    expect(analyticsQuery(ws, picked)).toBe('period=this_week&user_id=u-1');
  });

  it('sends no filter for "all"', () => {
    expect(analyticsQuery(org, filters({ period: 'this_month', workspaceId: ALL, userId: ALL }))).toBe('period=this_month');
  });

  it('includes the admins only when asked (a platform admin\'s toggle, #1659)', () => {
    expect(analyticsQuery(org, filters({ includeAdmins: true }))).toBe('period=today&include_admins=true');
    expect(analyticsQuery(ws, filters({ includeAdmins: true, userId: 'u-1' }))).toBe(
      'period=today&user_id=u-1&include_admins=true'
    );
    expect(analyticsQuery(org, filters({ includeAdmins: false }))).toBe('period=today');
    expect(initialAnalyticsFilters().includeAdmins).toBe(false);
  });

  it('adds the extra parameters of a read (events limit)', () => {
    expect(analyticsUrl(ws, '/events', filters({ period: 'yesterday' }), { limit: '200' })).toBe(
      '/api/workspaces/ws-1/analytics/events?period=yesterday&limit=200'
    );
  });

  it('keys a scope, and says which span several workspaces and organizations', () => {
    expect(analyticsScopeKey(platform)).toBe('platform');
    expect([platform, org, ws].map(scopeHasWorkspaces)).toEqual([true, true, false]);
    expect([platform, org, ws].map(scopeHasOrganizations)).toEqual([true, false, false]);
    expect(analyticsScopeKey(org)).toBe('organization:org-1');
    expect(analyticsScopeKey(ws)).toBe('workspace:ws-1');
  });
});

describe('analytics periods', () => {
  it('offers the four calendar periods, Today first and by default', () => {
    expect(ANALYTICS_PERIODS.map((p) => p.id)).toEqual(['today', 'yesterday', 'this_week', 'this_month']);
    expect(DEFAULT_PERIOD).toBe('today');
    expect(initialAnalyticsFilters()).toEqual({ period: 'today', userId: ALL, organizationId: ALL, workspaceId: ALL, includeAdmins: false });
  });

  it('accepts no other period (rolling windows are gone)', () => {
    for (const id of ['today', 'yesterday', 'this_week', 'this_month']) expect(isAnalyticsPeriod(id)).toBe(true);
    for (const id of ['last_7_days', 'last_30_days', 'last_90_days', '', null]) expect(isAnalyticsPeriod(id)).toBe(false);
  });

  it('reads Today and Yesterday by the hour, This week and This month by the day', () => {
    expect(periodGranularity('today')).toBe('hour');
    expect(periodGranularity('yesterday')).toBe('hour');
    expect(periodGranularity('this_week')).toBe('day');
    expect(periodGranularity('this_month')).toBe('day');
  });
});

describe('narrowFilters, to a workspace', () => {
  const WORKSPACES = ['ws-1', 'ws-2'].map((id) => ({ workspace_id: id, workspace_name: id }));
  const directory = [
    { user_id: 'u-ann', user_email: 'ann@example.com', workspace_ids: ['ws-1'] },
    { user_id: 'u-bob', user_email: 'bob@example.com', workspace_ids: ['ws-1', 'ws-2'] },
  ];
  const base = { ...initialAnalyticsFilters(), workspaceId: 'ws-1' };

  it('lets a picked user go when the new workspace is not theirs', () => {
    expect(narrowFilters({ ...base, userId: 'u-ann' }, { workspaceId: 'ws-2' }, directory, WORKSPACES)).toMatchObject({
      workspaceId: 'ws-2',
      userId: ALL,
    });
  });

  it('keeps a picked user who is a member of the new workspace', () => {
    expect(narrowFilters({ ...base, userId: 'u-bob' }, { workspaceId: 'ws-2' }, directory, WORKSPACES).userId).toBe('u-bob');
  });

  it('keeps the user when every workspace is picked, and keeps "all users"', () => {
    expect(narrowFilters({ ...base, userId: 'u-ann' }, { workspaceId: ALL }, directory, WORKSPACES).userId).toBe('u-ann');
    expect(narrowFilters(base, { workspaceId: 'ws-2' }, directory, WORKSPACES).userId).toBe(ALL);
  });
});

describe('the platform cut to an organization (#2192)', () => {
  const users = [
    { user_id: 'u-ann', user_email: 'ann@example.com', workspace_ids: ['ws-1'], organization_ids: ['org-1'] },
    { user_id: 'u-bob', user_email: 'bob@example.com', workspace_ids: ['ws-2'], organization_ids: ['org-1', 'org-2'] },
  ];
  const directory = [
    { workspace_id: 'ws-1', workspace_name: 'Sales', organization_id: 'org-1' },
    { workspace_id: 'ws-2', workspace_name: 'Ops', organization_id: 'org-2' },
  ];
  const organizations = [
    { organization_id: 'org-1', organization_name: 'One', timezone: 'Europe/Paris' },
    { organization_id: 'org-2', organization_name: 'Two', timezone: 'America/New_York' },
  ];

  it("lets another organization's workspace and user go, and keeps its own", () => {
    const picked = filters({ workspaceId: 'ws-1', userId: 'u-ann' });
    expect(narrowFilters(picked, { organizationId: 'org-1' }, users, directory)).toEqual({ ...picked, organizationId: 'org-1' });
    expect(narrowFilters(picked, { organizationId: 'org-2' }, users, directory)).toEqual(filters({ organizationId: 'org-2' }));
    const bob = filters({ workspaceId: 'ws-1', userId: 'u-bob' });
    expect(narrowFilters(bob, { organizationId: 'org-2' }, users, directory)).toMatchObject({ workspaceId: ALL, userId: 'u-bob' });
    expect(narrowFilters(picked, { organizationId: ALL }, users, directory)).toEqual(picked);
  });

  it("reads the times in that organization's zone, or in the workspace's", () => {
    const read = { directory, organizations };
    expect(filteredTimeZone(filters(), read, 'UTC')).toBe('UTC');
    expect(filteredTimeZone(filters({ organizationId: 'org-1' }), read, 'UTC')).toBe('Europe/Paris');
    expect(filteredTimeZone(filters({ workspaceId: 'ws-2' }), read, 'UTC')).toBe('America/New_York');
    // An organization's own directory names none: its zone is the scope's.
    const own = { directory: [{ workspace_id: 'ws-1', workspace_name: 'Sales' }] };
    expect(filteredTimeZone(filters({ workspaceId: 'ws-1' }), own, 'Asia/Tokyo')).toBe('Asia/Tokyo');
    expect(filteredTimeZone(filters(), null, 'UTC')).toBe('UTC');
  });
});
