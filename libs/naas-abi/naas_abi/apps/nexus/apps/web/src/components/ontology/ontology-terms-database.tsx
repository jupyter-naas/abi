'use client';

/**
 * One ontology's terms as a database: the type picked in the sidebar ("All types") decides
 * the rows and the columns; each type keeps its own views (sort, filters, properties), saved
 * per workspace. The Gallery keeps the type tiles. Opening a term shows its dictionary entry.
 */
import { useEffect, useMemo, useRef, useState, type CSSProperties } from 'react';
import { ArrowUpRight, LayoutGrid, List, Share2, Table2 } from 'lucide-react';
import type { RecordGroup, ViewConfig } from '@/components/database-view/model';
import { useDatabaseViews } from '@/components/database-view/use-database-views';
import { ViewBar, type ViewTypeDef } from '@/components/database-view/view-bar';
import { DatabaseBody } from '@/components/database-view/views';
import { DASHBOARD_KINDS, type DashboardRestriction } from '@/lib/ontology-dashboard';
import type { DictionaryTerm } from '@/lib/ontology-dictionary-tree';
import { TERMS_SCHEMA, limitGroups, termCatalogViewsFor, termGroups, termNetworkViewsFor, termRecords, termViewsFor, type TermKey, type TermRecord, type TermViewType, type TermsKind } from '@/lib/ontology-page';
import { OntologyFileNetwork } from './ontology-file-network';
import { OntologyTopicIcon } from './ontology-topic-icon';
import './ontology-dashboard.css';
import './ontology-page.css';

const PAGE_SIZE = 48;
const VIEW_TYPES: ViewTypeDef<TermViewType>[] = [
  { type: 'gallery', label: 'Gallery', icon: LayoutGrid },
  { type: 'table', label: 'Table', icon: Table2 },
  { type: 'list', label: 'List', icon: List },
  { type: 'network', label: 'Network', icon: Share2 },
];
const CATALOG_VIEW_TYPES = VIEW_TYPES.filter((item) => item.type === 'gallery' || item.type === 'table');
const NETWORK_VIEW_TYPES = VIEW_TYPES.filter((item) => item.type === 'network');
const DRAWN_TYPES: TermViewType[] = ['network'];

function isListed(view: ViewConfig<TermKey, TermViewType>): view is ViewConfig<TermKey, 'table' | 'list'> {
  return view.type === 'table' || view.type === 'list';
}
const tint = (color: string) => ({ '--tile-color': color } as CSSProperties);
const family = (type: TermRecord['type']) => DASHBOARD_KINDS.find(item => item.type === type) || DASHBOARD_KINDS[0];

function PropertyText({ record, propertyKey }: { record: TermRecord; propertyKey: TermKey }) {
  const text = TERMS_SCHEMA.propertyText(record, propertyKey);
  return <span className={text ? undefined : 'text-muted-foreground'}>{text || '—'}</span>;
}

/** Today's type tile (a restriction reads subject → property constraint target). */
function TermTile({ record, index, visible, onOpen }: { record: TermRecord; index: number; visible: TermKey[]; onOpen: () => void }) {
  const kind = family(record.type);
  const restriction = record.type === 'restriction';
  const label = restriction ? `${record.name} → ${record.property} ${record.constraint} ${record.target}` : record.name;
  return <button type="button" className={`ontology-dashboard-tile${restriction ? ' ontology-dashboard-restriction' : ''}`} style={tint(kind.color)}
    data-term={record.key} title={`${label}\n${record.definition || record.iri}`} onClick={onOpen}>
    <span className="ontology-dashboard-tile-index">{String(index + 1).padStart(2, '0')}<span>{kind.symbol}</span></span>
    <OntologyTopicIcon subject={record.term} className="ontology-dashboard-tile-icon" />
    <strong>{label}</strong>
    {visible.map(key => {
      const text = TERMS_SCHEMA.propertyText(record, key);
      return text ? <span key={key} className="ontology-page-tile-fact" title={`${TERMS_SCHEMA.propertyByKey[key].label}: ${text}`}>{text}</span> : null;
    })}
    <span className="ontology-dashboard-tile-meta">{kind.label}<ArrowUpRight size={12} /></span>
  </button>;
}

