import { create } from 'zustand';
import { getApiUrl } from '@/lib/config';
import {
  FEATURE_LIST_TTL_MS,
  defineWorkspaceList,
  peekList,
  prefetchList,
  readList,
} from '@/lib/feature-list-cache';
import { onResourceSessionChange, pathUnder } from '@/lib/resource-cache';
import { authFetch } from './auth';
export interface AppItem {
  module_path: string;
  module_name?: string;
  app_name: string;
  app_id: string;
  category: string;
  name: string;
  description: string;
  url?: string | null;
  open_in?: 'embed' | 'new_tab';
  avatar_url?: string | null;
  icon_emoji?: string | null;
  demo_login?: string | null;
  demo_password?: string | null;
  version?: string | null;
  author?: string | null;
  license?: string | null;
  keywords?: string[];
  tier?: string | null;
  maintainer?: string | null;
  agent?: string | null;
  installed: boolean;
  portal_sign_in?: boolean;
  enabled?: boolean;
}

/** Calls under `/api/apps` that hand out a token for an app: they change no list. */
const APP_TOKEN_PATHS = new Set(['/api/apps/sso-token', '/api/apps/remote-grant', '/api/apps/access-token']);

/**
 * The apps a workspace offers (`GET /api/apps/?workspace_id=`), read by Home, the Apps page
 * and its panel, quick open, search and Settings › Apps: one answer for all of them.
 * Dropped by a module change (install, enable) and by any IAM change (what the caller may
 * open), never by the token calls an open app makes.
 */
export const APPS_LIST = defineWorkspaceList(
  'apps-list',
  FEATURE_LIST_TTL_MS.apps,
  (path) => (pathUnder(path, '/api/apps') && !APP_TOKEN_PATHS.has(path)) || pathUnder(path, '/api/modules'),
);

const appsUrl = (workspaceId: string) =>
  `${getApiUrl()}/api/apps/?workspace_id=${encodeURIComponent(workspaceId)}`;

const parseApps = (body: unknown): AppItem[] => {
  const apps = (body as { apps?: unknown } | null)?.apps;
  return Array.isArray(apps) ? (apps as AppItem[]) : [];
};

/** Warm the workspace's apps (rail hover on Home or Apps). */
export function prefetchApps(workspaceId: string): void {
  prefetchList(APPS_LIST, { workspaceId }, () => authFetch(appsUrl(workspaceId)));
}

interface AppsState {
  apps: AppItem[];
  /** True only while there is no list to show for the workspace (never during a background refresh). */
  loading: boolean;
  workspaceId: string | null;
  /** The last read's failure while a list is shown or not; cleared by the next answer. */
  error: string | null;

  /** Shows the list held at once; reads again when it is old, or on `force`. */
  fetchApps: (workspaceId: string, options?: { force?: boolean }) => Promise<void>;
}

export const useAppsStore = create<AppsState>()((set, get) => ({
  apps: [],
  loading: false,
  workspaceId: null,
  error: null,

  fetchApps: async (workspaceId, options) => {
    const params = { workspaceId };
    const held = peekList(APPS_LIST, params, parseApps);
    const switched = get().workspaceId !== workspaceId;
    if (held) set({ workspaceId, apps: held.data, loading: false, error: null });
    else if (switched) set({ workspaceId, apps: [], loading: true, error: null });
    if (held?.fresh && !options?.force) return;
    try {
      const response = await readList(APPS_LIST, params, () => authFetch(appsUrl(workspaceId)), {
        force: options?.force,
      });
      if (get().workspaceId !== workspaceId) return;
      if (!response.ok) {
        set({ apps: [], loading: false, error: response.statusText || `HTTP ${response.status}` });
        return;
      }
      const apps = parseApps(await response.json());
      if (get().workspaceId !== workspaceId) return;
      set({ apps, loading: false, error: null });
    } catch (error) {
      console.error('Failed to fetch apps:', error);
      if (get().workspaceId !== workspaceId) return;
      // A list already shown stays; with none, the empty list ends the loading.
      set((state) => ({ apps: held || !switched ? state.apps : [], loading: false, error: String(error) }));
    }
  },
}));

// Another identity: nothing of the previous one is shown.
onResourceSessionChange(() => useAppsStore.setState({ apps: [], loading: false, workspaceId: null, error: null }));
