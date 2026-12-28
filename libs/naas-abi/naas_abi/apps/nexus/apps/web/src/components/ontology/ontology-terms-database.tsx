'use client';

/**
 * One ontology's terms as a database: the type picked in the sidebar ("All types") decides
 * the rows and the columns; each type keeps its own views (sort, filters, properties), saved
 * per workspace. The Gallery keeps the type tiles. Opening a term shows its dictionary entry.
 */
import { useEffect, useMemo, useRef, useState, type CSSProperties } from 'react';
import { ArrowUpRight, LayoutGrid, List, Share2, Table2 } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { useText } from '@/i18n/message';
import type { DatabaseSchema, RecordGroup, ViewConfig } from '@/components/database-view/model';
import { useDatabaseViews } from '@/components/database-view/use-database-views';
import { ViewBar, type ViewTypeDef } from '@/components/database-view/view-bar';
import { DatabaseBody } from '@/components/database-view/views';
import { DASHBOARD_KINDS, type DashboardRestriction } from '@/lib/ontology-dashboard';
import type { DictionaryTerm } from '@/lib/ontology-dictionary-tree';
import { useTermsSchema, limitGroups, termCatalogViewsFor, termGroups, termNetworkViewsFor, termRecords, termViewsFor, type TermKey, type TermRecord, type TermViewType, type TermsKind } from '@/lib/ontology-page';
import { OntologyFileNetwork } from './ontology-file-network';
import { OntologyTopicIcon } from './ontology-topic-icon';
import './ontology-dashboard.css';
import './ontology-page.css';

const PAGE_SIZE = 48;
const VIEW_ICONS = { gallery: LayoutGrid, table: Table2, list: List, network: Share2 } as const;
const ALL_TYPES = ['gallery', 'table', 'list', 'network'] as const;
const CATALOG_TYPES = ['gallery', 'table'] as const;
const NETWORK_TYPES = ['network'] as const;
const DRAWN_TYPES: TermViewType[] = ['network'];

function isListed(view: ViewConfig<TermKey, TermViewType>): view is ViewConfig<TermKey, 'table' | 'list'> {
  return view.type === 'table' || view.type === 'list';
}
const tint = (color: string) => ({ '--tile-color': color } as CSSProperties);
const family = (type: TermRecord['type']) => DASHBOARD_KINDS.find(item => item.type === type) || DASHBOARD_KINDS[0];

type TermsSchema = DatabaseSchema<TermRecord, TermKey>;

function PropertyText({ schema, record, propertyKey }: { schema: TermsSchema; record: TermRecord; propertyKey: TermKey }) {
  const text = schema.propertyText(record, propertyKey);
  return <span className={text ? undefined : 'text-muted-foreground'}>{text || '—'}</span>;
}

/** Today's type tile (a restriction reads subject → property constraint target). */
function TermTile({ schema, record, index, visible, onOpen }: { schema: TermsSchema; record: TermRecord; index: number; visible: TermKey[]; onOpen: () => void }) {
  const t = useTranslations('ontology.ontologyTermsDatabase');
  const text = useText();
  const kind = family(record.type);
  const restriction = record.type === 'restriction';
  const label = restriction ? `${record.name} → ${record.property} ${record.constraint} ${record.target}` : record.name;
  return <button type="button" className={`ontology-dashboard-tile${restriction ? ' ontology-dashboard-restriction' : ''}`} style={tint(kind.color)}
    data-term={record.key} title={`${label}\n${record.definition || record.iri}`} onClick={onOpen}>
    <span className="ontology-dashboard-tile-index">{String(index + 1).padStart(2, '0')}<span>{kind.symbol}</span></span>
    <OntologyTopicIcon subject={record.term} className="ontology-dashboard-tile-icon" />
    <strong>{label}</strong>
    {visible.map(key => {
      const value = schema.propertyText(record, key);
      return value ? <span key={key} className="ontology-page-tile-fact" title={t('factTitle', { label: schema.propertyByKey[key].label, value })}>{value}</span> : null;
    })}
    <span className="ontology-dashboard-tile-meta">{text(kind.label)}<ArrowUpRight size={12} /></span>
  </button>;
}

