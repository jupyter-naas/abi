'use client';

/**
 * A graph's individuals as a database, as an ontology's Terms (`ontology-terms-database`):
 * Table and Gallery views, a search, filters, a sort, a grouping and the properties shown,
 * saved per workspace, and Export of the view's rows. A tile takes its class's BFO bucket colour; opening one shows the
 * individual's page.
 */
import { useEffect, useMemo, useState, type CSSProperties, type ReactNode } from 'react';
import { ArrowUpRight, LayoutGrid, Table2 } from 'lucide-react';
import { useFormatter, useTranslations } from 'next-intl';
import { createSchema, type DatabaseSchema, type PropertyDef, type RecordGroup, type ViewConfig } from '@/components/database-view/model';
import { useDatabaseViews, type DatabaseViewsOptions } from '@/components/database-view/use-database-views';
import { ViewBar, type ViewTypeDef } from '@/components/database-view/view-bar';
import { DatabaseBody, useGroupLabel } from '@/components/database-view/views';
import { OntologyTopicIcon } from '@/components/ontology/ontology-topic-icon';
import { UsersExportMenu } from '@/components/settings/users-table/users-table-actions';
import { downloadTableExport, type UsersExportFormat } from '@/components/settings/users-table/users-table-export';
import { Notice } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
import { readGraph } from '@/hooks/use-graph-request';
import { errorText, msg, useText, type Message } from '@/i18n/message';
import { bfoBucketName } from '@/lib/bfo-buckets';
import { explorerRequest, type KnowledgeGraphTarget } from '@/lib/graph-explorer';
import type { GraphIndividual, IndividualRecord } from '@/lib/graph-explorer-page';
import '@/components/ontology/ontology-dashboard.css';
import '@/components/ontology/ontology-page.css';

/** The server pages by 100: the database reads up to this many, then says it stopped. */
export const INDIVIDUALS_LIMIT = 500;
const PAGE = 100;
const SHOWN = 48;

export type IndividualKey = 'name' | 'class' | 'bucket' | 'iri' | 'outgoing' | 'incoming' | 'properties';
export type IndividualViewType = 'gallery' | 'table';

const numberKey = (value: number | null): string => (value === null ? '' : String(value).padStart(16, '0'));

/** The keys of an individual's properties, in their order. */
export const INDIVIDUAL_KEYS: IndividualKey[] = ['name', 'class', 'bucket', 'iri', 'outgoing', 'incoming', 'properties'];

export type IndividualsSchema = DatabaseSchema<IndividualRecord, IndividualKey>;

/** The individuals' columns, in the page's language (names, bucket names, counts). */
export function useIndividualsSchema(): IndividualsSchema {
  const t = useTranslations('graph.graphIndividualsDatabase.columns');
  const tCommon = useTranslations('common');
  const text = useText();
  const format = useFormatter();
  return useMemo(() => {
    const count = (value: number | null) => (value === null ? [] : [format.number(value)]);
    const properties: PropertyDef<IndividualRecord, IndividualKey>[] = [
      { key: 'name', label: tCommon('instance'), type: 'title', values: (r) => [r.label] },
      { key: 'class', label: tCommon('class'), type: 'select', values: (r) => (r.classLabel ? [r.classLabel] : []) },
      { key: 'bucket', label: t('bucket'), type: 'select', values: (r) => [bfoBucketName(r.bucket, text)] },
      { key: 'iri', label: t('iri'), type: 'text', values: (r) => [r.uri] },
      { key: 'outgoing', label: t('outgoing'), type: 'text', values: (r) => count(r.outgoing), sortValue: (r) => numberKey(r.outgoing) },
      { key: 'incoming', label: t('incoming'), type: 'text', values: (r) => count(r.incoming), sortValue: (r) => numberKey(r.incoming) },
      { key: 'properties', label: t('properties'), type: 'text', values: (r) => count(r.properties), sortValue: (r) => numberKey(r.properties) },
    ];
    return createSchema<IndividualRecord, IndividualKey>(properties);
  }, [t, text, format]);
}

