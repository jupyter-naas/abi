'use client';

/**
 * The instances of several graphs or of a class, A-Z, as the Graphs table (database-view):
 * the Knowledge graph's Instances tab (a workspace's, an organization's, the platform's) and
 * the sidebar's class picks. In a workspace its first 50 are the sidebar's A-Z preview, read
 * once for both; the next come 50 at a time. A row opens the instance's page.
 *
 * `InstancesBar` is the Graphs table's bar: its Search asks the server, over every instance;
 * Filter, Sort and Group arrange the ones loaded, and the table says so while there are more.
 */
import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { Table2 } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { createSchema, type DatabaseSchema, type PropertyDef } from '@/components/database-view/model';
import { useDatabaseViews, type DatabaseViewsOptions } from '@/components/database-view/use-database-views';
import { ViewBar, type ViewTypeDef } from '@/components/database-view/view-bar';
import { DatabaseBody } from '@/components/database-view/views';
import { OntologyTopicIcon } from '@/components/ontology/ontology-topic-icon';
import { UsersExportMenu } from '@/components/settings/users-table/users-table-actions';
import { downloadTableExport, type UsersExportFormat } from '@/components/settings/users-table/users-table-export';
import { Notice } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
import { useIndividualsListing } from '@/hooks/use-graph-search';
import { bfoBucketName, type BfoBucketDef } from '@/lib/bfo-buckets';
import { msg, useText, type Text } from '@/i18n/message';
import type { KnowledgeGraphTarget } from '@/lib/graph-explorer';
import { individualRecords, type IndividualRecord } from '@/lib/graph-explorer-page';

export interface InstanceRow extends IndividualRecord {
  graphLabel: string;
}

type InstanceKey = 'name' | 'class' | 'bucket' | 'graph' | 'iri';

type InstancesSchema = DatabaseSchema<InstanceRow, InstanceKey>;

/** The table's columns: `text` is the page's (`useText()`). `showGraph`: the rows may come
 *  from several graphs. */
function instancesSchema(text: (value: Text) => string, showGraph = true): InstancesSchema {
  const label = (key: InstanceKey) => text(msg(`graph.graphsInstancesTable.columns.${key}`));
  const properties: PropertyDef<InstanceRow, InstanceKey>[] = [
    { key: 'name', label: label('name'), type: 'title', values: (r) => [r.label] },
    { key: 'class', label: label('class'), type: 'select', values: (r) => (r.classLabel ? [r.classLabel] : []) },
    { key: 'bucket', label: label('bucket'), type: 'select', values: (r) => [bfoBucketName(r.bucket, text)] },
    { key: 'graph', label: label('graph'), type: 'select', values: (r) => [r.graphLabel] },
    { key: 'iri', label: label('iri'), type: 'text', values: (r) => [r.uri] },
  ];
  return createSchema<InstanceRow, InstanceKey>(properties.filter((property) => showGraph || property.key !== 'graph'));
}

const TYPES: ViewTypeDef<'table'>[] = [{ type: 'table', label: 'table', icon: Table2 }];
/** One view, kept while the page is open: its tab is the page's. */
const VIEWS: DatabaseViewsOptions<InstanceKey, 'table'> = {
  storagePrefix: 'nexus.graph.instances.views',
  viewTypeLabels: { table: 'table' },
  propertyKeys: ['name', 'class', 'bucket', 'graph', 'iri'],
  titleKey: 'name',
  createView: (type, name) => ({ name, type, visible: ['class', 'bucket', 'graph', 'iri'], filters: [], sort: null, groupBy: null }),
  defaultViews: () => [VIEWS.createView('table', 'instances')],
};

