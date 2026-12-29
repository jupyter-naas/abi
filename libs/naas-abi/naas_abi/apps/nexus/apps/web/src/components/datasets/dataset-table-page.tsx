'use client';

/**
 * One table of the warehouse, one component for both pages (the Orchestrations pattern): the
 * workspace feature (`/workspace/{id}/datasets/{namespace}/{table}`) and Platform Settings ›
 * Data › Datasets (`/settings/data/datasets?namespace=…&table=…`). The page gives the API
 * (its scope), the table and where the breadcrumb leads.
 *
 * A stat strip (Rows · Columns · Key · Updated · Volume), then the tabs Schema · SQL · Data
 * and the page's `extraTabs` (History, Lineage). The tab lives in `?tab=` (Schema drops it),
 * time travel in `?snapshot=` (the Data tab and SQL read the table as of that snapshot).
 */
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { Code2, DatabaseCog, FileQuestion, Rows3 } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { msg, useText, type Message, type Text } from '@/i18n/message';
import { useNavText } from '@/components/shell/nav-registry';
import { Button } from '@/components/ui/button';
import { EmptyState } from '@/components/ui/empty-state';
import { Notice } from '@/components/ui/notice';
import { PageHeader } from '@/components/ui/page-header';
import { SettingsBackButton } from '@/components/settings/settings-ui';
import { Loading } from '@/components/ui/spinner';
import { Tabs, type TabItem } from '@/components/ui/tabs';
import { datasetsErrorText, type DatasetsApi } from './datasets-api';
import { DatasetSchemaTable } from './dataset-schema';
import { DatasetDataTable } from './dataset-data-table';
import { DatasetSqlEditor } from './dataset-sql-editor';
import { CORE_TABS, resultGrid, tableStats, tabFromParams, withTab, type TableStats } from './dataset-table-model';
import { DatasetTableStats } from './dataset-table-stats';
import { freshness } from './dataset-freshness';
import { useNow } from '@/app/settings/system/data/data-ui';
import type { DatasetInfo, DatasetQueryResult } from './datasets-types';
import './dataset-table.css';

/** What a tab of the table page gets to render itself. */
export interface DatasetTableContext {
  api: DatasetsApi;
  namespace: string;
  name: string;
  /** The table's description, null while it loads (or when it failed). */
  info: DatasetInfo | null;
  stats: TableStats;
  /** The snapshot the page reads (`?snapshot=`), null for the latest. */
  snapshotId: number | null;
  /** Opens a tab (its id, as in `?tab=`). */
  openTab: (tab: string) => void;
  /** Time travel: the Data tab as of a snapshot; null goes back to the latest. */
  openSnapshot: (snapshotId: number | null) => void;
}

/** A tab a page adds after Schema · SQL · Data (History, Lineage). */
export interface DatasetTableTab {
  /** Its `?tab=` value: lowercase, not one of data, schema, sql. */
  id: string;
  label: ReactNode;
  icon?: ReactNode;
  count?: ReactNode;
  render: (context: DatasetTableContext) => ReactNode;
}

export interface DatasetTablePageProps {
  api: DatasetsApi;
  namespace: string;
  name: string;
  /** The table's entry in the list (rows, size, updated): `describe` may not give them. */
  listed?: DatasetInfo | null;
  /** Figures known elsewhere, over the computed ones (e.g. a history's last change). */
  stats?: Partial<TableStats>;
  /** The breadcrumb's "Datasets": back to the namespaces. */
  onOpenDatasets?: () => void;
  /** The breadcrumb's namespace: back to its tables. */
  onOpenNamespace?: (namespace: string) => void;
  /** Top-right of the header (Platform: Browse and edit). */
  actions?: ReactNode;
  /** More tabs, after Data · Schema · SQL, in the order given. */
  extraTabs?: DatasetTableTab[];
  /** The schedule intervals (ms) of the jobs of the module that publishes the namespace
   *  (`useNamespaceJobs`): Updated shows Fresh or Stale by them; none, no badge. */
  scheduleIntervals?: readonly number[] | null;
  /** The workspace the table is connected to Excel and Power BI from; none, no such entry. */
  connectFrom?: string | null;
}

function snapshotFrom(params: URLSearchParams): number | null {
  const raw = params.get('snapshot');
  if (!raw) return null;
  const id = Number(raw);
  return Number.isInteger(id) && id >= 0 ? id : null;
}

function message(failure: unknown, fallback: Message): Text {
  return datasetsErrorText(failure, fallback);
}