const DEFAULT_VISIBLE: Record<IndividualViewType, IndividualKey[]> = {
  gallery: [],
  table: ['class', 'bucket', 'iri', 'outgoing', 'incoming', 'properties'],
};
const VIEW_ICONS = { table: Table2, gallery: LayoutGrid } as const;

/** The saved views' options and the view types, named in the page's language. */
function useIndividualViews() {
  const t = useTranslations('graph.graphIndividualsDatabase.views');
  const tCommon = useTranslations('common');
  return useMemo(() => {
    const labels: Record<IndividualViewType, string> = { gallery: tCommon('gallery'), table: tCommon('table') };
    const options: DatabaseViewsOptions<IndividualKey, IndividualViewType> = {
      // v2: Table comes first.
      storagePrefix: 'nexus.graph.individuals.views.v2',
      viewTypeLabels: labels,
      propertyKeys: INDIVIDUAL_KEYS,
      titleKey: 'name',
      createView: (type, name) => ({ name, type, visible: DEFAULT_VISIBLE[type], filters: [], sort: null, groupBy: null }),
      defaultViews: () => (['table', 'gallery'] as const).map((type) => options.createView(type, labels[type])),
    };
    const types: ViewTypeDef<IndividualViewType>[] = (['table', 'gallery'] as const).map((type) => ({ type, label: labels[type], icon: VIEW_ICONS[type] }));
    return { options, types };
  }, [t]);
}

function individualGroups(schema: IndividualsSchema, records: IndividualRecord[], view: ViewConfig<IndividualKey, IndividualViewType>, search: string) {
  const { applyFilters, applySearch, applySort, groupRecords } = schema;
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

function PropertyText({ schema, record, propertyKey }: { schema: IndividualsSchema; record: IndividualRecord; propertyKey: IndividualKey }) {
  const text = useText();
  if (propertyKey === 'bucket')
    return (
      <span className="inline-flex min-w-0 items-center gap-1.5">
        <span className="h-2.5 w-2.5 shrink-0 rounded-full border" style={{ backgroundColor: record.bucket.color, borderColor: record.bucket.border }} aria-hidden />
        <span className="truncate">{bfoBucketName(record.bucket, text)}</span>
      </span>
    );
  const value = schema.propertyText(record, propertyKey);
  return <span className={value ? undefined : 'text-muted-foreground'}>{value || '—'}</span>;
}

/** An individual as a Terms tile: its index and bucket, its class's icon, its name, its class. */
function IndividualTile({ schema, record, index, visible, onOpen }: { schema: IndividualsSchema; record: IndividualRecord; index: number; visible: IndividualKey[]; onOpen: () => void }) {
  const t = useTranslations('graph.graphIndividualsDatabase');
  const tCommon = useTranslations('common');
  const text = useText();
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
        <span>{text(record.bucket.label)}</span>
      </span>
      <OntologyTopicIcon subject={{ id: record.classUri, name: record.classLabel || record.label, type: 'entity' }} className="ontology-dashboard-tile-icon" />
      <strong>{record.label}</strong>
      {visible
        .filter((key) => key !== 'name')
        .map((key) => {
          const value = key === 'bucket' ? bfoBucketName(record.bucket, text) : schema.propertyText(record, key);
          return value ? (
            <span key={key} className="ontology-page-tile-fact" title={t('factTitle', { label: schema.propertyByKey[key].label, value })}>
              {value}
            </span>
          ) : null;
        })}
      <span className="ontology-dashboard-tile-meta">
        {record.classLabel || tCommon('instance')}
        <ArrowUpRight size={12} />
      </span>
    </button>
  );
}

/** Every individual of a graph, page after page, up to `INDIVIDUALS_LIMIT`. */
/**
 * The graph's first individuals, or with `search` those whose label or IRI holds it (the
 * server's search, over the whole graph); `null` reads nothing.
 */
