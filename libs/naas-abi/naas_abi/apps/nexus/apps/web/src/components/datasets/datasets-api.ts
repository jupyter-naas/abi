/**
 * One datasets API, two implementations (the Orchestrations pattern, `createJobsApi`): a
 * workspace's over `/api/datasets` (what IAM lets the person read there) and Platform's over
 * the super admin's resources API (`/api/admin/system/resources`, every namespace).
 *
 * Every call resolves with the data or rejects with a `DatasetsApiError`. The writes (`create`,
 * `upload`, `drop`) are a workspace's owners' and admins' (the API decides, 403 otherwise).
 */
import { authFetch } from '@/stores/auth';
import { msg, UserError, type Message, type Text } from '@/i18n/message';
import { createDataApi, type DataApi, type Fetch, type Result } from '@/app/settings/system/data/data-api';
import type { ResourceDetail, ResourceEntry, ResourcePage } from '@/app/settings/system/data/data-types';
import type {
  DatasetInfo,
  DatasetNamespaceAbout,
  DatasetPartition,
  DatasetQueryResult,
  DatasetSnapshot,
  DatasetsScope,
} from './datasets-types';
import { withNamespaceAbout } from './datasets-model';

export interface PreviewOptions {
  limit?: number;
  /** Time travel: the table as of this snapshot. */
  snapshotId?: number | null;
}

export interface QueryOptions {
  limit?: number;
  snapshotId?: number | null;
}

/** How an upload meets the rows already there: after them, or in their place. */
export type UploadMode = 'append' | 'replace';

/** CSV text, or a file read as it is. */
export type CsvBody = string | Blob;

export interface DatasetsApi {
  readonly scope: DatasetsScope;
  /** Every table the scope may list. Platform's carry their row counts; a workspace's come
   *  from `rows`, per namespace, so the list answers without reading the tables. */
  list(signal?: AbortSignal): Promise<DatasetInfo[]>;
  /** Rows per table of a namespace (the tables the scope may list; an uncounted one is left
   *  out). Only where the list leaves the counts out. */
  rows?(namespace: string, signal?: AbortSignal): Promise<Record<string, number>>;
  describe(namespace: string, name: string, signal?: AbortSignal): Promise<DatasetInfo>;
  preview(namespace: string, name: string, options?: PreviewOptions, signal?: AbortSignal): Promise<DatasetQueryResult>;
  /** Read-only SQL in a namespace. */
  query(namespace: string, sql: string, options?: QueryOptions): Promise<DatasetQueryResult>;
  /** The snapshots that changed the table, oldest first (501: this scope has none). */
  history(namespace: string, name: string, signal?: AbortSignal): Promise<DatasetSnapshot[]>;
  /** A new table from CSV: one text column per header column. */
  create(namespace: string, name: string, csv: CsvBody): Promise<DatasetInfo>;
  /** CSV rows into an existing table, after its rows or in their place. */
  upload(namespace: string, name: string, csv: CsvBody, mode: UploadMode): Promise<DatasetInfo>;
  /** Drops the table and its rows. */
  drop(namespace: string, name: string): Promise<void>;
}

export class DatasetsApiError extends Error {
  /** What the person reads: the API's reason as it said it (D6), or a message of the catalog. */
  readonly text: Text;

  constructor(
    text: Text,
    readonly status: number = 0,
  ) {
    super(typeof text === 'string' ? text : text.key);
    this.name = 'DatasetsApiError';
    this.text = text;
  }
}

/** What to show of a failure: the API's reason, the catalog's message of ours, else `fallback`. */
export function datasetsErrorText(failure: unknown, fallback: Message): Text {
  if (failure instanceof DatasetsApiError || failure instanceof UserError) return failure.text;
  return fallback;
}

async function readError(response: Response): Promise<Text> {
  try {
    const body = await response.json();
    if (typeof body?.detail === 'string') return body.detail;
    if (typeof body?.detail?.reason === 'string') return body.detail.reason;
  } catch {
    // Not JSON: the status text says it.
  }
  return response.statusText || msg('datasets.api.requestFailed');
}

const seg = (value: string) => encodeURIComponent(value);

