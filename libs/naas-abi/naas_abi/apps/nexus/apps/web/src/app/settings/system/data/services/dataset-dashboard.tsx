'use client';

/**
 * Platform Settings › Data › Datasets: the shared Datasets dashboard (`components/datasets`,
 * the workspace feature's too) over every namespace of the warehouse, then the data browser
 * for a table and for changes (CSV create, upload, delete).
 *
 *   /settings/data/datasets                     → the namespaces (KPIs and cards)
 *   /settings/data/datasets?namespace=ns        → that namespace's tables
 *   /settings/data/datasets?in=…&item=ns/table  → the browser, the table open (and ?browse=1: its root)
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { FolderOpen } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { DatasetsDashboard } from '@/components/datasets/datasets-dashboard';
import { createPlatformDatasetsApi, type DatasetsApi } from '@/components/datasets/datasets-api';
import type { DatasetInfo } from '@/components/datasets/datasets-types';
import { SystemFrame, SystemRefresh } from '../../system-frame';
import { ROOT_CRUMB, encodeLocation } from '../data-model';

/** The browser's location (`?in=…&item=…`) at a namespace, a table open in it or not. */
export function browserQuery(namespace: string | null, table: string | null = null): string {
  if (!namespace) return 'browse=1';
  const path = [ROOT_CRUMB, { id: namespace, label: namespace }];
  return encodeLocation({ path, item: table ? `${namespace}/${table}` : null }, new URLSearchParams()).toString();
}

export function PlatformDatasetsDashboard({ api: injected }: { api?: DatasetsApi }) {
  const api = useMemo(() => injected ?? createPlatformDatasetsApi(), [injected]);
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const namespace = params.get('namespace');
  const [tables, setTables] = useState<DatasetInfo[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [reloads, setReloads] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    api
      .list(controller.signal)
      .then((list) => {
        if (controller.signal.aborted) return;
        setTables(list);
        setError(null);
      })
      .catch((failure: unknown) => {
        if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : 'Failed to load datasets');
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [api, reloads]);

  const go = useCallback((query: string) => router.push(query ? `${pathname}?${query}` : pathname), [router, pathname]);

  return (
    <SystemFrame title="Datasets" subtitle="Tables in the dataset warehouse, by namespace." bare>
      <div className="p-6">
        <DatasetsDashboard
          scope="platform"
          tables={tables}
          loading={loading}
          error={error}
          namespace={namespace}
          onOpenNamespace={(ns) => go(new URLSearchParams({ namespace: ns }).toString())}
          onOpenTable={(table) => go(browserQuery(table.namespace, table.name))}
          actions={
            <>
              {namespace ? (
                <Button variant="secondary" size="sm" onClick={() => go('')}>
                  All namespaces
                </Button>
              ) : null}
              <Button variant="secondary" size="sm" onClick={() => go(browserQuery(namespace))} title="Create, upload and delete tables">
                <FolderOpen size={14} aria-hidden="true" />
                Browse and edit
              </Button>
              <SystemRefresh onClick={() => setReloads((n) => n + 1)} />
            </>
          }
        />
      </div>
    </SystemFrame>
  );
}