function statusOf(failure: unknown): number {
  return typeof (failure as { status?: unknown })?.status === 'number' ? (failure as { status: number }).status : 0;
}

/** "Datasets › namespace › table", the first two links when the page gives where they lead. */
function Crumbs({
  namespace,
  name,
  onOpenDatasets,
  onOpenNamespace,
}: Pick<DatasetTablePageProps, 'namespace' | 'name' | 'onOpenDatasets' | 'onOpenNamespace'>) {
  const datasets = useNavText().label('datasets');
  const sep = (
    <span className="dataset-table-crumb-sep" aria-hidden="true">
      ›
    </span>
  );
  return (
    <span className="dataset-table-crumbs">
      {onOpenDatasets ? (
        <button type="button" onClick={onOpenDatasets}>
          {datasets}
        </button>
      ) : (
        <span className="dataset-table-crumb-sep">{datasets}</span>
      )}
      {sep}
      {onOpenNamespace ? (
        <button type="button" onClick={() => onOpenNamespace(namespace)}>
          {namespace}
        </button>
      ) : (
        <span className="dataset-table-crumb-sep">{namespace}</span>
      )}
      {sep}
      <span>{name}</span>
    </span>
  );
}

export function DatasetTablePage({
  api,
  namespace,
  name,
  listed = null,
  stats: knownStats,
  onOpenDatasets,
  onOpenNamespace,
  actions,
  extraTabs = [],
  scheduleIntervals = null,
  connectFrom = null,
}: DatasetTablePageProps) {
  const t = useTranslations('datasets.table');
  const text = useText();
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const params = useMemo(() => new URLSearchParams(searchParams?.toString() ?? ''), [searchParams]);

  const tabIds = useMemo(() => [...CORE_TABS, ...extraTabs.map((tab) => tab.id)], [extraTabs]);
  const tab = tabFromParams(params, tabIds);
  const snapshotId = snapshotFrom(params);

  const go = useCallback(
    (query: string) => router.replace(query ? `${pathname}?${query}` : pathname, { scroll: false }),
    [router, pathname],
  );
  const openTab = useCallback((next: string) => go(withTab(params, next)), [go, params]);
  const openSnapshot = useCallback(
    (id: number | null) => {
      const next = new URLSearchParams(withTab(params, 'data'));
      if (id === null) next.delete('snapshot');
      else next.set('snapshot', String(id));
      go(next.toString());
    },
    [go, params],
  );

  // The description: columns, key, partitions (and Platform's row count).
  const [info, setInfo] = useState<DatasetInfo | null>(null);
  const [describing, setDescribing] = useState(true);
  const [describeError, setDescribeError] = useState<{ message: Text; status: number } | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    setInfo(null);
    setDescribing(true);
    setDescribeError(null);
    api
      .describe(namespace, name, controller.signal)
      .then((described) => {
        if (!controller.signal.aborted) setInfo(described);
      })
      .catch((failure: unknown) => {
        if (!controller.signal.aborted)
          setDescribeError({ message: message(failure, msg('datasets.table.loadFailed')), status: statusOf(failure) });
      })
      .finally(() => {
        if (!controller.signal.aborted) setDescribing(false);
      });
    return () => controller.abort();
  }, [api, namespace, name]);

  // The first rows (as of the snapshot, when one is asked): read once the Data tab opens (the
  // page opens on Schema), then kept for that table and snapshot.
  const [preview, setPreview] = useState<DatasetQueryResult | null>(null);
  const [previewing, setPreviewing] = useState(true);
  const [previewError, setPreviewError] = useState<Text | null>(null);
  const rowsWanted = tab === 'data';
  const previewKey = useRef<string | null>(null);
  useEffect(() => {
    const key = JSON.stringify([namespace, name, snapshotId]);
    if (!rowsWanted || previewKey.current === key) return;
    previewKey.current = key;
    const controller = new AbortController();
    let settled = false;
    setPreview(null);
    setPreviewing(true);
    setPreviewError(null);
    api
      .preview(namespace, name, { limit: 100, snapshotId }, controller.signal)
      .then((rows) => {
        if (!controller.signal.aborted) setPreview(rows);
      })
      .catch((failure: unknown) => {
        if (!controller.signal.aborted) setPreviewError(message(failure, msg('datasets.table.rowsFailed')));
      })
      .finally(() => {
        settled = true;
        if (!controller.signal.aborted) setPreviewing(false);
      });
    return () => {
      // Only a read cut short is read again next time; a settled one stays (tab changes).
      if (settled) return;
      controller.abort();
      if (previewKey.current === key) previewKey.current = null;
    };
  }, [api, namespace, name, snapshotId, rowsWanted]);

  const stats = useMemo(() => ({ ...tableStats(info, listed), ...knownStats }), [info, listed, knownStats]);
  const now = useNow(60_000);
  const fresh = freshness(stats.updatedAt, scheduleIntervals, now);
  const context: DatasetTableContext = { api, namespace, name, info, stats, snapshotId, openTab, openSnapshot };

  const header = (
    <PageHeader
      // Back to the table's namespace, as a person's page goes back to Users.
      leading={onOpenNamespace ? <SettingsBackButton label={namespace} onClick={() => onOpenNamespace(namespace)} /> : undefined}
      title={<Crumbs namespace={namespace} name={name} onOpenDatasets={onOpenDatasets} onOpenNamespace={onOpenNamespace} />}
      actions={actions}
    />
  );

  // Not there (or not readable): the table page has nothing to show.
  if (describeError?.status === 404) {
    return (
      <div className="dataset-table" data-scope={api.scope}>
        {header}
        <EmptyState
          framed
          icon={<FileQuestion size={20} />}
          title={t('notFound')}
          description={t('notFoundHint', { table: `${namespace}.${name}` })}
          action={
            onOpenNamespace ? (
              <Button variant="secondary" size="sm" onClick={() => onOpenNamespace(namespace)}>
                {t('backTo', { namespace })}
              </Button>
            ) : undefined
          }
        />
      </div>
    );
  }

  const items: TabItem[] = [
    {
      id: 'schema',
      label: t('tabs.schema'),
      icon: <DatabaseCog size={14} aria-hidden="true" />,
      count: info ? info.columns.length : undefined,
    },
    { id: 'sql', label: 'SQL', icon: <Code2 size={14} aria-hidden="true" /> },
    { id: 'data', label: t('tabs.data'), icon: <Rows3 size={14} aria-hidden="true" /> },
    ...extraTabs.map(({ id, label, icon, count }) => ({ id, label, icon, count })),
  ];

  let panel: ReactNode;
  if (tab === 'data') {
    const grid = preview ? resultGrid(preview, info?.columns) : null;
    // A connection reads the table as it is now, not as of a snapshot.
    const connect = connectFrom && snapshotId === null ? { workspaceId: connectFrom, namespace, table: name } : null;
    panel = (
      <>
        {snapshotId !== null ? (
          <Notice>
            {t('asOfSnapshot', { id: String(snapshotId) })}{' '}
            <Button variant="link" size="sm" className="h-auto" onClick={() => openSnapshot(null)}>
              {t('backToLatest')}
            </Button>
          </Notice>
        ) : null}
        {previewing ? (
          <Loading label={t('loadingRows')} />
        ) : previewError ? (
          <Notice tone="error">{text(previewError)}</Notice>
        ) : !grid || grid.rows.length === 0 ? (
          <EmptyState framed icon={<Rows3 size={20} />} title={t('noRows')} description={t('empty')} />
        ) : (
          <DatasetDataTable
            columns={grid.columns}
            rows={grid.rows}
            total={stats.rows}
            exportName={`${namespace}_${name}`}
            connect={connect}
          />
        )}
      </>
    );
  } else if (tab === 'schema') {
    panel = describing ? (
      <Loading label={t('loadingSchema')} />
    ) : !info ? null : info.columns.length === 0 ? (
      <EmptyState framed icon={<DatabaseCog size={20} />} title={t('noColumns')} />
    ) : (
      <DatasetSchemaTable
        columns={info.columns}
        primaryKey={info.primary_key}
        partitions={info.partitions}
      />
    );
  } else if (tab === 'sql') {
    panel = <DatasetSqlEditor api={api} namespace={namespace} name={name} schema={info?.columns} snapshotId={snapshotId} />;
  } else {
    panel = extraTabs.find((extra) => extra.id === tab)?.render(context) ?? null;
  }

  return (
    <div className="dataset-table" data-scope={api.scope}>
      {header}
      {describeError ? <Notice tone="error">{text(describeError.message)}</Notice> : null}
      <DatasetTableStats stats={stats} now={now} freshness={fresh} intervals={scheduleIntervals ?? undefined} />
      <Tabs items={items} value={tab} onChange={openTab} label={t('views')} />
      <div className="dataset-table-panel" role="tabpanel" aria-label={String(tab)}>
        {panel}
      </div>
    </div>
  );
}