/** The datasets of a workspace, over `/api/datasets`. */
export function createWorkspaceDatasetsApi(workspaceId: string, fetcher: Fetch = authFetch): DatasetsApi {
  const get = async <T,>(path: string, params: Record<string, string>, signal?: AbortSignal): Promise<T> => {
    const search = new URLSearchParams({ workspace_id: workspaceId, ...params });
    const response = await fetcher(`/api/datasets${path}?${search}`, { signal });
    if (!response.ok) throw new DatasetsApiError(await readError(response), response.status);
    return (await response.json()) as T;
  };
  const snapshot = (id: number | null | undefined): Record<string, string> =>
    id === null || id === undefined ? {} : { snapshot_id: String(id) };
  const sendCsv = async (path: string, params: Record<string, string>, csv: CsvBody): Promise<DatasetInfo> => {
    const search = new URLSearchParams({ workspace_id: workspaceId, ...params });
    const response = await fetcher(`/api/datasets${path}?${search}`, {
      method: 'POST',
      headers: { 'Content-Type': 'text/csv' },
      body: csv,
    });
    if (!response.ok) throw new DatasetsApiError(await readError(response), response.status);
    return (await response.json()) as DatasetInfo;
  };
  return {
    scope: 'workspace',
    list: async (signal) => {
      const answer = await get<{ datasets?: DatasetInfo[]; namespaces?: DatasetNamespaceAbout[] }>('/', {}, signal);
      return withNamespaceAbout(answer.datasets ?? [], answer.namespaces ?? []);
    },
    rows: async (namespace, signal) =>
      (await get<{ rows?: Record<string, number> }>('/rows', { namespace }, signal)).rows ?? {},
    describe: (namespace, name, signal) => get<DatasetInfo>(`/${seg(namespace)}/${seg(name)}`, {}, signal),
    preview: (namespace, name, options = {}, signal) =>
      get<DatasetQueryResult>(
        `/${seg(namespace)}/${seg(name)}/preview`,
        { limit: String(options.limit ?? 100), ...snapshot(options.snapshotId) },
        signal,
      ),
    history: async (namespace, name, signal) =>
      (await get<{ snapshots?: DatasetSnapshot[] }>(`/${seg(namespace)}/${seg(name)}/history`, {}, signal)).snapshots ?? [],
    query: async (namespace, sql, options = {}) => {
      const response = await fetcher(`/api/datasets/${seg(namespace)}/query`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          workspace_id: workspaceId,
          sql,
          limit: options.limit ?? 1000,
          ...(options.snapshotId === null || options.snapshotId === undefined ? {} : { snapshot_id: options.snapshotId }),
        }),
      });
      if (!response.ok) throw new DatasetsApiError(await readError(response), response.status);
      return (await response.json()) as DatasetQueryResult;
    },
    create: (namespace, name, csv) => sendCsv(`/${seg(namespace)}/${seg(name)}`, {}, csv),
    upload: (namespace, name, csv, mode) => sendCsv(`/${seg(namespace)}/${seg(name)}/rows`, { mode }, csv),
    drop: async (namespace, name) => {
      const search = new URLSearchParams({ workspace_id: workspaceId });
      const response = await fetcher(`/api/datasets/${seg(namespace)}/${seg(name)}?${search}`, { method: 'DELETE' });
      if (!response.ok) throw new DatasetsApiError(await readError(response), response.status);
    },
  };
}

// --- Platform: the resources API's dataset service (namespaces hold tables `ns/name`) -------

const SERVICE = 'dataset';

function unwrap<T>(result: Result<T>): T {
  if (result.ok) return result.data;
  throw new DatasetsApiError(result.reason, result.status);
}

async function listAll(api: DataApi, parent: string): Promise<ResourceEntry[]> {
  const entries: ResourceEntry[] = [];
  let cursor: string | null = null;
  do {
    const page: ResourcePage = unwrap(await api.list(SERVICE, parent, { cursor, limit: 200 }));
    entries.push(...page.entries);
    cursor = page.next_cursor;
  } while (cursor);
  return entries;
}

/** `"day, month (created)"` (the adapter's listing) back into partitions. */
export function parsePartitions(text: string | undefined): DatasetPartition[] {
  if (!text) return [];
  return text.split(', ').map((part) => {
    const match = /^(.+) \((.+)\)$/.exec(part);
    return match ? { column: match[1], transform: match[2] } : { column: part, transform: 'identity' };
  });
}

