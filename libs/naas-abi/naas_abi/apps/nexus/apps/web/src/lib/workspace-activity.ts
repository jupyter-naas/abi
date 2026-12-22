/**
 * A workspace's activity (`GET /api/workspaces/{id}/activity`): who changed what, and when,
 * among the resources the reader may read. The Activity panel shows it for the page's own
 * resource ("This page") or for the whole workspace.
 *
 * `activityScopeForRoute` maps the page to what it shows: one resource, or only the kind of
 * resource a list page shows. `activityHref` goes the other way, from an entry to its page.
 */
import { msg, UserError } from '@/i18n/message';
import { filesDeepLinkFolderAndPreview, parseFilesDeepLink } from '@/app/workspace/[workspaceId]/files/lib/files-route';

/** The resource types the API records, as it names them. */
export type ActivityResourceType =
  | 'graph'
  | 'ontology'
  | 'dataset'
  | 'slides'
  | 'documents'
  | 'sheets'
  | 'task'
  | 'file'
  | 'app'
  | 'orchestration';

export type ActivityAction = 'created' | 'updated' | 'deleted' | 'run' | 'paused' | 'resumed';

export interface ActivityEntry {
  id: string;
  /** ISO 8601, UTC. */
  at: string;
  actor_id: string | null;
  /** The actor's name, or their email, or empty when the account is gone. */
  actor: string;
  action: ActivityAction | string;
  resource_type: ActivityResourceType | string;
  resource_id: string;
  /** What the resource was called (a task's title); empty on changes recorded before it was kept. */
  resource_label?: string;
  summary: string;
}

export interface ActivityPage {
  entries: ActivityEntry[];
  /** The cursor of the next (older) page, or null on the last one. */
  next_before: string | null;
}

/** What "This page" narrows to: one resource, or every resource of a type. */
export interface ActivityScope {
  resourceType: ActivityResourceType;
  resourceId?: string;
}

const OFFICE: Record<string, ActivityResourceType> = { slides: 'slides', documents: 'documents', sheets: 'sheets' };

function decode(segment: string): string {
  try {
    return decodeURIComponent(segment);
  } catch {
    return segment;
  }
}

/**
 * The page's resource, from its route: `/workspace/{id}/<section>/...` and its query.
 * Null where the workspace records nothing (Home, Chat, Settings, ...), or on another
 * workspace's page.
 */
export function activityScopeForRoute(
  pathname: string | null | undefined,
  searchParams: URLSearchParams | { get(name: string): string | null; toString(): string } | null | undefined,
  workspaceId: string | null | undefined,
): ActivityScope | null {
  if (!pathname || !workspaceId) return null;
  const prefix = `/workspace/${encodeURIComponent(workspaceId)}`;
  if (pathname !== prefix && !pathname.startsWith(`${prefix}/`)) return null;
  const [section, ...rest] = pathname.slice(prefix.length).split('/').filter(Boolean).map(decode);
  const param = (name: string) => searchParams?.get(name)?.trim() || undefined;
  switch (section) {
    case 'graph': {
      const graph = param('graph');
      return graph ? { resourceType: 'graph', resourceId: graph } : { resourceType: 'graph' };
    }
    // An ontology file holds many entities, each recorded by its own IRI.
    case 'ontology':
      return { resourceType: 'ontology' };
    case 'datasets':
      return rest.length >= 2
        ? { resourceType: 'dataset', resourceId: `${rest[0]}/${rest[1]}` }
        : { resourceType: 'dataset' };
    case 'slides':
    case 'documents':
    case 'sheets': {
      const slug = rest[0];
      return slug && slug !== 'new' ? { resourceType: OFFICE[section], resourceId: slug } : { resourceType: OFFICE[section] };
    }
    case 'tasks': {
      const task = param('task');
      return task ? { resourceType: 'task', resourceId: task } : { resourceType: 'task' };
    }
    case 'apps':
      return rest[0] === 'p' && rest[1] ? { resourceType: 'app', resourceId: rest[1] } : { resourceType: 'app' };
    case 'orchestrations':
      return { resourceType: 'orchestration' };
    case 'files': {
      // Only Workspace Files are the workspace's; a folder shows Files as a whole.
      const { source, path } = parseFilesDeepLink(searchParams?.toString() ?? '');
      const preview = source === 'workspace-files' && path ? filesDeepLinkFolderAndPreview(path).previewPath : undefined;
      return preview ? { resourceType: 'file', resourceId: preview } : { resourceType: 'file' };
    }
    default:
      return null;
  }
}

const SECTIONS: Record<string, string> = {
  graph: '/graph',
  ontology: '/ontology',
  dataset: '/datasets',
  slides: '/slides',
  documents: '/documents',
  sheets: '/sheets',
  task: '/tasks',
  file: '/files',
  app: '/apps',
  orchestration: '/orchestrations',
};

