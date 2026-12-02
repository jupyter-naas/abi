'use client';

import { useEffect, useMemo, useState } from 'react';
import { create } from 'zustand';
import { authFetch } from '@/stores/auth';
import { getApiUrl } from '@/lib/config';
import type { DashboardFile } from '@/lib/ontology-dashboard';
import type { OntologyFileMeta, OntologyFileStats } from '@/lib/ontology-page';

type ApiFile = {
  path?: string; name?: string; module_name?: string; moduleName?: string; description?: string | null;
  imports?: string[] | null; source?: string | null; license?: string | null; contributors?: string[] | null; date?: string | null;
  iri?: string | null; workspace_id?: string | null; editable?: boolean | null;
  stats?: { types?: number; coverage?: number | null; computed_at?: string } | null;
};
type Inventory = {
  workspaceId: string; revision: number; files: DashboardFile[]; meta: Map<string, OntologyFileMeta>; loading: boolean; error?: string;
};

/** The last list's meta of each ontology, by path, for what is not under the page (the
 *  File menu's New Class / New Object Property). */
export const useOntologyMeta = create<{ workspaceId: string | null; meta: Record<string, OntologyFileMeta> }>(() => ({
  workspaceId: null,
  meta: {},
}));

/** The read model's counts of a file (#1737), null while they are being computed. */
export function fileStats(stats: ApiFile['stats']): OntologyFileStats | null {
  if (!stats || typeof stats.types !== 'number' || typeof stats.computed_at !== 'string') return null;
  return { types: stats.types, coverage: typeof stats.coverage === 'number' ? stats.coverage : null, computedAt: stats.computed_at };
}

/** The workspace's ontology files (`GET /api/ontology/ontologies`), with what the list adds to each. */
export function useOntologyInventory(workspaceId: string | null, revision: number) {
  const [inventory, setInventory] = useState<Inventory | null>(null);
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    if (!workspaceId) return;
    let cancelled = false;
    setInventory({ workspaceId, revision, files: [], meta: new Map(), loading: true });
    void (async () => {
      try {
        const response = await authFetch(`${getApiUrl()}/api/ontology/ontologies?${new URLSearchParams({ workspace_id: workspaceId })}`);
        if (!response.ok) throw new Error('Could not load the workspace ontologies.');
        const data: { items?: ApiFile[] } = await response.json();
        if (!Array.isArray(data.items)) throw new Error('The ontology list could not be read.');
        const items = data.items.filter(item => typeof item?.path === 'string' && typeof item?.name === 'string');
        const files = items.map(item => ({ path: item.path!, name: item.name!, moduleName: item.module_name || item.moduleName || 'Other', description: item.description || undefined }));
        const meta = new Map(items.map(item => [item.path!, {
          imports: Array.isArray(item.imports) ? item.imports : [], source: item.source ?? null,
          license: item.license ?? null, contributors: Array.isArray(item.contributors) ? item.contributors : [], date: item.date ?? null,
          iri: item.iri ?? null, workspaceId: item.workspace_id ?? null, editable: item.editable === true,
          stats: fileStats(item.stats),
        }]));
        if (cancelled) return;
        setInventory({ workspaceId, revision, files, meta, loading: false });
        useOntologyMeta.setState({ workspaceId, meta: Object.fromEntries(meta) });
      } catch (error) {
        if (!cancelled) setInventory({ workspaceId, revision, files: [], meta: new Map(), loading: false, error: error instanceof Error ? error.message : 'Could not load the workspace ontologies.' });
      }
    })();
    return () => { cancelled = true; };
  }, [workspaceId, revision, retry]);

  const current = inventory?.workspaceId === workspaceId && inventory.revision === revision ? inventory : null;
  return useMemo(() => ({ inventory: current, reload: () => setRetry(value => value + 1) }), [current]);
}