/**
 * A listed table as a `DatasetInfo`. A listing names the first columns only (the rest are
 * "+N more"): those have an empty name and type, so the count is right; `describe` gives them all.
 */
export function tableFromEntry(namespace: string, entry: ResourceEntry): DatasetInfo {
  const a = entry.attributes;
  const count = Number(a.columns ?? 0);
  const named = (a.summary ?? '')
    .split(', ')
    .filter((name) => name !== '' && !name.startsWith('+'))
    .map((name) => ({ name, type: '' }));
  const columns = [...named];
  while (columns.length < count) columns.push({ name: '', type: '' });
  const rows = a.rows === undefined ? null : Number(a.rows);
  return {
    name: entry.name,
    namespace,
    columns,
    partitions: parsePartitions(a.partitions),
    primary_key: a.primary_key ? a.primary_key.split(', ') : [],
    snapshot_id: 0,
    location: '',
    rows: rows === null || Number.isNaN(rows) ? null : rows,
    // The listing's size and modified are the table's live bytes and last change.
    size_bytes: typeof entry.size === 'number' ? entry.size : null,
    updated_at: entry.modified ?? null,
  };
}

interface TableView {
  type: 'table';
  columns: { name: string; type?: string }[];
  rows: unknown[][];
  total?: number | null;
  primary_key?: string[];
  partitions?: DatasetPartition[];
}

function tableView(detail: ResourceDetail): TableView {
  const view = detail.view as TableView | null | undefined;
  if (!view || view.type !== 'table') throw new DatasetsApiError(msg('datasets.api.notATable'), 404);
  return view;
}

/**
 * Every table of the platform, over the resources API (platform super admins). Its writes map
 * onto the resources API's: a write to a new id creates the table, to an existing one replaces
 * its rows (confirmed with the id), a delete drops it. It can't append.
 */
export function createPlatformDatasetsApi(api: DataApi = createDataApi()): DatasetsApi {
  const read = async (namespace: string, name: string) =>
    unwrap(await api.read(SERVICE, `${namespace}/${name}`));
  const self: DatasetsApi = {
    scope: 'platform',
    list: async () => {
      const namespaces = await listAll(api, '');
      const tables = await Promise.all(
        namespaces.map(async (ns) => (await listAll(api, ns.id)).map((entry) => tableFromEntry(ns.id, entry))),
      );
      return tables.flat();
    },
    describe: async (namespace, name) => {
      const detail = await read(namespace, name);
      const view = tableView(detail);
      return {
        name,
        namespace,
        columns: view.columns.map((c) => ({ name: c.name, type: c.type ?? '' })),
        partitions: view.partitions ?? [],
        primary_key: view.primary_key ?? [],
        snapshot_id: 0,
        location: '',
        rows: view.total ?? null,
      };
    },
    // The resources API reads the first rows of the current snapshot: no limit, no time travel.
    preview: async (namespace, name) => {
      const view = tableView(await read(namespace, name));
      const names = view.columns.map((c) => c.name);
      return {
        columns: names,
        rows: view.rows.map((row) => Object.fromEntries(names.map((column, i) => [column, row[i]]))),
        truncated: (view.total ?? 0) > view.rows.length,
        limit: view.rows.length,
      };
    },
    query: async () => {
      throw new DatasetsApiError(msg('datasets.api.sqlInWorkspace'), 501);
    },
    // The resources API keeps no snapshots: the table page hides History here.
    history: async () => {
      throw new DatasetsApiError(msg('datasets.api.historyInWorkspace'), 501);
    },
    create: async (namespace, name, csv) => {
      unwrap(await api.write(SERVICE, `${namespace}/${name}`, csv));
      return self.describe(namespace, name);
    },
    upload: async (namespace, name, csv, mode) => {
      if (mode === 'append') throw new DatasetsApiError(msg('datasets.api.noAppend'), 501);
      const id = `${namespace}/${name}`;
      unwrap(await api.write(SERVICE, id, csv, id));
      return self.describe(namespace, name);
    },
    drop: async (namespace, name) => {
      const id = `${namespace}/${name}`;
      unwrap(await api.remove(SERVICE, id, id));
    },
  };
  return self;
}
