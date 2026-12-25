'use client';

/**
 * The instances of several graphs or of a class, A-Z, as the Graphs table (database-view):
 * the Knowledge graph's Instances tab (a workspace's, an organization's, the platform's) and
 * the sidebar's class picks. In a workspace its first 50 are the sidebar's A-Z preview, read
 * once for both; the next come 50 at a time. A row opens the instance's page.
 */
import { useMemo, useState } from 'react';
import { useTranslations } from 'next-intl';
import { createSchema, type DatabaseSchema, type PropertyDef, type ViewConfig } from '@/components/database-view/model';
import { DatabaseBody } from '@/components/database-view/views';
import { OntologyTopicIcon } from '@/components/ontology/ontology-topic-icon';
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

/** The table's columns: `text` is the page's (`useText()`). */
function instancesSchema(text: (value: Text) => string): InstancesSchema {
  const label = (key: InstanceKey) => text(msg(`graph.graphsInstancesTable.columns.${key}`));
  const properties: PropertyDef<InstanceRow, InstanceKey>[] = [
    { key: 'name', label: label('name'), type: 'title', values: (r) => [r.label] },
    { key: 'class', label: label('class'), type: 'select', values: (r) => (r.classLabel ? [r.classLabel] : []) },
    { key: 'bucket', label: label('bucket'), type: 'select', values: (r) => [bfoBucketName(r.bucket, text)] },
    { key: 'graph', label: label('graph'), type: 'select', values: (r) => [r.graphLabel] },
    { key: 'iri', label: label('iri'), type: 'text', values: (r) => [r.uri] },
  ];
  return createSchema<InstanceRow, InstanceKey>(properties);
}

const TABLE: ViewConfig<InstanceKey, 'table'> = {
  id: 'instances',
  name: 'instances',
  type: 'table',
  visible: ['class', 'bucket', 'graph', 'iri'],
  filters: [],
  sort: null,
  groupBy: null,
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

export function useGraphsInstances(
  target: KnowledgeGraphTarget,
  graphs: string[],
  classes: string[],
  enabled: boolean,
  bucketOf: (classUri: string) => BfoBucketDef,
  graphLabels: Record<string, string>,
) {
  const listing = useIndividualsListing(target, graphs, classes, enabled);
  const rows = useMemo(() => instanceRows(listing.items, bucketOf, graphLabels), [listing.items, bucketOf, graphLabels]);
  return { ...listing, rows };
}

export function GraphsInstancesTable({
  listing,
  showGraph,
  onOpen,
}: {
  listing: ReturnType<typeof useGraphsInstances>;
  /** The Graph column: the rows may come from several graphs. */
  showGraph: boolean;
  onOpen?: (row: InstanceRow) => void;
}) {
  const t = useTranslations('graph.graphsInstancesTable');
  const tc = useTranslations('common');
  const text = useText();
  const schema = useMemo(() => instancesSchema(text), [text]);
  const [kept, setView] = useState(TABLE);
  // Whether there are several graphs may be known after the first render.
  const view = useMemo(() => (showGraph ? kept : { ...kept, visible: kept.visible.filter((key) => key !== 'graph') }), [kept, showGraph]);
  const groups = useMemo(() => {
    const { applyFilters, applySort, groupRecords } = schema;
    return groupRecords(applySort(applyFilters(listing.rows, view.filters, view.columnFilters), view.sort), view.groupBy);
  }, [schema, listing.rows, view]);
  const open = onOpen ?? (() => undefined);
  const failed = listing.error ? (
    <Notice tone="error">
      <span className="flex flex-wrap items-center gap-3">
        {listing.error}
        <button type="button" className="underline" onClick={listing.retry}>{tc('retry')}</button>
      </span>
    </Notice>
  ) : null;
  if (failed && listing.rows.length === 0) return failed;
  if (listing.loading && listing.rows.length === 0) return <Loading label={t('loading')} />;
  if (listing.unindexed && listing.rows.length === 0)
    return <p className="graph-database-empty">{t('indexing')}</p>;
  if (listing.rows.length === 0) return <p className="graph-database-empty">{t('empty')}</p>;
  return (
    <div className="graphs-instances-table">
      <DatabaseBody
        schema={schema}
        view={view}
        groups={groups}
        facetRecords={listing.rows}
        onViewChange={(patch) => setView((current) => ({ ...current, ...patch }))}
        getId={(record) => record.key}
        onOpen={open}
        titleWidth="25%"
        renderCard={() => null}
        renderLeading={(record) => (
          <OntologyTopicIcon subject={{ id: record.classUri, name: record.classLabel || record.label, type: 'entity' }} className="ontology-page-row-icon" />
        )}
        renderValue={(record, key) => <Value schema={schema} record={record} propertyKey={key} />}
      />
      {failed}
      {listing.more && !failed ? (
        <button type="button" className="ontology-dashboard-more" disabled={listing.loading} onClick={listing.loadMore}>
          {listing.loading ? tc('loading') : t('showMore', { count: listing.rows.length })}
        </button>
      ) : null}
    </div>
  );
}