function TermGallery({ groups, visible, onOpen }: { groups: RecordGroup<TermRecord>[]; visible: TermKey[]; onOpen: (record: TermRecord) => void }) {
  let index = 0;
  return <>{groups.map(group => {
    const grid = <div className="ontology-dashboard-grid" aria-label={group.key === '__all__' ? 'Terms' : group.label}>
      {group.records.map(record => <TermTile key={record.key} record={record} index={index++} visible={visible} onOpen={() => onOpen(record)} />)}
    </div>;
    return group.key === '__all__' ? <div key={group.key}>{grid}</div>
      : <section className="ontology-dashboard-group" key={group.key} aria-label={group.label}><h3>{group.label}<span>{group.records.length}</span></h3>{grid}</section>;
  })}</>;
}

export function OntologyTermsDatabase({ workspaceId, kind, records, emptyLabel, onOpen, initialType, graph, catalog = false, network = false }: {
  workspaceId: string | null;
  /** The type the sidebar picked: its views and columns. */
  kind: TermsKind;
  records: TermRecord[];
  emptyLabel: string;
  onOpen: (record: TermRecord) => void;
  /** Open this layout once the saved views are read (`network` from `view=network`). */
  initialType?: TermViewType;
  /** Gallery and Table only, for the Terms tab. */
  catalog?: boolean;
  /** The Network tab: 7 buckets views, with the view bar kept so a new one can be added. */
  network?: boolean;
  /** The ontology's classes, drawn when the BFO 7 Buckets view is open. */
  graph?: {
    path: string;
    fileTerms: DictionaryTerm[];
    restrictions: DashboardRestriction[];
    terms: DictionaryTerm[];
    selectedNodeId: string | null;
    onSelect: (nodeId: string | null) => void;
    onOpenTerm: (term: DictionaryTerm) => void;
    onExploreTerm: (term: DictionaryTerm) => void;
  };
}) {
  const api = useDatabaseViews(workspaceId, network ? termNetworkViewsFor(kind) : catalog ? termCatalogViewsFor(kind) : termViewsFor(kind));
  const [search, setSearch] = useState('');
  const [limit, setLimit] = useState(PAGE_SIZE);
  const [zones, setZones] = useState(true);
  const [restrictionsOn, setRestrictionsOn] = useState(true);
  const [objectPropertiesOn, setObjectPropertiesOn] = useState(false);
  const opened = useRef(false);
  const view = api.activeView;
  useEffect(() => {
    if (!initialType || !api.hydrated || opened.current) return;
    opened.current = true;
    const found = api.views.find((item) => item.type === initialType);
    if (found) api.selectView(found.id);
  }, [initialType, api.hydrated, api.views, api.selectView]);
  useEffect(() => {
    if (view.type !== 'network') graph?.onSelect(null);
    // Clearing the inspector belongs to leaving the graph, not to a new callback.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [view.type]);

  const shown = useMemo(() => termGroups(records, view, search), [records, view, search]);
  const sourceTerms = graph?.fileTerms;
  const sourceRestrictions = graph?.restrictions;
  const classRecords = useMemo(
    () => (sourceTerms && sourceRestrictions ? termRecords({ kind: 'entity', kinds: ['entity'] }, sourceTerms, sourceRestrictions) : []),
    [sourceTerms, sourceRestrictions],
  );
  const drawnClasses = useMemo(() => {
    if (!sourceTerms) return [];
    const kept = new Set(termGroups(classRecords, view, search).flatMap((group) => group.records.map((record) => record.iri)));
    return sourceTerms.filter((term) => term.type !== 'entity' || kept.has(term.id));
  }, [sourceTerms, classRecords, view, search]);
  const drawnRestrictions = useMemo(() => {
    if (!sourceRestrictions) return [];
    const subjects = new Set(drawnClasses.filter((term) => term.type === 'entity').map((term) => term.id));
    return sourceRestrictions.filter((item) => subjects.has(item.subject.id));
  }, [sourceRestrictions, drawnClasses]);
  const networkCount = drawnClasses.filter((term) => term.type === 'entity').length;
  const count = view.type === 'network' ? networkCount : shown.reduce((n, group) => n + group.records.length, 0);
  const visibleGroups = useMemo(() => limitGroups(shown, limit), [shown, limit]);
  const noun = view.type === 'network' ? ['class', 'classes'] : kind === 'restriction' ? ['restriction', 'restrictions'] : ['type', 'types'];

  const viewTypes = network ? NETWORK_VIEW_TYPES : catalog ? CATALOG_VIEW_TYPES : VIEW_TYPES;
  return <div className={view.type === 'network' && !catalog ? 'ontology-page-database is-network' : 'ontology-page-database'}>
    <ViewBar api={api} schema={TERMS_SCHEMA} viewTypes={viewTypes} records={records} search={search}
      onSearchChange={value => { setSearch(value); setLimit(PAGE_SIZE); }}
      count={count} countLabel={n => `${n} ${n === 1 ? noun[0] : noun[1]}`}
      defaultFilterProperty={kind === 'all' ? 'type' : kind === 'restriction' ? 'property' : 'definition'}
      groupedTypes={[]} drawnTypes={network || catalog ? [] : DRAWN_TYPES} annotatedTypes={network ? ['network'] : []} iconOnly singleRow flush
      afterViews={network && <div className="ml-2 flex shrink-0 items-center gap-1" role="group" aria-label="Graph">
        <button type="button" className="ontology-quick-filter" aria-pressed={zones} onClick={() => setZones((on) => !on)}>Zone</button>
        <button type="button" className="ontology-quick-filter" aria-pressed={restrictionsOn} onClick={() => setRestrictionsOn((on) => !on)}>Restrictions</button>
        <button type="button" className="ontology-quick-filter" aria-pressed={objectPropertiesOn} onClick={() => setObjectPropertiesOn((on) => !on)}>Object properties</button>
      </div>} />
    {(network || !catalog) && view.type === 'network' && graph && workspaceId ? api.hydrated && (
      <OntologyFileNetwork
        workspaceId={workspaceId}
        path={graph.path}
        fileTerms={drawnClasses}
        restrictions={drawnRestrictions}
        terms={graph.terms}
        zones={zones}
        showRestrictions={restrictionsOn}
        showObjectProperties={objectPropertiesOn}
        fields={view.visible}
        quickFilters={false}
        selectedNodeId={graph.selectedNodeId}
        onSelect={graph.onSelect}
        onOpenTerm={graph.onOpenTerm}
        onExploreTerm={graph.onExploreTerm}
      />
    ) : view.type === 'network' ? <p className="ontology-dashboard-empty">No classes to draw.</p> : null}
    {view.type !== 'network' && (api.hydrated || !workspaceId ? count === 0
      ? <p className="ontology-dashboard-empty">{records.length ? `No ${noun[0]} matches this view. Change the search or the filters.` : emptyLabel}</p>
      : <>
        {view.type === 'gallery' ? <TermGallery groups={visibleGroups} visible={view.visible} onOpen={onOpen} />
          : isListed(view) ? <DatabaseBody schema={TERMS_SCHEMA} view={view} groups={visibleGroups} facetRecords={records} onViewChange={api.updateActiveView}
            getId={record => record.key} onOpen={onOpen}
            renderCard={(record, visible) => <TermTile record={record} index={0} visible={visible} onOpen={() => onOpen(record)} />}
            renderLeading={record => <OntologyTopicIcon subject={record.term} className="ontology-page-row-icon" />}
            renderValue={(record, key) => <PropertyText record={record} propertyKey={key} />} /> : null}
        {count > limit && <button type="button" className="ontology-dashboard-more" onClick={() => setLimit(limit + PAGE_SIZE)}>
          Show more {noun[1]} ({limit} of {count})</button>}
      </> : null)}
  </div>;
}
