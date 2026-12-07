export type FeatureKey =
  | 'maps'
  | 'chat'
  | 'files'
  | 'agents'
  | 'skills'
  | 'apps'
  | 'marketplace'
  | 'search'
  | 'ontology'
  | 'graph'
  | 'datasets'
  | 'code'
  | 'slides'
  | 'documents'
  | 'sheets'
  | 'tasks'
  | 'work'
  | 'orchestrations'
  | 'agent_session'
  | 'vectors'
  | 'settings'
  | 'settings.workspace'
  | 'settings.organization';

export type WorkspaceFeatureFlags = Partial<Record<FeatureKey, boolean>>;

export const FEATURE_KEYS: FeatureKey[] = [
  'maps',
  'chat',
  'files',
  'agents',
  'skills',
  'apps',
  'marketplace',
  'search',
  'ontology',
  'graph',
  'datasets',
  'code',
  'slides',
  'documents',
  'sheets',
  'tasks',
  'work',
  'orchestrations',
  'agent_session',
  'vectors',
  'settings',
  'settings.workspace',
  'settings.organization',
];

// Features that are OFF by default for every role and only turn on when a
// deployment enables them in nexus_config.feature_flags. Kept out of the
// owner/admin "everything" baseline so the default state is disabled.
// `agent_session` is the API's key of the same name: it ships off, and the platform admin
// offers it (Platform settings › Access › Features); the workspace's flags then turn it on.
// `work` (the Work pages) is the API's key of the same name, off the same way.
const OPT_IN_FEATURES: FeatureKey[] = ['code', 'agent_session', 'work'];

const DEFAULT_ROLE_BASELINE: Record<string, FeatureKey[]> = {
  owner: FEATURE_KEYS.filter((f) => !OPT_IN_FEATURES.includes(f)),
  admin: FEATURE_KEYS.filter((f) => !OPT_IN_FEATURES.includes(f)),
  member: ['maps', 'chat', 'files', 'datasets', 'vectors', 'skills', 'slides', 'documents', 'sheets'],
  viewer: ['maps', 'chat', 'files', 'datasets', 'vectors', 'skills', 'slides', 'documents', 'sheets'],
};

const FEATURE_FALLBACK_ROUTE: Record<FeatureKey, string> = {
  maps: '/maps',
  chat: '/chat',
  files: '/files',
  agents: '/settings/agents',
  skills: '/chat',
  apps: '/apps',
  marketplace: '/marketplace',
  search: '/search',
  ontology: '/ontology',
  graph: '/graph',
  datasets: '/datasets',
  code: '/code',
  slides: '/slides',
  documents: '/documents',
  sheets: '/sheets',
  tasks: '/tasks',
  work: '/work',
  orchestrations: '/orchestrations',
  agent_session: '/agent-sessions',
  vectors: '/vectors',
  settings: '/settings',
  'settings.workspace': '/settings',
  'settings.organization': '/organization',
};

export function mergeFeatureFlags(role?: string, workspaceFlags?: WorkspaceFeatureFlags): Record<FeatureKey, boolean> {
  const baseline = new Set(DEFAULT_ROLE_BASELINE[role || ''] || []);
  const resolved = Object.fromEntries(
    FEATURE_KEYS.map((feature) => [feature, baseline.has(feature)])
  ) as Record<FeatureKey, boolean>;

  if (!workspaceFlags) {
    return resolved;
  }

  for (const feature of FEATURE_KEYS) {
    if (typeof workspaceFlags[feature] === 'boolean') {
      resolved[feature] = Boolean(workspaceFlags[feature]);
    }
  }
  return resolved;
}

export function isFeatureEnabled(params: {
  feature: FeatureKey;
  role?: string;
  workspaceFlags?: WorkspaceFeatureFlags;
}): boolean {
  if (!FEATURE_KEYS.includes(params.feature)) {
    return false;
  }
  const resolved = mergeFeatureFlags(params.role, params.workspaceFlags);
  return resolved[params.feature] === true;
}