function TermGallery({ schema, groups, visible, onOpen }: { schema: TermsSchema; groups: RecordGroup<TermRecord>[]; visible: TermKey[]; onOpen: (record: TermRecord) => void }) {
  const t = useTranslations('ontology.ontologyTermsDatabase');
  let index = 0;
  return <>{groups.map(group => {
    const grid = <div className="ontology-dashboard-grid" aria-label={group.key === '__all__' ? t('terms') : group.label}>
      {group.records.map(record => <TermTile key={record.key} schema={schema} record={record} index={index++} visible={visible} onOpen={() => onOpen(record)} />)}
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
  const t = useTranslations('ontology.ontologyTermsDatabase');
  const tc = useTranslations('common');
  const allViewTypes = useMemo(() => new Map(ALL_TYPES.map((type): [TermViewType, ViewTypeDef<TermViewType>] => [type, { type, label: t(`views.${type}`), icon: VIEW_ICONS[type] }])), [t]);
  const text = useText();
  const schema = useTermsSchema();
  const viewOptions = useMemo(() => (network ? termNetworkViewsFor(kind, text) : catalog ? termCatalogViewsFor(kind, text) : termViewsFor(kind, text)), [network, catalog, kind, text]);
  const api = useDatabaseViews(workspaceId, viewOptions);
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

  const shown = useMemo(() => termGroups(records, view, search, schema), [records, view, search, schema]);
  const sourceTerms = graph?.fileTerms;
  const sourceRestrictions = graph?.restrictions;
  const classRecords = useMemo(
    () => (sourceTerms && sourceRestrictions ? termRecords({ kind: 'entity', kinds: ['entity'] }, sourceTerms, sourceRestrictions) : []),
    [sourceTerms, sourceRestrictions],
  );
  const drawnClasses = useMemo(() => {
    if (!sourceTerms) return [];
    const kept = new Set(termGroups(classRecords, view, search, schema).flatMap((group) => group.records.map((record) => record.iri)));
    return sourceTerms.filter((term) => term.type !== 'entity' || kept.has(term.id));
  }, [sourceTerms, classRecords, view, search, schema]);
  const drawnRestrictions = useMemo(() => {
    if (!sourceRestrictions) return [];
    const subjects = new Set(drawnClasses.filter((term) => term.type === 'entity').map((term) => term.id));
    return sourceRestrictions.filter((item) => subjects.has(item.subject.id));
  }, [sourceRestrictions, drawnClasses]);
  const networkCount = drawnClasses.filter((term) => term.type === 'entity').length;
  const count = view.type === 'network' ? networkCount : shown.reduce((n, group) => n + group.records.length, 0);
  const visibleGroups = useMemo(() => limitGroups(shown, limit), [shown, limit]);
  const noun = view.type === 'network' ? 'class' : kind === 'restriction' ? 'restriction' : 'type';

  const viewTypes = (network ? NETWORK_TYPES : catalog ? CATALOG_TYPES : ALL_TYPES).map((type) => allViewTypes.get(type)!);
  return <div className={view.type === 'network' && !catalog ? 'ontology-page-database is-network' : 'ontology-page-database'}>
    <ViewBar api={api} schema={schema} viewTypes={viewTypes} records={records} search={search}
      onSearchChange={value => { setSearch(value); setLimit(PAGE_SIZE); }}
      count={count} countLabel={n => t('count', { noun, count: n })}
      defaultFilterProperty={kind === 'all' ? 'type' : kind === 'restriction' ? 'property' : 'definition'}
      groupedTypes={[]} drawnTypes={network || catalog ? [] : DRAWN_TYPES} annotatedTypes={network ? ['network'] : []} iconOnly singleRow flush
      afterViews={network && <div className="ms-2 flex shrink-0 items-center gap-1" role="group" aria-label={tc('graph')}>
        <button type="button" className="ontology-quick-filter" aria-pressed={zones} onClick={() => setZones((on) => !on)}>{tc('zone')}</button>
        <button type="button" className="ontology-quick-filter" aria-pressed={restrictionsOn} onClick={() => setRestrictionsOn((on) => !on)}>{tc('restrictions')}</button>
        <button type="button" className="ontology-quick-filter" aria-pressed={objectPropertiesOn} onClick={() => setObjectPropertiesOn((on) => !on)}>{t('objectProperties')}</button>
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
    ) : view.type === 'network' ? <p className="ontology-dashboard-empty">{t('noClassesToDraw')}</p> : null}
    {view.type !== 'network' && (api.hydrated || !workspaceId ? count === 0
      ? <p className="ontology-dashboard-empty">{records.length ? t('noMatch', { noun }) : emptyLabel}</p>
      : <>
        {view.type === 'gallery' ? <TermGallery schema={schema} groups={visibleGroups} visible={view.visible} onOpen={onOpen} />
          : isListed(view) ? <DatabaseBody schema={schema} view={view} groups={visibleGroups} facetRecords={records} onViewChange={api.updateActiveView}
            getId={record => record.key} onOpen={onOpen}
            renderCard={(record, visible) => <TermTile schema={schema} record={record} index={0} visible={visible} onOpen={() => onOpen(record)} />}
            renderLeading={record => <OntologyTopicIcon subject={record.term} className="ontology-page-row-icon" />}
            renderValue={(record, key) => <PropertyText schema={schema} record={record} propertyKey={key} />} /> : null}
        {count > limit && <button type="button" className="ontology-dashboard-more" onClick={() => setLimit(limit + PAGE_SIZE)}>
          {t('showMore', { noun, shown: limit, total: count })}</button>}
      </> : null)}
  </div>;
}
