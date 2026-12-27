'use client';

/**
 * Platform Settings › Data › Datasets: the shared Datasets dashboard and table page
 * (`components/datasets`, the workspace feature's too) over every namespace of the
 * warehouse, then the data browser for changes (CSV create, upload, delete).
 *
 *   /settings/data/datasets                            → the namespaces (KPIs and cards)
 *   /settings/data/datasets?namespace=ns               → that namespace's tables
 *   /settings/data/datasets?namespace=ns&table=t       → the table page (&tab=schema|sql|…)
 *   /settings/data/datasets?in=…&item=ns/table         → the browser, the table open (and ?browse=1: its root)
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { FolderOpen } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { DatasetsDashboard } from '@/components/datasets/datasets-dashboard';
import { DatasetTablePage, type DatasetTableTab } from '@/components/datasets/dataset-table-page';
import { createPlatformDatasetsApi, type DatasetsApi } from '@/components/datasets/datasets-api';
import type { DatasetInfo } from '@/components/datasets/datasets-types';
import { useHistoryTab } from '@/components/datasets/dataset-history';
import { useFreshnessBadges } from '@/components/datasets/use-freshness-badges';
import { useNamespaceJobs } from '@/components/datasets/use-namespace-jobs';
import { useLineageTab } from '@/components/datasets/dataset-lineage';
import { useModuleBadges } from '@/components/datasets/dataset-module-badge';
import type { JobsApi } from '@/app/settings/system/orchestrations/jobs-api';
import { SystemFrame, SystemRefresh } from '../../system-frame';
import { ROOT_CRUMB, encodeLocation } from '../data-model';

/** The browser's location (`?in=…&item=…`) at a namespace, a table open in it or not. */
export function browserQuery(namespace: string | null, table: string | null = null): string {
  if (!namespace) return 'browse=1';
  const path = [ROOT_CRUMB, { id: namespace, label: namespace }];
  return encodeLocation({ path, item: table ? `${namespace}/${table}` : null }, new URLSearchParams()).toString();
}

/** The table page's location: `namespace=…&table=…`. */
export function tableQuery(namespace: string, table: string): string {
  return new URLSearchParams({ namespace, table }).toString();
}

/** One table of the warehouse: the shared table page, and the browser's door for changes. */
export function PlatformDatasetTable({
  api: injected,
  jobsApi,
  namespace,
  table,
  extraTabs,
}: {
  api?: DatasetsApi;
  /** The platform's jobs (freshness); by default `/api/admin/system/jobs`. */
  jobsApi?: JobsApi | null;
  namespace: string;
  table: string;
  extraTabs?: DatasetTableTab[];
}) {
  const t = useTranslations('settings.platform.system.data.dashboards');
  const tNav = useTranslations('settings.platform.nav.items');
  const tc = useTranslations('common');
  const api = useMemo(() => injected ?? createPlatformDatasetsApi(), [injected]);
  // History, as in a workspace; the resources API has none (501), so no tab here.
  const history = useHistoryTab(api, namespace, table);
  const namespaceJobs = useNamespaceJobs({ scope: 'platform', api: jobsApi });
  const { lineageFor } = namespaceJobs;
  const lineage = useLineageTab(namespaceJobs, namespace, { scope: 'platform' });
  const tabs = useMemo(
    () => [...(history.tab ? [history.tab] : []), lineage, ...(extraTabs ?? [])],
    [history.tab, lineage, extraTabs],
  );
  const stats = useMemo(() => (history.updatedAt ? { updatedAt: history.updatedAt } : undefined), [history.updatedAt]);
  const router = useRouter();
  const pathname = usePathname();
  const [reloads, setReloads] = useState(0);
  const go = (query: string) => router.push(query ? `${pathname}?${query}` : pathname);
  return (
    <SystemFrame title={tc('datasets')} subtitle={t('datasetsSubtitle')} bare>
      <div className="p-6">
        <DatasetTablePage
          key={reloads}
          api={api}
          namespace={namespace}
          name={table}
          extraTabs={tabs}
          stats={stats}
          scheduleIntervals={lineageFor(namespace).intervalsMs}
          onOpenDatasets={() => go('')}
          onOpenNamespace={(ns) => go(new URLSearchParams({ namespace: ns }).toString())}
          actions={
            <>
              <Button
                variant="secondary"
                size="sm"
                onClick={() => go(browserQuery(namespace, table))}
                title={t('tableBrowseTitle')}
              >
                <FolderOpen size={14} aria-hidden="true" />
                {t('browseAndEdit')}
              </Button>
              <SystemRefresh onClick={() => setReloads((n) => n + 1)} />
            </>
          }
        />
      </div>
    </SystemFrame>
  );
}

export function PlatformDatasetsDashboard({ api: injected, jobsApi }: { api?: DatasetsApi; jobsApi?: JobsApi | null }) {
  const t = useTranslations('settings.platform.system.data.dashboards');
  const tNav = useTranslations('settings.platform.nav.items');
  const tCommon = useTranslations('common');
  const api = useMemo(() => injected ?? createPlatformDatasetsApi(), [injected]);
  // The platform's jobs, read once for the page: Fresh / Stale badges.
  const { lineageFor } = useNamespaceJobs({ scope: 'platform', api: jobsApi });
  const { namespaceBadges: freshnessBadges, tableBadges } = useFreshnessBadges(lineageFor);
  const namespaceBadges = useModuleBadges(freshnessBadges, lineageFor, { scope: 'platform' });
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
        if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : t('datasetsLoadFailed'));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [api, reloads, t]);

  const go = useCallback((query: string) => router.push(query ? `${pathname}?${query}` : pathname), [router, pathname]);

  return (
    <SystemFrame title={tCommon('datasets')} subtitle={t('datasetsSubtitle')} bare>
      <div className="p-6">
        <DatasetsDashboard
          scope="platform"
          tables={tables}
          loading={loading}
          error={error}
          namespace={namespace}
          onOpenNamespace={(ns) => go(new URLSearchParams({ namespace: ns }).toString())}
          onOpenTable={(table) => go(tableQuery(table.namespace, table.name))}
          onBack={() => go('')}
          namespaceBadges={namespaceBadges}
          tableBadges={tableBadges}
          actions={
            <>
              <Button variant="secondary" size="sm" onClick={() => go(browserQuery(namespace))} title={t('datasetsBrowseTitle')}>
                <FolderOpen size={14} aria-hidden="true" />
                {t('browseAndEdit')}
              </Button>
              <SystemRefresh onClick={() => setReloads((n) => n + 1)} />
            </>
          }
        />
      </div>
    </SystemFrame>
  );
}
