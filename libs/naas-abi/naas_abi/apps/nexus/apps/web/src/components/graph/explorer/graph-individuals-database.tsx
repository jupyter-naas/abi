'use client';

/**
 * A graph's individuals as a database, as an ontology's Terms (`ontology-terms-database`):
 * Gallery and Table views, a search, filters, a sort, a grouping and the properties shown,
 * saved per workspace. A tile takes its class's BFO bucket colour; opening one shows the
 * individual's page.
 */
import { useEffect, useMemo, useState, type CSSProperties } from 'react';
import { ArrowUpRight, LayoutGrid, Table2 } from 'lucide-react';
import { createSchema, type PropertyDef, type RecordGroup, type ViewConfig } from '@/components/database-view/model';
import { useDatabaseViews, type DatabaseViewsOptions } from '@/components/database-view/use-database-views';
import { ViewBar, type ViewTypeDef } from '@/components/database-view/view-bar';
import { DatabaseBody } from '@/components/database-view/views';
import { OntologyTopicIcon } from '@/components/ontology/ontology-topic-icon';
import { Notice } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
import { readGraph } from '@/hooks/use-graph-request';
import { explorerRequest, type KnowledgeGraphTarget } from '@/lib/graph-explorer';
import type { GraphIndividual, IndividualRecord } from '@/lib/graph-explorer-page';
import '@/components/ontology/ontology-dashboard.css';
import '@/components/ontology/ontology-page.css';

/** The server pages by 100: the database reads up to this many, then says it stopped. */
export const INDIVIDUALS_LIMIT = 500;
const PAGE = 100;
const SHOWN = 48;

export type IndividualKey = 'name' | 'class' | 'bucket' | 'iri' | 'outgoing' | 'incoming' | 'properties';
type IndividualViewType = 'gallery' | 'table';

const numberKey = (value: number | null): string => (value === null ? '' : String(value).padStart(16, '0'));
const count = (value: number | null) => (value === null ? [] : [value.toLocaleString()]);
const bucketName = (record: IndividualRecord) =>
  record.bucket.type === 'Unknown' || record.bucket.type === 'Entity' ? record.bucket.type : `${record.bucket.label} · ${record.bucket.type}`;

const PROPERTIES: PropertyDef<IndividualRecord, IndividualKey>[] = [
  { key: 'name', label: 'Individual', type: 'title', values: (r) => [r.label] },
  { key: 'class', label: 'Class', type: 'select', values: (r) => (r.classLabel ? [r.classLabel] : []) },
  { key: 'bucket', label: 'BFO 7 buckets', type: 'select', values: (r) => [bucketName(r)] },
  { key: 'iri', label: 'IRI', type: 'text', values: (r) => [r.uri] },
  { key: 'outgoing', label: 'Outgoing', type: 'text', values: (r) => count(r.outgoing), sortValue: (r) => numberKey(r.outgoing) },
  { key: 'incoming', label: 'Incoming', type: 'text', values: (r) => count(r.incoming), sortValue: (r) => numberKey(r.incoming) },
  { key: 'properties', label: 'Properties', type: 'text', values: (r) => count(r.properties), sortValue: (r) => numberKey(r.properties) },
];

export const INDIVIDUALS_SCHEMA = createSchema<IndividualRecord, IndividualKey>(PROPERTIES);

const VIEW_TYPE_LABELS: Record<IndividualViewType, string> = { gallery: 'Gallery', table: 'Table' };
const DEFAULT_VISIBLE: Record<IndividualViewType, IndividualKey[]> = {
  gallery: [],
  table: ['class', 'bucket', 'iri', 'outgoing', 'incoming', 'properties'],
};
const OPTIONS: DatabaseViewsOptions<IndividualKey, IndividualViewType> = {
  storagePrefix: 'nexus.graph.individuals.views.v1',
  viewTypeLabels: VIEW_TYPE_LABELS,
  propertyKeys: PROPERTIES.map((p) => p.key),
  titleKey: 'name',
  createView: (type, name) => ({ name, type, visible: DEFAULT_VISIBLE[type], filters: [], sort: null, groupBy: null }),
  defaultViews: () => (['gallery', 'table'] as const).map((type) => OPTIONS.createView(type, VIEW_TYPE_LABELS[type])),
};
const VIEW_TYPES: ViewTypeDef<IndividualViewType>[] = [
  { type: 'gallery', label: VIEW_TYPE_LABELS.gallery, icon: LayoutGrid },
  { type: 'table', label: VIEW_TYPE_LABELS.table, icon: Table2 },
];

