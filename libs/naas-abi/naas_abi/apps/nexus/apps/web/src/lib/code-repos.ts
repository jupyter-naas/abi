import { matchesSearch } from '@/app/settings/lib/search';
import {
  FEATURE_LIST_TTL_MS,
  defineWorkspaceList,
  peekList,
  prefetchList,
  readList,
} from '@/lib/feature-list-cache';
import { pathUnder, type ReadOptions } from '@/lib/resource-cache';
import { authFetch } from '@/stores/auth';

/** A repository, as the API lists it. */
export interface CodeRepo {
  /** `owner/name`. */
  repo_id: string;
  name: string;
  default_branch: string;
  clone_url: string;
  description: string;
  private: boolean;
  empty: boolean;
  updated_at: string | null;
}

/** The repositories whose id and description hold every word of `query`; all of them without one. */
export function filterCodeRepos(repos: CodeRepo[], query: string): CodeRepo[] {
  return repos.filter((r) => matchesSearch([r.repo_id, r.description], query));
}

/**
 * A workspace's code repositories (`GET /api/coding-environments/repos?workspace_id=`), read
 * by the Code panel, the repositories page and each repository's pages: one answer per
 * workspace on the resource cache (`lib/feature-list-cache.ts`).
 *
 * Dropped by a repository created (or deleted) under `/api/coding-environments/repos` and by
 * the default repository changing. A push from a sandbox changes a repository's `empty` and
 * branches without going through this tab: a repository's own pages read with `force`
 * (callers at the same time still share one request), the lists do not.
 */
export const CODE_REPOS = defineWorkspaceList(
  'code-repos',
  FEATURE_LIST_TTL_MS.codeRepos,
  (path) => pathUnder(path, '/api/coding-environments/repos') || path === '/api/coding-environments/default-repo',
);

const reposUrl = (workspaceId: string) => `/api/coding-environments/repos?workspace_id=${encodeURIComponent(workspaceId)}`;
const asRows = (body: unknown): CodeRepo[] => (Array.isArray(body) ? (body as CodeRepo[]) : []);

/** The repositories held for the workspace (any age, no request); null when none is held. */
export function peekCodeRepos(workspaceId: string): { data: CodeRepo[]; fresh: boolean } | null {
  return workspaceId ? peekList(CODE_REPOS, { workspaceId }, asRows) : null;
}

/** `GET /api/coding-environments/repos`, shared by every caller. */
export function readCodeRepos(workspaceId: string, options?: ReadOptions): Promise<Response> {
  return readList(CODE_REPOS, { workspaceId }, () => authFetch(reposUrl(workspaceId)), options);
}

/** Warm the repositories (rail hover on Code). */
export function prefetchCodeRepos(workspaceId: string): void {
  if (workspaceId) prefetchList(CODE_REPOS, { workspaceId }, () => authFetch(reposUrl(workspaceId)));
}
