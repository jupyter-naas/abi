'use client';

import React, { useEffect, useMemo, useState } from 'react';
import { useTranslations } from 'next-intl';
import { useText } from '@/i18n/message';
import { filterDatasets, groupByNamespace, namespaceAbout } from '@/components/datasets/datasets-model';
import { ChevronRight, Database, LayoutGrid, Search, Table2 } from 'lucide-react';
import { usePathname, useRouter } from 'next/navigation';
import { cn } from '@/lib/utils';
import { useDatasetsStore, type DatasetInfo } from '@/stores/datasets';
import { useWorkspaceStore } from '@/stores/workspace';
import { CollapsibleSection } from '@/components/shell/sidebar/collapsible-section';
import { SearchPicker } from '@/components/shell/sidebar/search-picker';
import { getWorkspacePath } from '@/components/shell/sidebar/utils';
import { shellTokens } from '@/components/shell/tokens';
import { useNavText } from '@/components/shell/nav-registry';
import {
  datasetsCatalogPath,
  datasetsNamespacePath,
  datasetsTablePath,
  parseDatasetsRoute,
} from '../lib/datasets-route';
import './datasets-components.css';

/** The one filter of Datasets: the sidebar, the dashboard and its KPIs all read it. */
export { filterDatasets };

/**
 * Datasets in the sidebar, as Ontology's: Dashboard (the catalog), a namespace picker and a
 * search, then the tables under their namespace (every one open unless folded) or A–Z. A
 * namespace's name opens its gallery; its chevron folds it.
 */