function individualGroups(records: IndividualRecord[], view: ViewConfig<IndividualKey, IndividualViewType>, search: string) {
  const { applyFilters, applySearch, applySort, groupRecords } = INDIVIDUALS_SCHEMA;
  return groupRecords(applySort(applySearch(applyFilters(records, view.filters, view.columnFilters), search), view.sort), view.groupBy);
}

function limitGroups(groups: RecordGroup<IndividualRecord>[], limit: number) {
  let left = limit;
  return groups.flatMap((group) => {
    if (left <= 0) return [];
    const records = group.records.slice(0, left);
    left -= records.length;
    return [{ ...group, records }];
  });
}

function PropertyText({ record, propertyKey }: { record: IndividualRecord; propertyKey: IndividualKey }) {
  if (propertyKey === 'bucket')
    return (
      <span className="inline-flex min-w-0 items-center gap-1.5">
        <span className="h-2.5 w-2.5 shrink-0 rounded-full border" style={{ backgroundColor: record.bucket.color, borderColor: record.bucket.border }} aria-hidden />
        <span className="truncate">{bucketName(record)}</span>
      </span>
    );
  const text = INDIVIDUALS_SCHEMA.propertyText(record, propertyKey);
  return <span className={text ? undefined : 'text-muted-foreground'}>{text || '—'}</span>;
}

/** An individual as a Terms tile: its index and bucket, its class's icon, its name, its class. */
function IndividualTile({ record, index, visible, onOpen }: { record: IndividualRecord; index: number; visible: IndividualKey[]; onOpen: () => void }) {
  return (
    <button
      type="button"
      className="ontology-dashboard-tile"
      style={{ '--tile-color': record.bucket.color } as CSSProperties}
      data-individual={record.uri}
      title={`${record.label}\n${record.uri}`}
      onClick={onOpen}
    >
      <span className="ontology-dashboard-tile-index">
        {String(index + 1).padStart(2, '0')}
        <span>{record.bucket.label}</span>
      </span>
      <OntologyTopicIcon subject={{ id: record.classUri, name: record.classLabel || record.label, type: 'entity' }} className="ontology-dashboard-tile-icon" />
      <strong>{record.label}</strong>
      {visible
        .filter((key) => key !== 'name')
        .map((key) => {
          const text = key === 'bucket' ? bucketName(record) : INDIVIDUALS_SCHEMA.propertyText(record, key);
          return text ? (
            <span key={key} className="ontology-page-tile-fact" title={`${INDIVIDUALS_SCHEMA.propertyByKey[key].label}: ${text}`}>
              {text}
            </span>
          ) : null;
        })}
      <span className="ontology-dashboard-tile-meta">
        {record.classLabel || 'Individual'}
        <ArrowUpRight size={12} />
      </span>
    </button>
  );
}

/** Every individual of a graph, page after page, up to `INDIVIDUALS_LIMIT`. */
export function useGraphIndividuals(target: KnowledgeGraphTarget, graphUri: string) {
  const [attempt, setAttempt] = useState(0);
  const key = JSON.stringify([target, graphUri, attempt]);
  const [state, setState] = useState<{ key: string; items: GraphIndividual[]; truncated: boolean; error: string | null; loading: boolean }>({
    key: '', items: [], truncated: false, error: null, loading: true,
  });
  useEffect(() => {
    const controller = new AbortController();
    setState({ key, items: [], truncated: false, error: null, loading: true });
    void (async () => {
      const items: GraphIndividual[] = [];
      let more = true;
      while (more && items.length < INDIVIDUALS_LIMIT) {
        const read = explorerRequest(target, 'instances', { graph_uris: [graphUri], class_uris: [], search: '', offset: items.length, limit: PAGE });
        const page = await readGraph<{ items: GraphIndividual[]; has_more: boolean }>(read.endpoint, JSON.stringify(read.body), controller.signal);
        items.push(...page.items.map((item) => ({ ...item, graph_uri: item.graph_uri || graphUri })));
        more = page.has_more && page.items.length > 0;
      }
      if (!controller.signal.aborted) setState({ key, items, truncated: more, error: null, loading: false });
    })().catch((error: unknown) => {
      if (!controller.signal.aborted)
        setState({ key, items: [], truncated: false, error: error instanceof Error ? error.message : 'Could not load the individuals.', loading: false });
    });
    return () => controller.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- keyed by the target, the graph and the attempt
  }, [key]);
  const current = state.key === key ? state : { key, items: [], truncated: false, error: null, loading: true };
  return { ...current, retry: () => setAttempt((value) => value + 1) };
}

