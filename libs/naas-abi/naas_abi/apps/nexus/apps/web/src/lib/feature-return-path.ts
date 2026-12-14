/**
 * The last page of each workspace feature (sessionStorage, per workspace), so the rail
 * and the other entry points reopen a feature where the user left it in this tab, the
 * way the dock's Settings reopens the last Settings page (`settings-scope-path`).
 * Nothing remembered (a new tab, a new user): the feature's default page.
 */
import {
  getFeatureForWorkspacePath,
  isWorkspacePathAllowed,
  type FeatureKey,
  type WorkspaceFeatureFlags,
} from '@/lib/feature-access';

const PREFIX = 'nexus-feature-return-path';
// The memories this one replaced: still cleared at sign-out.
const LEGACY_PREFIXES = ['ontology-route:', 'nexus.apps.last_open.'];
// Settings keep their own memory (`settings-scope-path`).
const NOT_REMEMBERED: readonly FeatureKey[] = [
  'settings',
  'settings.workspace',
  'settings.organization',
  'agents',
  'skills',
];
const WORKSPACE_ROUTE = /^\/workspace\/([^/?#]+)\/[^?#]/;

function key(workspaceId: string, feature: FeatureKey): string {
  return `${PREFIX}:${workspaceId}:${feature}`;
}

/** The workspace and the feature ``route`` is a page of, if a remembered one. */
function routeTarget(route: string): { workspaceId: string; feature: FeatureKey } | null {
  const workspaceId = WORKSPACE_ROUTE.exec(route)?.[1];
  const feature = getFeatureForWorkspacePath(route);
  if (!workspaceId || !feature || NOT_REMEMBERED.includes(feature)) return null;
  return { workspaceId, feature };
}

function isRouteOf(route: string, workspaceId: string, feature: FeatureKey): boolean {
  const target = routeTarget(route);
  return !!target && target.workspaceId === workspaceId && target.feature === feature;
}

/** Keeps ``route`` (query included) as ``feature``'s last page in ``workspaceId``, if it is one. */
export function rememberFeaturePath(workspaceId: string, feature: FeatureKey, route: string): void {
  if (!isRouteOf(route, workspaceId, feature)) return;
  try {
    window.sessionStorage.setItem(key(workspaceId, feature), route);
  } catch {
    // Storage blocked: features open their default page.
  }
}

/** Keeps ``route`` as the last page of the workspace feature it belongs to, if any. */
export function rememberFeatureRoute(route: string): void {
  const target = routeTarget(route);
  if (target) rememberFeaturePath(target.workspaceId, target.feature, route);
}

/**
 * ``feature``'s last page in ``workspaceId``, else ``fallback``. A page ``canOpen`` refuses
 * (a feature turned off since) is not reopened.
 */
export function featureReturnPath(
  workspaceId: string,
  feature: FeatureKey,
  fallback: string,
  canOpen?: (route: string) => boolean,
): string {
  try {
    const route = window.sessionStorage.getItem(key(workspaceId, feature));
    if (route && isRouteOf(route, workspaceId, feature) && (!canOpen || canOpen(route))) return route;
  } catch {
    // Storage blocked.
  }
  return fallback;
}

/**
 * Where an entry point to a feature opens: its last page in that workspace, else
 * ``defaultPath`` (the feature's top). With ``access`` (the caller's role and the
 * workspace's flags), a page the caller may no longer open falls back to the top too.
 * A path that is no feature's (Home, Settings) is returned as is.
 */
export function featureEntryPath(
  defaultPath: string,
  access?: { role?: string; workspaceFlags?: WorkspaceFeatureFlags },
): string {
  const target = routeTarget(defaultPath);
  if (!target) return defaultPath;
  const canOpen = access
    ? (route: string) => isWorkspacePathAllowed({ pathname: route, ...access })
    : undefined;
  return featureReturnPath(target.workspaceId, target.feature, defaultPath, canOpen);
}

/** At sign-out: the next person to sign in on this tab starts from the default pages. */
export function forgetFeaturePaths(): void {
  try {
    const storage = window.sessionStorage;
    const prefixes = [`${PREFIX}:`, ...LEGACY_PREFIXES];
    for (let index = storage.length - 1; index >= 0; index -= 1) {
      const name = storage.key(index);
      if (name && prefixes.some((prefix) => name.startsWith(prefix))) storage.removeItem(name);
    }
  } catch {
    // Storage blocked.
  }
}
