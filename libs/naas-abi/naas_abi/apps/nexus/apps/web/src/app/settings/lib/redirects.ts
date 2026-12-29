/**
 * Old Platform Settings and System links, and where they go now. No React here:
 * src/proxy.ts calls it before anything else.
 */
import { PLATFORM_ACCESS_PATH, oldAccessRedirect, platformRolesRedirect } from '@/components/access/access-paths';
import {
  ACTIVITY_VIEWS,
  RENAMED_SYSTEM_VIEWS,
  SYSTEM_PATH,
  legacyDataPath,
  legacySystemTabPath,
  OLD_AUDIT_PATH,
  movedActivityPath,
  movedAuditPath,
  movedRequestsPath,
  movedTracesPath,
  systemViewPath,
} from '../system/system-tabs';
import { PLATFORM_ANALYTICS_PATH } from '../analytics/analytics-path';
import { PLATFORM_DRIVES_PATH } from '../drives/drives-model';
import { PLATFORM_FEATURE_PAGES, isPlatformFeaturePath } from '../features/features-paths';
import { PLATFORM_GENERAL_PATH } from '../general/general-model';
import { PLATFORM_ANNOUNCEMENTS_PATH } from '../announcements/announcements-path';
import { PLATFORM_LANGUAGE_PATH } from '../language/language-path';
import { PLATFORM_ORGANIZATIONS_PATH } from '../organizations/organizations-model';
import { PLATFORM_THEME_PATH } from '../theme/theme-model';
import { PLATFORM_USERS_PATH } from '../users/users-model';
import { SECTION_PATHS } from './service-pages';
import {
  LEGACY_WORKSPACE_SETTINGS_SLUGS,
  PLATFORM_TABLES_PATH,
  tableFromLegacySlug,
} from './tables';

/** Modules & features, removed with the sets: what a user may use is policies' alone. */
const OLD_MODULES_PATH = '/settings/modules';

/** Access › Datasets and Vectors, the detail of a feature: under Features now (#1911). */
const MOVED_TO_FEATURES: ReadonlyMap<string, string> = new Map([
  [`${PLATFORM_ACCESS_PATH}/datasets`, PLATFORM_FEATURE_PAGES.datasets],
  [`${PLATFORM_ACCESS_PATH}/vectors`, PLATFORM_FEATURE_PAGES.vectors],
]);

/** The platform's old Roles & permissions (`oldAccessRedirect` sends it to Access). */
const OLD_ROLES = /^\/settings\/roles(?:\/.*)?$/;

/** The Console, whose pages are the Platform tab's again. */
const OLD_CONSOLE_PATH = '/settings/console';

/** The first segments under /settings that Platform Settings serves, from its section paths. */
export const PLATFORM_SETTINGS_SECTIONS: readonly string[] = [
  PLATFORM_GENERAL_PATH,
  PLATFORM_THEME_PATH,
  PLATFORM_LANGUAGE_PATH,
  PLATFORM_ANNOUNCEMENTS_PATH,
  PLATFORM_TABLES_PATH,
  SECTION_PATHS.system,
  SECTION_PATHS.activity,
  SECTION_PATHS.resources,
  SECTION_PATHS.data,
  PLATFORM_ORGANIZATIONS_PATH,
  PLATFORM_USERS_PATH,
  PLATFORM_ANALYTICS_PATH,
  PLATFORM_ACCESS_PATH,
  PLATFORM_DRIVES_PATH,
].map((path) => path.split('/')[2]);

// `/workspace/<id>/admin/...`, also behind an org's `/org/<slug>` prefix.
const WORKSPACE_ADMIN = /^(?:\/org\/[^/]+)?\/workspace\/[^/]+\/admin\/(system|events)(?:\/.*)?$/;
// `/settings/system/<view>[/...]`: Data, Live traffic and Events were System pages.
const OLD_SYSTEM_PAGE = /^\/settings\/system\/([^/]+)\/?$/;
// `/settings/activity/{traffic,traces}`: Activity pages until Traces moved to System (#1872).
const OLD_ACTIVITY_TRACES = /^\/settings\/activity\/(traffic|traces)\/?$/;
// `/settings/activity/{events,event-store}`: the Activity pages before they were one (#1871).
const OLD_ACTIVITY_PAGE = /^\/settings\/activity\/(events|event-store)\/?$/;
// `/settings/activity/log`: the Activity log, Requests since (#1873).
const OLD_ACTIVITY_LOG = /^\/settings\/activity\/log\/?$/;
// `/settings/<table slug>[/<row id>]`, the table pages before the Nexus tables page.
const OLD_TABLE_PAGE = /^\/settings\/([A-Za-z0-9_]+)(\/.*)?$/;
// `/settings/users/<row id>`, a row of the users table before Users was a page of its own. A
// row's id is `user-<hex>`; an IAM user's (a person's page there now) is `usr_<…>`.
const OLD_USERS_ROW = /^\/settings\/users\/(user-[^/]+)$/;