export function GraphIndividualsDatabase({
  workspaceId,
  records,
  loading,
  error,
  truncated,
  onRetry,
  onOpen,
}: {
  workspaceId: string | null;
  records: IndividualRecord[];
  loading: boolean;
  error: string | null;
  truncated: boolean;
  onRetry: () => void;
  onOpen?: (record: IndividualRecord) => void;
}) {
  const api = useDatabaseViews(workspaceId, OPTIONS);
  const [search, setSearch] = useState('');
  const [limit, setLimit] = useState(SHOWN);
  const view = api.activeView;
  const shown = useMemo(() => individualGroups(records, view, search), [records, view, search]);
  const total = shown.reduce((n, group) => n + group.records.length, 0);
  const visibleGroups = useMemo(() => limitGroups(shown, limit), [shown, limit]);
  const open = onOpen ?? (() => undefined);
  let index = 0;

  return (
    <div className="ontology-page-database graph-individuals-database">
      <ViewBar
        api={api}
        schema={INDIVIDUALS_SCHEMA}
        viewTypes={VIEW_TYPES}
        records={records}
        search={search}
        onSearchChange={(value) => {
          setSearch(value);
          setLimit(SHOWN);
        }}
        count={total}
        countLabel={(n) => `${n.toLocaleString()} ${n === 1 ? 'individual' : 'individuals'}`}
        defaultFilterProperty="class"
        groupedTypes={[]}
        iconOnly
        singleRow
        flush
      />
      {truncated ? (
        <p className="text-xs text-muted-foreground" role="status">
          The first {INDIVIDUALS_LIMIT.toLocaleString()} individuals of this graph. Search them on Overview to reach the others.
        </p>
      ) : null}
      {error ? (
        <Notice tone="error">
          {error}{' '}
          <button type="button" className="underline" onClick={onRetry}>
            Retry
          </button>
        </Notice>
      ) : loading || !(api.hydrated || !workspaceId) ? (
        <Loading label="Loading individuals…" />
      ) : total === 0 ? (
        <p className="ontology-dashboard-empty">{records.length ? 'No individual matches this view. Change the search or the filters.' : 'This graph holds no individuals.'}</p>
      ) : (
        <>
          {view.type === 'gallery' ? (
            visibleGroups.map((group) => {
              const grid = (
                <div className="ontology-dashboard-grid" aria-label={group.key === '__all__' ? 'Individuals' : group.label}>
                  {group.records.map((record) => (
                    <IndividualTile key={record.key} record={record} index={index++} visible={view.visible} onOpen={() => open(record)} />
                  ))}
                </div>
              );
              return group.key === '__all__' ? (
                <div key={group.key}>{grid}</div>
              ) : (
                <section className="ontology-dashboard-group" key={group.key} aria-label={group.label}>
                  <h3>
                    {group.label}
                    <span>{group.records.length}</span>
                  </h3>
                  {grid}
                </section>
              );
            })
          ) : (
            <DatabaseBody
              schema={INDIVIDUALS_SCHEMA}
              view={view}
              groups={visibleGroups}
              facetRecords={records}
              onViewChange={api.updateActiveView}
              getId={(record) => record.key}
              onOpen={open}
              renderCard={(record, visible) => <IndividualTile record={record} index={0} visible={visible} onOpen={() => open(record)} />}
              renderLeading={(record) => (
                <OntologyTopicIcon subject={{ id: record.classUri, name: record.classLabel || record.label, type: 'entity' }} className="ontology-page-row-icon" />
              )}
              renderValue={(record, key) => <PropertyText record={record} propertyKey={key} />}
            />
          )}
          {total > limit ? (
            <button type="button" className="ontology-dashboard-more" onClick={() => setLimit(limit + SHOWN)}>
              Show more individuals ({limit} of {total})
            </button>
          ) : null}
        </>
      )}
    </div>
  );
}