export function DatasetsNamespaceGroups() {
  const t = useTranslations('shell.sidebar.datasets');
  const text = useText();
  const router = useRouter();
  const pathname = usePathname();
  const currentWorkspaceId = useWorkspaceStore((s) => s.currentWorkspaceId);
  const { namespace: activeNamespace, name: activeName } = parseDatasetsRoute(pathname);
  const {
    datasets,
    loading,
    error,
    collapsedNamespaces,
    toggleNamespace,
    fetchDatasets,
    namespaceFilter: namespaces,
    searchQuery: query,
    toggleNamespaceFilter,
    setNamespaceFilter,
    setSearchQuery,
  } = useDatasetsStore();

  useEffect(() => {
    void fetchDatasets(currentWorkspaceId);
  }, [currentWorkspaceId, fetchDatasets]);

  const allNamespaces = useMemo(() => groupByNamespace(datasets), [datasets]);
  const shown = filterDatasets(datasets, namespaces, query);
  const groups = groupByNamespace(shown);
  const searching = query.trim().length > 0;
  const onCatalog = !activeNamespace && !activeName;
  const picked = namespaces.length === 1 ? allNamespaces.find(([namespace]) => namespace === namespaces[0]) : undefined;
  const namespaceLabel =
    namespaces.length === 0
      ? t('allNamespaces')
      : namespaces.length === 1
        ? (picked ? (namespaceAbout(picked[1]).label ?? namespaces[0]) : namespaces[0])
        : t('namespacesSelected', { count: namespaces.length });

  const tableRow = (table: DatasetInfo) => {
    const active = activeNamespace === table.namespace && activeName === table.name;
    return (
      <button
        key={`${table.namespace}.${table.name}`}
        type="button"
        onClick={() => router.push(datasetsTablePath(currentWorkspaceId, table.namespace, table.name))}
        className={cn(
          'datasets-section-row',
          active && 'datasets-section-row--active',
        )}
        aria-current={active ? 'page' : undefined}
      >
        <Table2 size={14} className="datasets-section-row__icon" />
        <span className="datasets-section-row__label">{table.name}</span>
      </button>
    );
  };

  let body: React.ReactNode;
  if (loading && datasets.length === 0) body = <p className="datasets-section-empty">{t('loading')}</p>;
  else if (error) body = <p className="datasets-section-empty">{text(error)}</p>;
  else if (datasets.length === 0) body = <p className="datasets-section-empty">{t('empty')}</p>;
  else if (shown.length === 0) body = <p className="datasets-section-empty">{t('noMatch')}</p>;
  else
    body = (
      <div className="datasets-section-list">
        {groups.map(([namespace, tables]) => {
          // Open unless folded; a search opens every namespace it finds tables in.
          const isExpanded = searching || !collapsedNamespaces.includes(namespace);
          const galleryOpen = activeNamespace === namespace && !activeName;
          const shownName = namespaceAbout(tables).label ?? namespace;
          return (
            <div key={namespace} className="datasets-namespace">
              <div
                className={cn(
                  'datasets-namespace__header',
                  shellTokens.sidebar.sectionLabel,
                  galleryOpen && 'datasets-namespace__header--active',
                )}
              >
                <button
                  type="button"
                  aria-label={isExpanded ? t('fold', { namespace: shownName }) : t('unfold', { namespace: shownName })}
                  aria-expanded={isExpanded}
                  onClick={() => toggleNamespace(namespace)}
                  className="datasets-namespace__toggle"
                >
                  <ChevronRight
                    size={12}
                    className={cn('datasets-namespace__chevron', isExpanded && 'datasets-namespace__chevron--open')}
                  />
                </button>
                <button
                  type="button"
                  data-namespace-gallery={namespace}
                  aria-current={galleryOpen ? 'page' : undefined}
                  title={namespace}
                  onClick={() => router.push(datasetsNamespacePath(currentWorkspaceId, namespace))}
                  className="datasets-namespace__label"
                >
                  {shownName}
                </button>
                <span className="datasets-namespace__count">{tables.length}</span>
              </div>
              {isExpanded && <div className="datasets-namespace__items">{tables.map((table) => tableRow(table))}</div>}
            </div>
          );
        })}
      </div>
    );

  return (
    <>
      <button
        type="button"
        className="shell-sidebar-home"
        aria-current={onCatalog ? 'page' : undefined}
        onClick={() => router.push(datasetsCatalogPath(currentWorkspaceId))}
      >
        <LayoutGrid size={14} aria-hidden="true" />
        <span>{t('all')}</span>
      </button>
      {datasets.length > 0 && (
        <div className="datasets-section-filters space-y-2 px-2 pb-2 pt-2">
          <div className="search-picker-stack">
            <SearchPicker
              key={`namespaces:${currentWorkspaceId}`}
              items={allNamespaces.map(([namespace, tables]) => ({
                value: namespace,
                label: namespaceAbout(tables).label ?? namespace,
                title: namespace,
                detail: t('tables', { count: tables.length }),
              }))}
              value={namespaces}
              onToggle={toggleNamespaceFilter}
              onClear={() => setNamespaceFilter([])}
              loading={false}
              error={null}
              label={namespaceLabel}
              noun={t('namespacesNoun')}
              allLabel={t('allNamespaces')}
            />
          </div>
          <label className="relative block">
            <Search size={13} className="absolute start-2 top-2.5 text-muted-foreground" />
            <input
              aria-label={t('search')}
              placeholder={t('searchPlaceholder')}
              value={query}
              onChange={(event) => setSearchQuery(event.target.value)}
              className="w-full rounded-md border bg-background py-2 ps-7 pe-2 text-xs"
            />
          </label>
        </div>
      )}
      {body}
    </>
  );
}

export function DatasetsSection({
  collapsed,
  detailOnly,
}: {
  collapsed: boolean;
  detailOnly?: boolean;
}) {
  const t = useTranslations('shell.sidebar.datasets');
  const nav = useNavText();
  const router = useRouter();
  const currentWorkspaceId = useWorkspaceStore((s) => s.currentWorkspaceId);

  const openCatalog = () => {
    router.push(datasetsCatalogPath(currentWorkspaceId));
  };

  return (
    <CollapsibleSection
      id="datasets"
      icon={<Database size={18} />}
      label={nav.label('datasets')}
      description={t('description')}
      href={getWorkspacePath(currentWorkspaceId, '/datasets')}
      collapsed={collapsed}
      detailOnly={detailOnly}
      onNavigate={openCatalog}
    >
      <DatasetsNamespaceGroups />
    </CollapsibleSection>
  );
}