/** The listing's instances as the table's rows: their bucket and their graph's name. */
export function instanceRows(
  items: Parameters<typeof individualRecords>[0],
  bucketOf: (classUri: string) => BfoBucketDef,
  graphLabels: Record<string, string>,
): InstanceRow[] {
  return individualRecords(items, bucketOf).map((record) => ({
    ...record,
    graphLabel: graphLabels[record.graphUri] || record.graphUri.split(/[#/]/).filter(Boolean).pop() || record.graphUri,
  }));
}

function Value({ schema, record, propertyKey }: { schema: InstancesSchema; record: InstanceRow; propertyKey: InstanceKey }) {
  const text = useText();
  if (propertyKey === 'bucket')
    return (
      <span className="inline-flex min-w-0 items-center gap-1.5">
        <span className="h-2.5 w-2.5 shrink-0 rounded-full border" style={{ backgroundColor: record.bucket.color, borderColor: record.bucket.border }} aria-hidden />
        <span className="truncate">{bfoBucketName(record.bucket, text)}</span>
      </span>
    );
  const value = schema.propertyText(record, propertyKey);
  return <span className={value ? 'truncate' : 'text-muted-foreground'} title={propertyKey === 'graph' ? record.graphUri : undefined}>{value || '—'}</span>;
}

/** The rows' export: the table's columns, every row read so far, in the page's language (`text`: its `useText()`). */
export function exportInstances(rows: InstanceRow[], format: UsersExportFormat, text: (value: Text) => string) {
  const { properties } = instancesSchema(text);
  downloadTableExport(
    properties.map((property) => property.label),
    rows.map((row) => properties.map((property) => property.values(row).join(', '))),
    format,
    `instances_${new Date().toISOString().slice(0, 10)}`,
    text(msg('graph.graphsInstancesTable.sheet')),
  );
}

/** The instances of `graphs` (or all), narrowed to `classes`, and how the table shows them.
 *  `showGraph`: the rows may come from several graphs. */
export function useGraphsInstances(
  target: KnowledgeGraphTarget,
  graphs: string[],
  classes: string[],
  enabled: boolean,
  bucketOf: (classUri: string) => BfoBucketDef,
  graphLabels: Record<string, string>,
  showGraph: boolean,
) {
  const text = useText();
  const [search, setSearch] = useState('');
  const [asked, setAsked] = useState('');
  useEffect(() => {
    const timer = window.setTimeout(() => setAsked(search.trim()), 250);
    return () => window.clearTimeout(timer);
  }, [search]);
  const listing = useIndividualsListing(target, graphs, classes, enabled, asked);
  const rows = useMemo(() => instanceRows(listing.items, bucketOf, graphLabels), [listing.items, bucketOf, graphLabels]);
  const schema = useMemo(() => instancesSchema(text, showGraph), [text, showGraph]);
  const views = useDatabaseViews(null, VIEWS);
  const api = useMemo(() => {
    const view = views.activeView;
    return showGraph ? views : { ...views, activeView: { ...view, visible: view.visible.filter((key) => key !== 'graph') } };
  }, [views, showGraph]);
  return { ...listing, rows, schema, api, search, setSearch, asked };
}

type GraphsInstances = ReturnType<typeof useGraphsInstances>;

/** The table's bar, as the Graphs table's: `tabs` on its left, Export at its end. */
export function InstancesBar({ instances, tabs }: { instances: GraphsInstances; tabs?: ReactNode }) {
  const text = useText();
  const { api, schema, rows, search, setSearch } = instances;
  return (
    <ViewBar
      api={api}
      schema={schema}
      viewTypes={TYPES}
      records={rows}
      search={search}
      onSearchChange={setSearch}
      defaultFilterProperty="class"
      iconOnly
      singleRow
      flush
      tabs={tabs ?? <span />}
      actions={<UsersExportMenu onExport={(format) => exportInstances(rows, format, text)} disabled={!rows.length} iconOnly />}
    />
  );
}

export function GraphsInstancesTable({ instances, onOpen }: { instances: GraphsInstances; onOpen?: (row: InstanceRow) => void }) {
  const t = useTranslations('graph.graphsInstancesTable');
  const tc = useTranslations('common');
  const { schema, api, rows } = instances;
  const view = api.activeView;
  const groups = useMemo(() => {
    const { applyFilters, applySort, groupRecords } = schema;
    return groupRecords(applySort(applyFilters(rows, view.filters, view.columnFilters), view.sort), view.groupBy);
  }, [schema, rows, view]);
  const failed = instances.error ? (
    <Notice tone="error">
      <span className="flex flex-wrap items-center gap-3">
        {instances.error}
        <button type="button" className="underline" onClick={instances.retry}>{tc('retry')}</button>
      </span>
    </Notice>
  ) : null;
  if (rows.length === 0) {
    if (failed) return failed;
    if (instances.loading) return <Loading label={t('loading')} />;
    return <p className="graph-database-empty">{t(instances.unindexed ? 'indexing' : instances.asked ? 'noMatch' : 'empty')}</p>;
  }
  const arranged = view.filters.length > 0 || Object.keys(view.columnFilters ?? {}).length > 0 || !!view.sort || !!view.groupBy;
  return (
    <div className="graphs-instances-table">
      {arranged && instances.more ? (
        <p className="py-2 text-xs text-muted-foreground" role="status">{t('loadedOnly', { count: rows.length })}</p>
      ) : null}
      <DatabaseBody
        schema={schema}
        view={view}
        groups={groups}
        facetRecords={rows}
        onViewChange={api.updateActiveView}
        getId={(record) => record.key}
        onOpen={onOpen}
        titleWidth="25%"
        renderCard={() => null}
        renderLeading={(record) => (
          <OntologyTopicIcon subject={{ id: record.classUri, name: record.classLabel || record.label, type: 'entity' }} className="ontology-page-row-icon" />
        )}
        renderValue={(record, key) => <Value schema={schema} record={record} propertyKey={key} />}
      />
      {failed}
      {instances.more && !failed ? (
        <button type="button" className="ontology-dashboard-more" disabled={instances.loading} onClick={instances.loadMore}>
          {instances.loading ? tc('loading') : t('showMore', { count: rows.length })}
        </button>
      ) : null}
    </div>
  );
}
