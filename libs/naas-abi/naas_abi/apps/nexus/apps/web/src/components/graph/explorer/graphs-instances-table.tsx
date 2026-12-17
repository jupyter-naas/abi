'use client';

/**
 * The Knowledge graph's Instances tab: the instances of the graphs listed, A-Z, as the Graphs
 * table (database-view). Its first 50 are the sidebar's A-Z preview, read once for both;
 * the next come 50 at a time. A row opens the instance's page.
 */
import { useMemo, useState } from 'react';
import { createSchema, type PropertyDef, type ViewConfig } from '@/components/database-view/model';
import { DatabaseBody } from '@/components/database-view/views';
import { OntologyTopicIcon } from '@/components/ontology/ontology-topic-icon';
import { UsersExportMenu } from '@/components/settings/users-table/users-table-actions';
import { downloadTableExport, type UsersExportFormat } from '@/components/settings/users-table/users-table-export';
import { Notice } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
import { useIndividualsListing } from '@/hooks/use-graph-search';
import { bfoBucketName, type BfoBucketDef } from '@/lib/bfo-buckets';
import { individualRecords, type IndividualRecord } from '@/lib/graph-explorer-page';

export interface InstanceRow extends IndividualRecord {
  graphLabel: string;
}

type InstanceKey = 'name' | 'class' | 'bucket' | 'graph' | 'iri';

const PROPERTIES: PropertyDef<InstanceRow, InstanceKey>[] = [
  { key: 'name', label: 'Instance', type: 'title', values: (r) => [r.label] },
  { key: 'class', label: 'Class', type: 'select', values: (r) => (r.classLabel ? [r.classLabel] : []) },
  { key: 'bucket', label: 'BFO 7 buckets', type: 'select', values: (r) => [bfoBucketName(r.bucket)] },
  { key: 'graph', label: 'Graph', type: 'select', values: (r) => [r.graphLabel] },
  { key: 'iri', label: 'IRI', type: 'text', values: (r) => [r.uri] },
];
const SCHEMA = createSchema<InstanceRow, InstanceKey>(PROPERTIES);
const TABLE: ViewConfig<InstanceKey, 'table'> = {
  id: 'instances',
  name: 'Instances',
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

function Value({ record, propertyKey }: { record: InstanceRow; propertyKey: InstanceKey }) {
  if (propertyKey === 'bucket')
    return (
      <span className="inline-flex min-w-0 items-center gap-1.5">
        <span className="h-2.5 w-2.5 shrink-0 rounded-full border" style={{ backgroundColor: record.bucket.color, borderColor: record.bucket.border }} aria-hidden />
        <span className="truncate">{bfoBucketName(record.bucket)}</span>
      </span>
    );
  const text = SCHEMA.propertyText(record, propertyKey);
  return <span className={text ? 'truncate' : 'text-muted-foreground'} title={propertyKey === 'graph' ? record.graphUri : undefined}>{text || '—'}</span>;
}

/** The rows' export: the table's columns, every row read so far. */
export function exportInstances(rows: InstanceRow[], format: UsersExportFormat) {
  downloadTableExport(
    PROPERTIES.map((property) => property.label),
    rows.map((row) => PROPERTIES.map((property) => property.values(row).join(', '))),
    format,
    `instances_${new Date().toISOString().slice(0, 10)}`,
    'Instances',
  );
}

export function useGraphsInstances(workspaceId: string, graphs: string[], enabled: boolean, bucketOf: (classUri: string) => BfoBucketDef, graphLabels: Record<string, string>) {
  const listing = useIndividualsListing(workspaceId, graphs, [], enabled);
  const rows = useMemo(() => instanceRows(listing.items, bucketOf, graphLabels), [listing.items, bucketOf, graphLabels]);
  return { ...listing, rows };
}

export function GraphsInstancesTable({
  listing,
  onOpen,
}: {
  listing: ReturnType<typeof useGraphsInstances>;
  onOpen?: (row: InstanceRow) => void;
}) {
  const [view, setView] = useState(TABLE);
  const groups = useMemo(() => {
    const { applyFilters, applySort, groupRecords } = SCHEMA;
    return groupRecords(applySort(applyFilters(listing.rows, view.filters, view.columnFilters), view.sort), view.groupBy);
  }, [listing.rows, view]);
  const open = onOpen ?? (() => undefined);
  if (listing.error)
    return <Notice tone="error">{listing.error}</Notice>;
  if (listing.loading && listing.rows.length === 0) return <Loading label="Loading instances…" />;
  if (listing.unindexed && listing.rows.length === 0)
    return <p className="graph-database-empty">These graphs are still being indexed: their instances list once their counts are computed.</p>;
  if (listing.rows.length === 0) return <p className="graph-database-empty">No instances in these graphs.</p>;
  return (
    <div className="graphs-instances-table">
      <DatabaseBody
        schema={SCHEMA}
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
        renderValue={(record, key) => <Value record={record} propertyKey={key} />}
      />
      {listing.more ? (
        <button type="button" className="ontology-dashboard-more" disabled={listing.loading} onClick={listing.loadMore}>
          {listing.loading ? 'Loading…' : `Show more instances (${listing.rows.length.toLocaleString()} shown)`}
        </button>
      ) : null}
    </div>
  );
}
