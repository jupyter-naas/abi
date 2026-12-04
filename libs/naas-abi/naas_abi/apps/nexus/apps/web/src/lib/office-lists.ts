import type { OfficeKindId } from '@/components/office/office-kinds';
import {
  FEATURE_LIST_TTL_MS,
  defineWorkspaceList,
  peekList,
  prefetchList,
  readList,
  type WorkspaceListParams,
} from '@/lib/feature-list-cache';
import { invalidateResource, pathUnder, type ReadOptions, type ResourcePolicy } from '@/lib/resource-cache';
import { authFetch } from '@/stores/auth';

/**
 * The Office galleries' lists, per kind (Slides, Documents, Sheets) and workspace: the items
 * (`GET /api/{kind}/projects`), read by the gallery, its sidebar tree and search, and the
 * seed templates (`GET /api/{kind}/templates`). On the resource cache, stale-while-revalidate
 * (`lib/feature-list-cache.ts`).
 *
 * The items are dropped by any change under `/api/{kind}/projects` (create, rename, archive,
 * a save, a template applied, a slide inserted...) but the sidecar's `POST .../runtime`, which
 * an open item makes and which changes no list; and by Abi's writes from the chat, which
 * reach this tab as the kind's update event (`invalidateOfficeProjects`, called where the
 * event is dispatched).
 */

const changesProjects = (kind: OfficeKindId) => (path: string) =>
  pathUnder(path, `/api/${kind}/projects`) && !path.endsWith('/runtime');

const PROJECTS: Record<OfficeKindId, ResourcePolicy<WorkspaceListParams>> = {
  slides: defineWorkspaceList('slides-projects', FEATURE_LIST_TTL_MS.officeProjects, changesProjects('slides')),
  documents: defineWorkspaceList('documents-projects', FEATURE_LIST_TTL_MS.officeProjects, changesProjects('documents')),
  sheets: defineWorkspaceList('sheets-projects', FEATURE_LIST_TTL_MS.officeProjects, changesProjects('sheets')),
};

const changesTemplates = (kind: OfficeKindId) => (path: string) => pathUnder(path, `/api/${kind}/templates`);

const TEMPLATES: Record<OfficeKindId, ResourcePolicy<WorkspaceListParams>> = {
  slides: defineWorkspaceList('slides-templates', FEATURE_LIST_TTL_MS.officeTemplates, changesTemplates('slides')),
  documents: defineWorkspaceList('documents-templates', FEATURE_LIST_TTL_MS.officeTemplates, changesTemplates('documents')),
  sheets: defineWorkspaceList('sheets-templates', FEATURE_LIST_TTL_MS.officeTemplates, changesTemplates('sheets')),
};

const query = (workspaceId: string) => `workspace_id=${encodeURIComponent(workspaceId)}`;
const projectsUrl = (kind: OfficeKindId, workspaceId: string) => `/api/${kind}/projects?${query(workspaceId)}`;
const templatesUrl = (kind: OfficeKindId, workspaceId: string) => `/api/${kind}/templates?${query(workspaceId)}`;

const asRows = <T,>(body: unknown): T[] => (Array.isArray(body) ? (body as T[]) : []);

/** The items held for the workspace (any age, no request); null when none is held. */
export function peekOfficeProjects<T>(kind: OfficeKindId, workspaceId: string): { data: T[]; fresh: boolean } | null {
  return workspaceId ? peekList(PROJECTS[kind], { workspaceId }, asRows<T>) : null;
}

/** The templates held for the workspace (any age, no request); null when none is held. */
export function peekOfficeTemplates<T>(kind: OfficeKindId, workspaceId: string): { data: T[]; fresh: boolean } | null {
  return workspaceId ? peekList(TEMPLATES[kind], { workspaceId }, asRows<T>) : null;
}

/** `GET /api/{kind}/projects`, shared by every caller (fresh from memory, else one request). */
export function readOfficeProjects(kind: OfficeKindId, workspaceId: string, options?: ReadOptions): Promise<Response> {
  return readList(PROJECTS[kind], { workspaceId }, () => authFetch(projectsUrl(kind, workspaceId)), options);
}

/** `GET /api/{kind}/templates`, shared by every caller. */
export function readOfficeTemplates(kind: OfficeKindId, workspaceId: string, options?: ReadOptions): Promise<Response> {
  return readList(TEMPLATES[kind], { workspaceId }, () => authFetch(templatesUrl(kind, workspaceId)), options);
}

/** Abi (or another client) wrote an item: every workspace's items of the kind are read again. */
export function invalidateOfficeProjects(kind: OfficeKindId): void {
  invalidateResource(PROJECTS[kind]);
}

/** Warm a gallery (rail hover): its items and templates. */
export function prefetchOfficeLists(kind: OfficeKindId, workspaceId: string): void {
  if (!workspaceId) return;
  prefetchList(PROJECTS[kind], { workspaceId }, () => authFetch(projectsUrl(kind, workspaceId)));
  prefetchList(TEMPLATES[kind], { workspaceId }, () => authFetch(templatesUrl(kind, workspaceId)));
}