/**
 * Where an old link goes, with its query, or null when the path is not an old one:
 * - `/settings/roles?section=…` (Roles & permissions, split up) → the page of Access it opened,
 *   People & roles to Users (`components/access/access-paths.ts`, `oldAccessRedirect`);
 * - `/workspace/<id>/admin/system?tab=<tab>` → that System page (Access: Platform › Access);
 * - `/workspace/<id>/admin/events` → the Activity page;
 * - `/settings/system/access` → Platform › Access;
 * - `/settings/system/data?service=<name>` → that service's page;
 * - `/settings/system/events` → the Activity page (`/settings/activity`);
 * - `/settings/activity/events` → the Activity page, `/settings/activity/event-store` → its
 *   Types (or the event its `item` named), their query kept (#1871);
 * - `/settings/activity/log` (the Activity log) → Requests, its actor and event kept (#1873);
 * - `/settings/system/traffic`, `/settings/activity/traffic` (Live traffic) → Traces' Live mode,
 *   `/settings/activity/traces` → Traces under System, their query kept;
 * - `/settings/system/jobs` → `/settings/system/orchestrations` (renamed);
 * - `/settings/modules` (Modules & features, removed) → Platform › Access;
 * - `/settings/console` (the Console, removed) → `/settings`;
 * - `/settings/access/{datasets,vectors}` → `/settings/features/{datasets,vectors}`, the query kept;
 * - `/settings/access/audit` (Access › Audit, removed, #1862), `/settings/roles?section=audit` →
 *   Activity's Events under its Administration filter (`?view=events&scope=admin`), the query kept;
 * - `/settings/<table>[/<row id>]` → `/settings/tables/<table>[/<row id>]` (`<name>_table`
 *   was the slug of a table named like a legacy workspace settings path);
 * - `/settings/users/user-<hex>` (a users row) → `/settings/tables/users/<row id>`
 *   (`/settings/users/<IAM id>` is a person's page).
 */
export function platformSettingsRedirect(pathname: string, search = ''): string | null {
  const params = new URLSearchParams(search);
  const query = params.toString() ? `?${params.toString()}` : '';

  const feature = MOVED_TO_FEATURES.get(pathname.replace(/\/$/, ''));
  if (feature) return `${feature}${query}`;

  // Access › Audit, removed (#1862), and an old Roles & permissions link to it: Activity's
  // Administration filter.
  if (
    pathname.replace(/\/$/, '') === OLD_AUDIT_PATH ||
    (OLD_ROLES.test(pathname) && params.get('section') === 'audit')
  ) {
    return movedAuditPath(params);
  }

  const roles = oldAccessRedirect(pathname, search);
  if (roles) return roles;

  const admin = WORKSPACE_ADMIN.exec(pathname);
  if (admin) {
    return admin[1] === 'system' ? legacySystemTabPath(params) : `${systemViewPath('events')}${query}`;
  }

  for (const old of [`${SYSTEM_PATH}/access`, OLD_MODULES_PATH]) {
    if (pathname === old || pathname.startsWith(`${old}/`)) return platformRolesRedirect(params);
  }
  if (pathname === OLD_CONSOLE_PATH || pathname.startsWith(`${OLD_CONSOLE_PATH}/`)) return '/settings';

  const activityTraces = OLD_ACTIVITY_TRACES.exec(pathname)?.[1];
  if (activityTraces === 'traffic' || activityTraces === 'traces') return movedTracesPath(activityTraces, params);

  const activityPage = OLD_ACTIVITY_PAGE.exec(pathname)?.[1];
  if (activityPage === 'events' || activityPage === 'event-store') return movedActivityPath(activityPage, params);
  if (OLD_ACTIVITY_LOG.test(pathname)) return movedRequestsPath(params);

  const systemPage = OLD_SYSTEM_PAGE.exec(pathname)?.[1];
  if (systemPage === 'data') return legacyDataPath(params);
  if (systemPage === 'traffic') return movedTracesPath('traffic', params);
  const renamed = systemPage && Object.hasOwn(RENAMED_SYSTEM_VIEWS, systemPage) ? RENAMED_SYSTEM_VIEWS[systemPage] : null;
  if (renamed) return `${systemViewPath(renamed)}${query}`;
  const activity = ACTIVITY_VIEWS.find((view) => view === systemPage);
  if (activity) return `${systemViewPath(activity)}${query}`;

  const usersRow = OLD_USERS_ROW.exec(pathname);
  if (usersRow) return `${PLATFORM_TABLES_PATH}/users/${usersRow[1]}${query}`;

  const table = OLD_TABLE_PAGE.exec(pathname);
  if (table) {
    const [, slug, rest = ''] = table;
    if (PLATFORM_SETTINGS_SECTIONS.includes(slug) || LEGACY_WORKSPACE_SETTINGS_SLUGS.includes(slug)) {
      return null;
    }
    return `${PLATFORM_TABLES_PATH}/${tableFromLegacySlug(slug)}${rest}${query}`;
  }
  return null;
}

/** Whether Platform Settings serves this path (it is never a legacy workspace link). */
export function isPlatformSettingsPath(pathname: string): boolean {
  if (pathname === '/settings' || pathname === '/settings/') return true;
  if (isPlatformFeaturePath(pathname)) return true;
  return PLATFORM_SETTINGS_SECTIONS.some(
    (section) => pathname === `/settings/${section}` || pathname.startsWith(`/settings/${section}/`)
  );
}
