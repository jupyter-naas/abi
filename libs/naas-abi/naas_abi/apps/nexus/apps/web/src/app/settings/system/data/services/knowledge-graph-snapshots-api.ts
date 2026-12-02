/**
 * Platform Settings › Knowledge graph › Snapshots: `/api/graph/admin/snapshots`
 * (platform admins). Taking and restoring a snapshot run as Orchestrations jobs:
 * the POSTs answer with the run id.
 */
import { authFetch } from '@/stores/auth';
import { getApiUrl } from '@/lib/config';

export type SnapshotStatus = 'running' | 'complete' | 'failed' | 'incomplete';

export interface SnapshotGraph {
  iri: string;
  triples: number;
  size_bytes: number;
}

export interface Snapshot {
  id: string;
  status: SnapshotStatus;
  created_at: string | null;
  finished_at: string | null;
  graph_count: number;
  triple_count: number;
  size_bytes: number;
  error: string | null;
  graphs: SnapshotGraph[];
}

export interface SnapshotRun {
  run_id: string;
  job: 'triple_store_snapshot' | 'triple_store_restore' | string;
  status: string;
  started_at: string | null;
  finished_at: string | null;
  error: string;
  snapshot_id: string | null;
  graph: string | null;
}

export interface SnapshotsView {
  available: boolean;
  supported: boolean;
  jobs_available: boolean;
  schedule: string | null;
  time_zone: string | null;
  retention: number | null;
  snapshots: Snapshot[];
  runs: SnapshotRun[];
}

/** One graph (`graph`) or everything (`all`). */
export type RestoreTarget = { graph: string } | { all: true };

export type Answer<T> = { ok: true; data: T } | { ok: false; status: number; reason: string };

const base = () => `${getApiUrl()}/api/graph/admin/snapshots`;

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

export function loadSnapshots(): Promise<Answer<SnapshotsView>> {
  return call<SnapshotsView>(base());
}

export function takeSnapshot(): Promise<Answer<{ run_id: string; job: string }>> {
  return call(base(), { method: 'POST' });
}

export function restoreSnapshot(id: string, target: RestoreTarget): Promise<Answer<{ run_id: string; job: string }>> {
  return call(`${base()}/${encodeURIComponent(id)}/restore`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ...target, confirm: id }),
  });
}