export function useGraphIndividuals(target: KnowledgeGraphTarget, graphUri: string, search: string | null = '') {
  const text = useText();
  const [attempt, setAttempt] = useState(0);
  const key = JSON.stringify([target, graphUri, attempt, search]);
  const [state, setState] = useState<{ key: string; items: GraphIndividual[]; truncated: boolean; error: Message | null; loading: boolean }>({
    key: '', items: [], truncated: false, error: null, loading: true,
  });
  useEffect(() => {
    const controller = new AbortController();
    if (search === null) {
      setState({ key, items: [], truncated: false, error: null, loading: false });
      return () => controller.abort();
    }
    setState({ key, items: [], truncated: false, error: null, loading: true });
    void (async () => {
      const items: GraphIndividual[] = [];
      let more = true;
      while (more && items.length < INDIVIDUALS_LIMIT) {
        const read = explorerRequest(target, 'instances', { graph_uris: [graphUri], class_uris: [], search, offset: items.length, limit: PAGE });
        const page = await readGraph<{ items: GraphIndividual[]; has_more: boolean }>(read.endpoint, JSON.stringify(read.body), controller.signal);
        items.push(...page.items.map((item) => ({ ...item, graph_uri: item.graph_uri || graphUri })));
        more = page.has_more && page.items.length > 0;
        // Each page shows as it lands: the table does not wait for the last one.
        if (more && items.length < INDIVIDUALS_LIMIT && !controller.signal.aborted)
          setState({ key, items: [...items], truncated: false, error: null, loading: true });
      }
      if (!controller.signal.aborted) setState({ key, items, truncated: more, error: null, loading: false });
    })().catch((error: unknown) => {
      if (!controller.signal.aborted)
        setState({ key, items: [], truncated: false, error: errorText(error, msg('graph.graphIndividualsDatabase.loadFailed')), loading: false });
    });
    return () => controller.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- keyed by the target, the graph and the attempt
  }, [key]);
  const current = state.key === key ? state : { key, items: [], truncated: false, error: null, loading: search !== null };
  return { ...current, error: current.error ? text(current.error) : null, retry: () => setAttempt((value) => value + 1) };
}