function pathWithoutQuery(pathname: string): string {
  return pathname.split(/[?#]/)[0];
}

export function getFeatureForWorkspacePath(pathname: string): FeatureKey | null {
  const parts = pathWithoutQuery(pathname).split('/').filter(Boolean);
  const workspaceIndex = parts.indexOf('workspace');
  if (workspaceIndex < 0 || parts.length <= workspaceIndex + 2) {
    return null;
  }

  const firstSegment = parts[workspaceIndex + 2];
  if (firstSegment === 'maps') {
    return 'maps';
  }
  if (firstSegment === 'chat') {
    return 'chat';
  }
  if (firstSegment === 'files') {
    return 'files';
  }
  if (firstSegment === 'search') {
    return 'search';
  }
  if (firstSegment === 'ontology') {
    return 'ontology';
  }
  if (firstSegment === 'graph') {
    return 'graph';
  }
  if (firstSegment === 'datasets') {
    return 'datasets';
  }
  if (firstSegment === 'vectors') {
    return 'vectors';
  }
  if (firstSegment === 'code' || firstSegment === 'ide' || firstSegment === 'lab') {
    return 'code';
  }
  if (firstSegment === 'slides') {
    return 'slides';
  }
  if (firstSegment === 'documents') {
    return 'documents';
  }
  if (firstSegment === 'sheets') {
    return 'sheets';
  }
  if (firstSegment === 'tasks') {
    return 'tasks';
  }
  if (firstSegment === 'work') {
    return 'work';
  }
  if (firstSegment === 'orchestrations') {
    return 'orchestrations';
  }
  if (firstSegment === 'agent-sessions') {
    return 'agent_session';
  }
  if (firstSegment === 'apps') {
    return 'apps';
  }
  if (firstSegment === 'marketplace') {
    return 'marketplace';
  }
  if (firstSegment === 'settings' && parts[workspaceIndex + 3] === 'agents') {
    return 'agents';
  }
  if (firstSegment === 'settings' && parts[workspaceIndex + 3] === 'skills') {
    return 'skills';
  }
  if (firstSegment === 'settings') {
    return 'settings.workspace';
  }
  if (firstSegment === 'organization') {
    return 'settings.organization';
  }
  if (firstSegment === 'help') {
    return 'settings';
  }

  return null;
}

/** Surfaces that need the agent catalog (chat and agent settings). Apps does not. */
export function pathNeedsAgentCatalog(pathname: string | null | undefined): boolean {
  const feature = getFeatureForWorkspacePath(pathname || '');
  return (
    feature === 'chat' ||
    feature === 'agents' ||
    feature === 'slides' ||
    feature === 'documents'
  );
}

/** Graph export toasts are only meaningful on graph routes. */
export function pathNeedsGraphExport(pathname: string | null | undefined): boolean {
  return getFeatureForWorkspacePath(pathname || '') === 'graph';
}

/**
 * The feature a route needs to be opened: its section's, except the Apps page.
 * Opening an app is that app's module scope, which the API checks (the page lists
 * only the apps the caller may open); the "apps" feature is the app projects
 * (`/apps/p/<slug>`) and the settings. The workspace's settings are the settings layout's
 * to open (`useWorkspaceSettingsAccess`: the role there, else a Roles & permissions section
 * IAM shows), so a member an admin gave an `iam:` right opens Roles & permissions without the
 * settings feature, and a member with neither is told so on every settings page.
 * Help is every member's, whatever features they hold.
 */
export function getGatingFeatureForWorkspacePath(pathname: string): FeatureKey | null {
  const feature = getFeatureForWorkspacePath(pathname);
  const parts = pathWithoutQuery(pathname).split('/').filter(Boolean);
  const workspaceIndex = parts.indexOf('workspace');
  if (parts[workspaceIndex + 2] === 'help') {
    return null;
  }
  if (feature === 'settings.workspace') {
    // The settings layout decides, with the role and IAM (`useWorkspaceSettingsAccess`).
    return null;
  }
  if (feature !== 'apps') return feature;
  return parts[workspaceIndex + 3] === 'p' ? 'apps' : null;
}

export function isWorkspacePathAllowed(params: {
  pathname: string;
  role?: string;
  workspaceFlags?: WorkspaceFeatureFlags;
}): boolean {
  const feature = getGatingFeatureForWorkspacePath(params.pathname);
  if (!feature) {
    return true;
  }
  return isFeatureEnabled({
    feature,
    role: params.role,
    workspaceFlags: params.workspaceFlags,
  });
}

export function getFirstAllowedWorkspacePath(params: {
  workspaceId: string;
  role?: string;
  workspaceFlags?: WorkspaceFeatureFlags;
}): string {
  const resolved = mergeFeatureFlags(params.role, params.workspaceFlags);
  const priority: FeatureKey[] = ['chat', 'maps', 'files', 'datasets', 'search', 'ontology', 'graph', 'agents', 'apps', 'marketplace', 'settings.workspace', 'settings.organization', 'settings'];

  for (const feature of priority) {
    if (resolved[feature]) {
      return `/workspace/${params.workspaceId}${FEATURE_FALLBACK_ROUTE[feature]}`;
    }
  }

  return `/workspace/${params.workspaceId}/chat`;
}

/** Where picking another workspace lands: its Home, which every workspace has. */
export function getWorkspaceHomePath(workspaceId: string): string {
  return `/workspace/${workspaceId}/home`;
}

/**
 * Destination when the current URL must move to another workspace (e.g. an
 * unknown workspace in the URL falls back to the first one).
 *
 * Stays on the same product surface (apps stays apps) and drops resource ids
 * (a chat thread, an opened app) that belong to the previous workspace.
 * If the target workspace does not enable that surface, falls back to its
 * first allowed route.
 */
export function getWorkspaceSwitchPath(params: {
  pathname: string;
  targetWorkspaceId: string;
  role?: string;
  workspaceFlags?: WorkspaceFeatureFlags;
}): string {
  const feature = getGatingFeatureForWorkspacePath(params.pathname);
  if (feature) {
    if (
      isFeatureEnabled({
        feature,
        role: params.role,
        workspaceFlags: params.workspaceFlags,
      })
    ) {
      return `/workspace/${params.targetWorkspaceId}${FEATURE_FALLBACK_ROUTE[feature]}`;
    }
    return getFirstAllowedWorkspacePath({
      workspaceId: params.targetWorkspaceId,
      role: params.role,
      workspaceFlags: params.workspaceFlags,
    });
  }

  const suffix = workspacePathSuffix(params.pathname);
  if (suffix) {
    return `/workspace/${params.targetWorkspaceId}${suffix}`;
  }

  return getFirstAllowedWorkspacePath({
    workspaceId: params.targetWorkspaceId,
    role: params.role,
    workspaceFlags: params.workspaceFlags,
  });
}

function workspacePathSuffix(pathname: string): string | null {
  const parts = pathWithoutQuery(pathname).split('/').filter(Boolean);
  const workspaceIndex = parts.indexOf('workspace');
  if (workspaceIndex < 0 || parts.length <= workspaceIndex + 2) {
    return null;
  }
  return `/${parts.slice(workspaceIndex + 2).join('/')}`;
}
