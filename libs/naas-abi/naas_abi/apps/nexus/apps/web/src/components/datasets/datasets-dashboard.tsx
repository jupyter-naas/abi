'use client';

/**
 * The Datasets dashboard, one component for both pages (the Orchestrations pattern): the
 * workspace feature (`/workspace/{id}/datasets[/{namespace}]`, its tables from the store, the
 * sidebar's filters) and Platform Settings › Data › Datasets (every namespace, over the
 * resources API). The page gives the tables, the filters and where a card leads.
 *
 * Without `namespace`: the KPI strip over the filtered tables, then a card per namespace.
 * With one: that namespace's KPIs (the search still applies), then a card per table.
 */
import { useMemo, type ReactNode } from 'react';
import { useTranslations } from 'next-intl';
import { ArrowLeft, Database, SearchX } from 'lucide-react';
import { EmptyState } from '@/components/ui/empty-state';
import { Button } from '@/components/ui/button';
import { Notice } from '@/components/ui/notice';
import { PageHeader } from '@/components/ui/page-header';
import { Loading } from '@/components/ui/spinner';
import { useNavText } from '@/components/shell/nav-registry';
import { useText, type Text } from '@/i18n/message';
import { useNow } from '@/app/settings/system/data/data-ui';
import { NamespaceCard, TableCard } from './dataset-cards';
import { NamespacesDatabase } from './namespaces-database';
import { datasetsTotals, filterDatasets, groupByNamespace, namespaceAbout } from './datasets-model';
import { filterParts, useDatasetsFormat } from './datasets-format';
import type { DatasetInfo, DatasetsFilters, DatasetsScope } from './datasets-types';
import '@/components/access/policies/policies.css';
import './datasets.css';

const NO_FILTERS: DatasetsFilters = { namespaces: [], query: '' };

export interface DatasetsDashboardProps {
  scope: DatasetsScope;
  /** Every table of the scope, unfiltered. */
  tables: DatasetInfo[];
  loading?: boolean;
  /** Inside a namespace: Datasets above the title, back to all the namespaces. */
  onBack?: () => void;
  /** A workspace's: its namespaces then show as a database (views saved per workspace). */
  workspaceId?: string | null;
  /** The module publishing a namespace (the database's Module property). */
  moduleOf?: (namespace: string) => string | null;
  /** A namespace's freshness ("Fresh", "N stale"): the database's Freshness property. */
  freshnessOf?: (namespace: string, tables: DatasetInfo[]) => string | null;
  /** A namespace card's Freshness or Module badge in the database. */
  renderNamespaceBadge?: (key: 'freshness' | 'module', namespace: string, tables: DatasetInfo[]) => ReactNode;
  /** The API's reason as it said it, or a message of the catalog. */
  error?: Text | null;
  /** A namespace's gallery (its tables), or null for the namespaces. */
  namespace?: string | null;
  /** The sidebar's filters; Platform has none. */
  filters?: DatasetsFilters;
  /** Clears the filters (the "Filtered: … · Clear" line shows only with it). */
  onClearFilters?: () => void;
  onOpenNamespace: (namespace: string) => void;
  onOpenTable: (table: DatasetInfo) => void;
  title?: ReactNode;
  description?: ReactNode;
  /** Top-right of the header. */
  actions?: ReactNode;
  /** More badges on a namespace card (module, freshness). */
  namespaceBadges?: (namespace: string, tables: DatasetInfo[]) => ReactNode;
  /** More badges on a table card (freshness). */
  tableBadges?: (table: DatasetInfo) => ReactNode;
}

