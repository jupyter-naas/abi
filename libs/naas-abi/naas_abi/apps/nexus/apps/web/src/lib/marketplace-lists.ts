import {
  FEATURE_LIST_TTL_MS,
  defineWorkspaceList,
  peekList,
  prefetchList,
  readList,
} from '@/lib/feature-list-cache';
import { getApiUrl } from '@/lib/config';
import { pathUnder, type ReadOptions } from '@/lib/resource-cache';
import { authFetch } from '@/stores/auth';

/**
 * The Marketplace page's reads, per workspace, on the resource cache
 * (`lib/feature-list-cache.ts`): the modules (`GET /api/modules/`) and the page's
 * configuration (`GET /api/modules/config`). Dropped by any change under `/api/modules`
 * (an install, a configuration saved) and by any IAM change.
 */
const changesModules = (path: string) => pathUnder(path, '/api/modules');

export const MARKETPLACE_MODULES = defineWorkspaceList('marketplace-modules', FEATURE_LIST_TTL_MS.marketplace, changesModules);
export const MARKETPLACE_CONFIG = defineWorkspaceList('marketplace-config', FEATURE_LIST_TTL_MS.marketplace, changesModules);

const query = (workspaceId: string) => `workspace_id=${encodeURIComponent(workspaceId)}`;
const modulesUrl = (workspaceId: string) => `${getApiUrl()}/api/modules/?${query(workspaceId)}`;
const configUrl = (workspaceId: string) => `${getApiUrl()}/api/modules/config?${query(workspaceId)}`;

/** The modules held for the workspace (any age, no request); null when none is held. */
export function peekMarketplaceModules<T>(workspaceId: string): { data: T; fresh: boolean } | null {
  return workspaceId ? peekList(MARKETPLACE_MODULES, { workspaceId }, (body) => body as T) : null;
}

/** The configuration held for the workspace (any age, no request); null when none is held. */
export function peekMarketplaceConfig<T>(workspaceId: string): { data: T; fresh: boolean } | null {
  return workspaceId ? peekList(MARKETPLACE_CONFIG, { workspaceId }, (body) => body as T) : null;
}

export function readMarketplaceModules(workspaceId: string, options?: ReadOptions): Promise<Response> {
  return readList(MARKETPLACE_MODULES, { workspaceId }, () => authFetch(modulesUrl(workspaceId)), options);
}

export function readMarketplaceConfig(workspaceId: string, options?: ReadOptions): Promise<Response> {
  return readList(MARKETPLACE_CONFIG, { workspaceId }, () => authFetch(configUrl(workspaceId)), options);
}

/** Warm the Marketplace (rail hover). */
export function prefetchMarketplace(workspaceId: string): void {
  if (!workspaceId) return;
  prefetchList(MARKETPLACE_MODULES, { workspaceId }, () => authFetch(modulesUrl(workspaceId)));
  prefetchList(MARKETPLACE_CONFIG, { workspaceId }, () => authFetch(configUrl(workspaceId)));
}