/** The page of an entry's resource, or its section's once the resource is deleted. */
export function activityHref(workspaceId: string, entry: Pick<ActivityEntry, 'resource_type' | 'resource_id' | 'action'>): string | null {
  const section = SECTIONS[entry.resource_type];
  if (!section) return null;
  const base = `/workspace/${encodeURIComponent(workspaceId)}`;
  const id = entry.resource_id;
  if (entry.action === 'deleted' || !id) return `${base}${section}`;
  switch (entry.resource_type) {
    case 'graph':
      return `${base}/graph/individuals?graph=${encodeURIComponent(id)}`;
    case 'dataset': {
      const slash = id.indexOf('/');
      if (slash < 0) return `${base}/datasets`;
      return `${base}/datasets/${encodeURIComponent(id.slice(0, slash))}/${encodeURIComponent(id.slice(slash + 1))}`;
    }
    case 'slides':
    case 'documents':
    case 'sheets':
      return `${base}${section}/${encodeURIComponent(id)}`;
    case 'task':
      return `${base}/tasks?task=${encodeURIComponent(id)}`;
    case 'file':
      return `${base}/files/browse?source=workspace-files&path=${encodeURIComponent(id)}`;
    case 'app':
      return `${base}/apps/p/${encodeURIComponent(id)}`;
    default:
      return `${base}${section}`;
  }
}

/** The types whose creation is recorded with the new item's title as its summary. */
const TITLED_ON_CREATE = new Set(['slides', 'documents', 'sheets', 'task', 'graph', 'ontology']);
const UUID = /^(?:[0-9a-f]{32}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$/i;

/** "market-sizing-deck" → "Market sizing deck". */
function fromSlug(slug: string): string {
  const words = slug.replace(/[-_]+/g, ' ').trim();
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : slug;
}

type Labelled = Pick<ActivityEntry, 'resource_type' | 'resource_id'> &
  Partial<Pick<ActivityEntry, 'action' | 'summary' | 'resource_label'>>;

/**
 * A readable name for the entry's resource: the one the recorder kept (a task's title), else
 * the title a creation was recorded with, else one made from the id: an IRI's local name, a
 * file's or a table's name, a slug in words, a short reference for a task.
 */
export function resourceLabel(entry: Labelled): string {
  const kept = entry.resource_label?.trim();
  if (kept) return kept;
  const summary = entry.summary?.trim();
  if (entry.action === 'created' && summary && TITLED_ON_CREATE.has(entry.resource_type)) return summary;
  const id = entry.resource_id;
  const tail = (separators: RegExp) => id.split(separators).filter(Boolean).pop() || id;
  switch (entry.resource_type) {
    case 'graph':
    case 'ontology':
      return tail(/[/#:]/);
    case 'file':
    case 'orchestration':
    case 'dataset':
      return tail(/\//);
    case 'slides':
    case 'documents':
    case 'sheets':
    case 'app':
      return fromSlug(id);
    case 'task':
      return UUID.test(id) ? `#${id.replace(/-/g, '').slice(0, 8)}` : id;
    default:
      return id;
  }
}

/** The entry's summary, or '' when it only repeats the resource's label (a creation's title). */
export function activitySummary(entry: Labelled): string {
  const summary = entry.summary?.trim() ?? '';
  if (!summary) return '';
  return summary.toLowerCase() === resourceLabel(entry).toLowerCase() ? '' : summary;
}

const NOUNS: Record<string, string> = {
  graph: 'a graph',
  ontology: 'the ontology',
  dataset: 'a table',
  slides: 'a deck',
  documents: 'a document',
  sheets: 'a workbook',
  task: 'a task',
  file: 'a file',
  app: 'an app',
  orchestration: 'an orchestration',
};

const VERBS: Record<string, string> = {
  created: 'created',
  updated: 'changed',
  deleted: 'deleted',
  run: 'ran',
  paused: 'paused',
  resumed: 'resumed',
};

/** "created a deck", "ran an orchestration": the entry's line after its actor. */
export function describeActivity(entry: Pick<ActivityEntry, 'action' | 'resource_type'>): string {
  return `${VERBS[entry.action] ?? entry.action} ${NOUNS[entry.resource_type] ?? entry.resource_type}`;
}

export interface ActivityApi {
  page(
    workspaceId: string,
    scope: ActivityScope | null,
    options?: { limit?: number; before?: string | null; signal?: AbortSignal },
  ): Promise<ActivityPage>;
}

export type ActivityFetch = (url: string, init?: RequestInit) => Promise<Response>;

/** The API over a fetch (the app's is `authFetch`). Rejects with the API's reason. */
export function createActivityApi(fetcher: ActivityFetch): ActivityApi {
  return {
    async page(workspaceId, scope, options = {}) {
      const query = new URLSearchParams({ limit: String(options.limit ?? 30) });
      if (scope) {
        query.set('resource_type', scope.resourceType);
        if (scope.resourceId) query.set('resource_id', scope.resourceId);
      }
      if (options.before) query.set('before', options.before);
      const response = await fetcher(`/api/workspaces/${encodeURIComponent(workspaceId)}/activity?${query}`, {
        signal: options.signal,
      });
      if (!response.ok) {
        const body = (await response.json().catch(() => null)) as { detail?: unknown } | null;
        // The API's reason as it says it; else ours, in the page's language.
        throw typeof body?.detail === 'string'
          ? new Error(body.detail)
          : new UserError(msg('shell.sidebar.activity.loadFailed', { status: response.status }));
      }
      return (await response.json()) as ActivityPage;
    },
  };
}