export function DatasetsDashboard({
  scope,
  tables,
  loading = false,
  workspaceId = null,
  onBack,
  moduleOf,
  freshnessOf,
  renderNamespaceBadge,
  error = null,
  namespace = null,
  filters = NO_FILTERS,
  onClearFilters,
  onOpenNamespace,
  onOpenTable,
  title,
  description,
  actions,
  namespaceBadges,
  tableBadges,
}: DatasetsDashboardProps) {
  const t = useTranslations('datasets.dashboard');
  const tc = useTranslations('common');
  const nav = useNavText();
  const text = useDatasetsFormat();
  const show = useText();
  // The namespace picker narrows the namespaces; inside one, only the search applies.
  const shown = useMemo(
    () =>
      namespace
        ? filterDatasets(tables, [namespace], filters.query)
        : filterDatasets(tables, filters.namespaces, filters.query),
    [tables, namespace, filters.namespaces, filters.query],
  );
  const totals = useMemo(() => datasetsTotals(shown), [shown]);
  // "updated … ago" on the table cards stays true while the page is open.
  const now = useNow(60_000);
  const groups = useMemo(() => groupByNamespace(shown), [shown]);
  const parts = filterParts(text, namespace ? { namespaces: [], query: filters.query } : filters);
  const filtered = parts.length > 0;
  const inNamespace = namespace ? tables.filter((t) => t.namespace === namespace) : tables;
  // What the deployment says of the namespace opened: its label and description.
  const about = namespace ? namespaceAbout(inNamespace) : { label: null, description: null };

  let body: ReactNode;
  if (loading && tables.length === 0) body = <Loading label={t('loadingTables')} />;
  else if (inNamespace.length === 0)
    body = (
      <EmptyState
        framed
        icon={<Database size={20} />}
        title={namespace ? t('noTablesIn', { namespace }) : t('noDatasets')}
        description={namespace ? t('noReadableTable') : t('emptyHint')}
      />
    );
  else if (shown.length === 0)
    body = (
      <EmptyState
        framed
        icon={<SearchX size={20} />}
        title={t('noMatch')}
        description={t('noMatchHint')}
        action={
          onClearFilters ? (
            <Button variant="secondary" size="sm" onClick={onClearFilters}>
              {t('clearFilters')}
            </Button>
          ) : undefined
        }
      />
    );
  else if (namespace)
    body = (
      <div className="datasets-grid" aria-label={t('tablesOf', { namespace })}>
        {shown.map((table) => (
          <TableCard
            key={`${table.namespace}.${table.name}`}
            table={table}
            badges={tableBadges?.(table)}
            onOpen={() => onOpenTable(table)}
            now={now}
          />
        ))}
      </div>
    );
  else if (scope === 'workspace')
    body = (
      <NamespacesDatabase
        workspaceId={workspaceId}
        groups={groups}
        moduleOf={moduleOf}
        freshnessOf={freshnessOf}
        renderBadge={
          renderNamespaceBadge
            ? (key, record) => renderNamespaceBadge(key, record.name, record.tables)
            : namespaceBadges
              ? // One combined badge set: it shows under the Freshness property.
                (key, record) => (key === 'freshness' ? namespaceBadges(record.name, record.tables) : null)
              : undefined
        }
        onOpen={onOpenNamespace}
      />
    );
  else
    body = (
      <div className="datasets-grid" aria-label={t('namespaces')}>
        {groups.map(([name, list]) => (
          <NamespaceCard
            key={name}
            namespace={name}
            tables={list}
            badges={namespaceBadges?.(name, list)}
            onOpen={() => onOpenNamespace(name)}
          />
        ))}
      </div>
    );

  const header = (
    <PageHeader
      title={title ?? (namespace ? (about.label ?? namespace) : nav.label('datasets'))}
      description={
        description ??
        (namespace
          ? (about.description ?? t('namespaceDescription', { namespace }))
          : scope === 'workspace'
            ? t('descriptionWorkspace')
            : t('descriptionPlatform'))
      }
      // What the gallery below holds, after the sidebar's filters.
      badge={
        loading && tables.length === 0
          ? undefined
          : namespace
            ? text.t('tables', { count: totals.tables })
            : `${text.t('namespaces', { count: totals.namespaces })} · ${text.t('tables', { count: totals.tables })}`
      }
      actions={actions}
    />
  );

  return (
    <div className="datasets-dashboard" data-scope={scope}>
      {namespace && onBack ? (
        <div className="datasets-namespace-chrome">
          <div className="datasets-namespace-toolbar">
            <button
              type="button"
              className="access-policy-back shrink-0"
              data-action="back"
              aria-label={t('backTo', { label: nav.label('datasets') })}
              onClick={onBack}
            >
              <ArrowLeft size={14} aria-hidden /> {nav.label('datasets')}
            </button>
          </div>
          {header}
        </div>
      ) : (
        header
      )}
      {error ? <Notice tone="error">{show(error)}</Notice> : null}
      {filtered && onClearFilters ? (
        <p className="datasets-filtered" role="status">
          <span>{t('filtered')}</span>
          <strong>{parts.join(' · ')}</strong>
          <span aria-hidden="true">·</span>
          <button type="button" onClick={onClearFilters}>
            {tc('clear')}
          </button>
        </p>
      ) : null}
      {body}
    </div>
  );
}
