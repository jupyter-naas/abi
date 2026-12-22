/**
 * Nexus Analytics: where a scope's analytics live in the API, and the query each read
 * sends. Pure, so the URLs are tested without a page.
 *
 * - Platform: `/api/admin/analytics/...`, every organization, filtered by `organization_id`,
 *   `workspace_id` and `user_id`.
 * - Organization: `/api/organizations/{org_id}/analytics/...`, filtered by `workspace_id`
 *   (one of the org's workspaces) and `user_id`.
 * - Workspace: `/api/workspaces/{workspace_id}/analytics/...`, filtered by `user_id` only.
 *
 * Each counts its members (the platform, each organization's); a platform admin may include the platform admins too
 * (`include_admins=true`).
 */
import type {
  AnalyticsGranularity,
  AnalyticsPeriod,
  UsersDirectoryEntry,
  WorkspacesDirectoryEntry,
  WorkspacesResponse,
} from './types';

export type AnalyticsScope =
  | { kind: 'platform' }
  | { kind: 'organization'; orgId: string }
  | { kind: 'workspace'; workspaceId: string };

/** No filter: every in-scope user, workspace or organization. */
export const ALL = 'all';

export interface AnalyticsFilters {
  period: AnalyticsPeriod;
  /** `ALL` or an in-scope member's `user_id`. */
  userId: string;
  /** `ALL` or one of the platform's organizations; ignored in the other scopes. */
  organizationId: string;
  /** `ALL` or one of the scope's workspaces; ignored in the workspace scope. */
  workspaceId: string;
  /** Count the platform admins too (a platform admin's toggle). */
  includeAdmins?: boolean;
}

/** The periods, in order; their names are `analytics.periods.<id>` in the catalog. */
export const ANALYTICS_PERIODS: { id: AnalyticsPeriod }[] = [
  { id: 'today' },
  { id: 'yesterday' },
  { id: 'this_week' },
  { id: 'this_month' },
];

export const DEFAULT_PERIOD: AnalyticsPeriod = 'today';

export function initialAnalyticsFilters(): AnalyticsFilters {
  return { period: DEFAULT_PERIOD, userId: ALL, organizationId: ALL, workspaceId: ALL, includeAdmins: false };
}

/** The workspaces the workspace filter offers: a picked organization's only. */
export function offeredWorkspaces(
  filters: AnalyticsFilters,
  workspaces: WorkspacesDirectoryEntry[]
): WorkspacesDirectoryEntry[] {
  if (filters.organizationId === ALL) return workspaces;
  return workspaces.filter((w) => w.organization_id === filters.organizationId);
}

/** The users the user filter offers: a picked organization's, a picked workspace's members. */
export function offeredUsers(filters: AnalyticsFilters, users: UsersDirectoryEntry[]): UsersDirectoryEntry[] {
  return users.filter(
    (u) =>
      (filters.organizationId === ALL || u.organization_ids?.includes(filters.organizationId)) &&
      (filters.workspaceId === ALL || u.workspace_ids.includes(filters.workspaceId))
  );
}

/**
 * The filters once an organization or a workspace is picked: a picked workspace or user the
 * lists no longer offer is let go. Back to `ALL`, everything is kept.
 */
export function narrowFilters(
  filters: AnalyticsFilters,
  picked: Partial<Pick<AnalyticsFilters, 'organizationId' | 'workspaceId'>>,
  users: UsersDirectoryEntry[],
  workspaces: WorkspacesDirectoryEntry[]
): AnalyticsFilters {
  const next = { ...filters, ...picked };
  if (Object.values(picked).every((id) => id === ALL)) return next;
  if (!offeredWorkspaces(next, workspaces).some((w) => w.workspace_id === next.workspaceId)) next.workspaceId = ALL;
  if (!offeredUsers(next, users).some((u) => u.user_id === next.userId)) next.userId = ALL;
  return next;
}

/**
 * The time zone the figures are read in: the scope's own, or, once the platform is cut to an
 * organization or to a workspace, that organization's (the server's rule).
 */
export function filteredTimeZone(
  filters: AnalyticsFilters,
  directory: Pick<WorkspacesResponse, 'directory' | 'organizations'> | null,
  scopeTimeZone: string
): string {
  const organizationId =
    filters.organizationId !== ALL
      ? filters.organizationId
      : directory?.directory.find((w) => w.workspace_id === filters.workspaceId)?.organization_id;
  const organization = directory?.organizations?.find((o) => o.organization_id === organizationId);
  return organization?.timezone ?? scopeTimeZone;
}

export function isAnalyticsPeriod(value: unknown): value is AnalyticsPeriod {
  return ANALYTICS_PERIODS.some((p) => p.id === value);
}

/** Today and Yesterday are hourly, This week and This month daily (the server's rule). */
export function periodGranularity(period: AnalyticsPeriod): AnalyticsGranularity {
  return period === 'today' || period === 'yesterday' ? 'hour' : 'day';
}

/** One key per scope: the access cache and the hooks' dependencies. */
export function analyticsScopeKey(scope: AnalyticsScope): string {
  if (scope.kind === 'platform') return 'platform';
  return scope.kind === 'organization' ? `organization:${scope.orgId}` : `workspace:${scope.workspaceId}`;
}

/** Whether the scope spans several workspaces (a Workspaces tab and a workspace filter). */
export function scopeHasWorkspaces(scope: AnalyticsScope): boolean {
  return scope.kind !== 'workspace';
}

/** Whether the scope spans several organizations (an organization filter). */
export function scopeHasOrganizations(scope: AnalyticsScope): boolean {
  return scope.kind === 'platform';
}

/** `/api/admin/analytics`, `/api/organizations/{id}/analytics` or `/api/workspaces/{id}/analytics`. */
export function analyticsBasePath(scope: AnalyticsScope): string {
  if (scope.kind === 'platform') return '/api/admin/analytics';
  return scope.kind === 'organization'
    ? `/api/organizations/${encodeURIComponent(scope.orgId)}/analytics`
    : `/api/workspaces/${encodeURIComponent(scope.workspaceId)}/analytics`;
}

/** The query of a read: the period, then the filters the scope takes. */
export function analyticsQuery(
  scope: AnalyticsScope,
  filters: AnalyticsFilters,
  extra?: Record<string, string>
): string {
  const params = new URLSearchParams();
  params.set('period', filters.period);
  if (scopeHasOrganizations(scope) && filters.organizationId && filters.organizationId !== ALL) {
    params.set('organization_id', filters.organizationId);
  }
  if (scopeHasWorkspaces(scope) && filters.workspaceId && filters.workspaceId !== ALL) {
    params.set('workspace_id', filters.workspaceId);
  }
  if (filters.userId && filters.userId !== ALL) params.set('user_id', filters.userId);
  if (filters.includeAdmins) params.set('include_admins', 'true');
  for (const [key, value] of Object.entries(extra ?? {})) params.set(key, value);
  return params.toString();
}

/**
 * The URL of one read: `path` is the endpoint under the scope's base (`/overview`,
 * `/users/{user_id}`…); without filters, no query (`/access`).
 */
export function analyticsUrl(
  scope: AnalyticsScope,
  path: string,
  filters?: AnalyticsFilters,
  extra?: Record<string, string>
): string {
  const base = `${analyticsBasePath(scope)}${path.startsWith('/') ? path : `/${path}`}`;
  if (!filters) return base;
  const query = analyticsQuery(scope, filters, extra);
  return query ? `${base}?${query}` : base;
}