export function GraphIndividualsDatabase({
  workspaceId,
  records,
  loading,
  error,
  truncated,
  searchedServer = false,
  onSearch,
  onRetry,
  exportName = 'instances',
  onOpen,
  leadingTabs,
  viewType,
  onViewType,
}: {
  /** Tabs before the views (the graph's views, in the Individuals tab). */
  leadingTabs?: ReactNode;
  /** The view type the page asks for (its URL): the first view of that type is shown. */
  viewType?: IndividualViewType;
  /** A view was picked in the bar: the page keeps its type (its URL). */
  onViewType?: (type: IndividualViewType) => void;
  workspaceId: string | null;
  records: IndividualRecord[];
  loading: boolean;
  error: string | null;
  /** The graph holds more individuals than were read. */
  truncated: boolean;
  /** The records are the server's answer to the search. */
  searchedServer?: boolean;
  /** Told what is typed in the search (the page may ask the server). */
  onSearch?: (search: string) => void;
  onRetry: () => void;
  /** The export's file name, before its date. */
  exportName?: string;
  onOpen?: (record: IndividualRecord) => void;
}) {
  const t = useTranslations('graph.graphIndividualsDatabase');
  const tc = useTranslations('common');
  const groupLabel = useGroupLabel();
  const schema = useIndividualsSchema();
  const { options, types } = useIndividualViews();
  const views = useDatabaseViews(workspaceId, options);
  // The page's URL says which type of view shows; a view picked in the bar tells it back.
  const { hydrated, activeView: current, views: saved, selectView } = views;
  useEffect(() => {
    if (!viewType || !hydrated || current.type === viewType) return;
    const match = saved.find((item) => item.type === viewType);
    if (match) selectView(match.id);
  }, [viewType, hydrated, current.type, saved, selectView]);
  const api = useMemo(
    () => ({
      ...views,
      selectView: (id: string) => {
        views.selectView(id);
        const picked = views.views.find((item) => item.id === id);
        if (picked) onViewType?.(picked.type);
      },
    }),
    [views, onViewType],
  );
  const [search, setSearch] = useState('');
  const [limit, setLimit] = useState(SHOWN);
  const view = api.activeView;
  const shown = useMemo(() => individualGroups(schema, records, view, search), [schema, records, view, search]);
  const total = shown.reduce((n, group) => n + group.records.length, 0);
  const visibleGroups = useMemo(() => limitGroups(shown, limit), [shown, limit]);
  const open = onOpen ?? (() => undefined);
  let index = 0;

  /** The rows of the view, every one of them (not only those shown), with its columns. */
  const exportRows = (format: UsersExportFormat) => {
    const columns = schema.properties.filter((property) => property.key === 'name' || view.visible.includes(property.key));
    downloadTableExport(
      columns.map((property) => property.label),
      shown.flatMap((group) => group.records).map((record) => columns.map((property) => property.values(record).join(', '))),
      format,
      `${exportName}_${new Date().toISOString().slice(0, 10)}`,
      tc('instances'),
    );
  };

  return (
    <div className="ontology-page-database graph-individuals-database">
      <ViewBar
        api={api}
        schema={schema}
        viewTypes={types}
        records={records}
        search={search}
        onSearchChange={(value) => {
          setSearch(value);
          setLimit(SHOWN);
          onSearch?.(value);
        }}
        actions={view.type === 'table' ? <UsersExportMenu onExport={exportRows} disabled={total === 0} iconOnly /> : undefined}
        count={total}
        countLabel={(n) => tc('instanceCount', { count: n })}
        defaultFilterProperty="class"
        groupedTypes={[]}
        iconOnly
        singleRow
        flush
        leadingTabs={leadingTabs}
      />
      {truncated ? (
        <p className="text-xs text-muted-foreground" role="status">
          {searchedServer
            ? records.length >= INDIVIDUALS_LIMIT
              ? t('searchedServerFirst', { count: INDIVIDUALS_LIMIT })
              : t('searchedServer')
            : t('truncated', { count: INDIVIDUALS_LIMIT })}
        </p>
      ) : null}
      {error ? (
        <Notice tone="error">
          {error}{' '}
          <button type="button" className="underline" onClick={onRetry}>
            {tc('retry')}
          </button>
        </Notice>
      ) : (loading && records.length === 0) || !(api.hydrated || !workspaceId) ? (
        <Loading label={t('loading')} />
      ) : total === 0 ? (
        <p className="ontology-dashboard-empty">{records.length ? t('noMatch') : t('empty')}</p>
      ) : (
        <>
          {view.type === 'gallery' ? (
            visibleGroups.map((group) => {
              const grid = (
                <div className="ontology-dashboard-grid" aria-label={group.key === '__all__' ? tc('instances') : groupLabel(group)}>
                  {group.records.map((record) => (
                    <IndividualTile key={record.key} schema={schema} record={record} index={index++} visible={view.visible} onOpen={() => open(record)} />
                  ))}
                </div>
              );
              return group.key === '__all__' ? (
                <div key={group.key}>{grid}</div>
              ) : (
                <section className="ontology-dashboard-group" key={group.key} aria-label={groupLabel(group)}>
                  <h3>
                    {groupLabel(group)}
                    <span>{group.records.length}</span>
                  </h3>
                  {grid}
                </section>
              );
            })
          ) : (
            <DatabaseBody
              schema={schema}
              view={view}
              groups={visibleGroups}
              facetRecords={records}
              onViewChange={api.updateActiveView}
              getId={(record) => record.key}
              onOpen={open}
              titleWidth="25%"
              renderCard={(record, visible) => <IndividualTile schema={schema} record={record} index={0} visible={visible} onOpen={() => open(record)} />}
              renderLeading={(record) => (
                <OntologyTopicIcon subject={{ id: record.classUri, name: record.classLabel || record.label, type: 'entity' }} className="ontology-page-row-icon" />
              )}
              renderValue={(record, key) => <PropertyText schema={schema} record={record} propertyKey={key} />}
            />
          )}
          {total > limit ? (
            <button type="button" className="ontology-dashboard-more" onClick={() => setLimit(limit + SHOWN)}>
              {t('showMore', { shown: limit, count: total })}
            </button>
          ) : null}
        </>
      )}
    </div>
  );
}
