'use client';

import { useEffect, useMemo, useRef, useState } from 'react';
import { create } from 'zustand';
import { authFetch } from '@/stores/auth';
import { getApiUrl } from '@/lib/config';
import type { DashboardFile } from '@/lib/ontology-dashboard';
import type { OntologyFileMeta, OntologyFileStats } from '@/lib/ontology-page';
import { msg, useText, UserError, type Message } from '@/i18n/message';

/** One file of `GET /api/ontology/ontologies`. */
export type OntologyListItem = {
  path?: string; name?: string; module_name?: string; moduleName?: string; description?: string | null;
  submodule_name?: string | null; submoduleName?: string | null;
  imports?: string[] | null; source?: string | null; license?: string | null; contributors?: string[] | null; date?: string | null;
  iri?: string | null; workspace_id?: string | null; editable?: boolean | null;
  stats?: { types?: number; coverage?: number | null; computed_at?: string } | null;
};
type Inventory = {
  workspaceId: string; revision: number; files: DashboardFile[]; meta: Map<string, OntologyFileMeta>; loading: boolean;
  /** What went wrong, in the page's language. */
  error?: string;
};
/** The hook's state: a failure is kept as a catalog message, and shown in the page's language. */
type InventoryState = Omit<Inventory, 'error'> & { failure?: Message };

const UNREADABLE = msg('shell.sidebar.ontology.inventory.unreadable');

const listKey = (workspaceId: string, revision: number) => JSON.stringify([workspaceId, revision]);
const listRequests = new Map<string, Promise<OntologyListItem[]>>();
const inventories = new Map<string, Inventory>();

/**
 * The workspace's ontology files, asked once per workspace and revision (`graphRefreshTrigger`):
 * the sidebar and the page share the answer, and the page reopens on it without waiting.
 * `force` asks again (a retry). A failed answer is not kept.
 */
export function fetchOntologyList(workspaceId: string, revision: number, force = false): Promise<OntologyListItem[]> {
  const key = listKey(workspaceId, revision);
  const pending = listRequests.get(key);
  if (pending && !force) return pending;
  const request = (async () => {
    const response = await authFetch(`${getApiUrl()}/api/ontology/ontologies?${new URLSearchParams({ workspace_id: workspaceId })}`);
    if (!response.ok) throw new UserError(msg('shell.sidebar.ontology.inventory.fetchFailed', { status: response.status }));
    const data: { items?: OntologyListItem[] } = await response.json();
    if (!Array.isArray(data.items)) throw new UserError(UNREADABLE);
    return data.items;
  })();
  listRequests.set(key, request);
  request.catch(() => { if (listRequests.get(key) === request) listRequests.delete(key); });
  return request;
}

/** The last list's meta of each ontology, by path, for what is not under the page (the
 *  File menu's New Class / New Object Property). */
export const useOntologyMeta = create<{ workspaceId: string | null; meta: Record<string, OntologyFileMeta> }>(() => ({
  workspaceId: null,
  meta: {},
}));

/** The read model's counts of a file (#1737), null while they are being computed. */
export function fileStats(stats: OntologyListItem['stats']): OntologyFileStats | null {
  if (!stats || typeof stats.types !== 'number' || typeof stats.computed_at !== 'string') return null;
  return { types: stats.types, coverage: typeof stats.coverage === 'number' ? stats.coverage : null, computedAt: stats.computed_at };
}

function readInventory(workspaceId: string, revision: number, list: OntologyListItem[]): Inventory {
  const items = list.filter(item => typeof item?.path === 'string' && typeof item?.name === 'string');
  const files = items.map(item => ({ path: item.path!, name: item.name!, moduleName: item.module_name || item.moduleName || 'Other', description: item.description || undefined }));
  const meta = new Map(items.map(item => [item.path!, {
    imports: Array.isArray(item.imports) ? item.imports : [], source: item.source ?? null,
    license: item.license ?? null, contributors: Array.isArray(item.contributors) ? item.contributors : [], date: item.date ?? null,
    iri: item.iri ?? null, workspaceId: item.workspace_id ?? null, editable: item.editable === true,
    stats: fileStats(item.stats),
  }]));
  return { workspaceId, revision, files, meta, loading: false };
}

function publishMeta(inventory: Inventory) {
  useOntologyMeta.setState({ workspaceId: inventory.workspaceId, meta: Object.fromEntries(inventory.meta) });
}

/** The workspace's ontology files (`GET /api/ontology/ontologies`), with what the list adds to each. */
export function useOntologyInventory(workspaceId: string | null, revision: number) {
  const text = useText();
  const [inventory, setInventory] = useState<InventoryState | null>(() => (workspaceId ? inventories.get(listKey(workspaceId, revision)) ?? null : null));
  const [retry, setRetry] = useState(0);
  const askedRetry = useRef(0);

  useEffect(() => {
    if (!workspaceId) return;
    const key = listKey(workspaceId, revision);
    const force = retry !== askedRetry.current;
    askedRetry.current = retry;
    if (force) inventories.delete(key);
    const cached = inventories.get(key);
    if (cached) {
      setInventory(cached);
      if (useOntologyMeta.getState().workspaceId !== workspaceId) publishMeta(cached);
      return;
    }
    let cancelled = false;
    setInventory({ workspaceId, revision, files: [], meta: new Map(), loading: true });
    fetchOntologyList(workspaceId, revision, force).then(
      (list) => {
        const next = readInventory(workspaceId, revision, list);
        inventories.set(key, next);
        if (cancelled) return;
        setInventory(next);
        publishMeta(next);
      },
      (error: unknown) => {
        const unreadable = error instanceof UserError && error.text.key === UNREADABLE.key;
        if (!cancelled) setInventory({ workspaceId, revision, files: [], meta: new Map(), loading: false, failure: unreadable ? UNREADABLE : msg('shell.sidebar.ontology.inventory.loadFailed') });
      },
    );
    return () => { cancelled = true; };
  }, [workspaceId, revision, retry]);

  const current = inventory?.workspaceId === workspaceId && inventory.revision === revision ? inventory : null;
  return useMemo(() => {
    let shown: Inventory | null = null;
    if (current) {
      const { failure, ...rest } = current;
      shown = failure ? { ...rest, error: text(failure) } : rest;
    }
    return { inventory: shown, reload: () => setRetry(value => value + 1) };
  }, [current, text]);
}
