/**
 * Platform Settings › Knowledge graph › Read model: `/api/graph/admin/read-model`
 * (platform admins). The read model is what the Knowledge graph and Ontology pages list,
 * count and search, derived from the triple store (#1737). Rebuild runs the
 * reconciliation as an Orchestrations job, or in the API when no job host runs.
 */
import { authFetch } from '@/stores/auth';
import { getApiUrl } from '@/lib/config';

export interface ReadModelRebuild {
  started_at: string;
  finished_at: string;
  graphs: number;
  ontologies: number;
  counted: number;
  removed: number;
  failed: string[];
}

export interface ReadModelStatus {
  graphs: number;
  ontologies: number;
  graphs_counted: number;
  graphs_indexed: number;
  ontologies_counted: number;
  rebuilding: boolean;
  last_rebuild: ReadModelRebuild | null;
}

export interface ReadModelRun {
  run_id: string;
  status: string;
  started_at: string | null;
  finished_at: string | null;
  error: string;
  full: boolean;
}

export interface ReadModelView {
  kind: 'sql' | 'memory' | string;
  jobs_available: boolean;
  job: string;
  schedule: string;
  status: ReadModelStatus;
  runs: ReadModelRun[];
}

export interface RebuildStarted {
  run_id: string | null;
  job: string;
  /** No job host: the rebuild runs in the API process. */
  inline: boolean;
}

export type Answer<T> = { ok: true; data: T } | { ok: false; status: number; reason: string };

const base = () => `${getApiUrl()}/api/graph/admin/read-model`;

async function call<T>(url: string, init?: RequestInit): Promise<Answer<T>> {
  let response: Response;
  try {
    response = await authFetch(url, init);
  } catch (error) {
    return { ok: false, status: 0, reason: error instanceof Error ? error.message : String(error) };
  }
  let body: unknown = null;
  try {
    body = await response.json();
  } catch {
    body = null;
  }
  if (response.ok) return { ok: true, data: body as T };
  const detail = (body as { detail?: unknown } | null)?.detail;
  return {
    ok: false,
    status: response.status,
    reason: typeof detail === 'string' ? detail : response.statusText || `HTTP ${response.status}`,
  };
}

export function loadReadModel(): Promise<Answer<ReadModelView>> {
  return call<ReadModelView>(base());
}

/** `full`: count every graph and ontology again, not only the missing or stale ones. */
export function rebuildReadModel(full: boolean): Promise<Answer<RebuildStarted>> {
  return call(`${base()}/rebuild`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ full }),
  });
}
