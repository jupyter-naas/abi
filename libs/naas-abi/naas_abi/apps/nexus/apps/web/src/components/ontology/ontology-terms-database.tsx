'use client';

/**
 * One ontology's terms as a database: the type picked in the sidebar ("All types") decides
 * the rows and the columns; each type keeps its own views (sort, filters, properties), saved
 * per workspace. The Gallery keeps the type tiles. Opening a term shows its dictionary entry.
 */
import { useMemo, useState, type CSSProperties } from 'react';
import { ArrowUpRight, LayoutGrid, List, Table2 } from 'lucide-react';
import type { RecordGroup } from '@/components/database-view/model';
import { useDatabaseViews } from '@/components/database-view/use-database-views';
import { ViewBar, type ViewTypeDef } from '@/components/database-view/view-bar';
import { DatabaseBody } from '@/components/database-view/views';
import { DASHBOARD_KINDS } from '@/lib/ontology-dashboard';
import { TERMS_SCHEMA, limitGroups, termGroups, termViewsFor, type TermKey, type TermRecord, type TermViewType, type TermsKind } from '@/lib/ontology-page';
import { OntologyTopicIcon } from './ontology-topic-icon';
import './ontology-dashboard.css';
import './ontology-page.css';

const PAGE_SIZE = 48;
const VIEW_TYPES: ViewTypeDef<TermViewType>[] = [
  { type: 'gallery', label: 'Gallery', icon: LayoutGrid },
  { type: 'table', label: 'Table', icon: Table2 },
  { type: 'list', label: 'List', icon: List },
];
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
    const grid = <div className="ontology-dashboard-grid" aria-label={group.key === '__all__' ? 'Types' : group.label}>
      {group.records.map(record => <TermTile key={record.key} record={record} index={index++} visible={visible} onOpen={() => onOpen(record)} />)}
    </div>;
    return group.key === '__all__' ? <div key={group.key}>{grid}</div>
      : <section className="ontology-dashboard-group" key={group.key} aria-label={group.label}><h3>{group.label}<span>{group.records.length}</span></h3>{grid}</section>;
  })}</>;
}

export function OntologyTermsDatabase({ workspaceId, kind, records, emptyLabel, onOpen }: {
  workspaceId: string | null;
  /** The type the sidebar picked: its views and columns. */
  kind: TermsKind;
  records: TermRecord[];
  emptyLabel: string;
  onOpen: (record: TermRecord) => void;
}) {
  const api = useDatabaseViews(workspaceId, termViewsFor(kind));
  const [search, setSearch] = useState('');
  const [limit, setLimit] = useState(PAGE_SIZE);
  const view = api.activeView;
  const shown = useMemo(() => termGroups(records, view, search), [records, view, search]);
  const count = shown.reduce((n, group) => n + group.records.length, 0);
  const visibleGroups = useMemo(() => limitGroups(shown, limit), [shown, limit]);
  const noun = kind === 'restriction' ? ['restriction', 'restrictions'] : ['type', 'types'];

  return <div className="ontology-page-database">
    <ViewBar api={api} schema={TERMS_SCHEMA} viewTypes={VIEW_TYPES} records={records} search={search}
      onSearchChange={value => { setSearch(value); setLimit(PAGE_SIZE); }}
      count={count} countLabel={n => `${n} ${n === 1 ? noun[0] : noun[1]}`}
      defaultFilterProperty={kind === 'all' ? 'type' : kind === 'restriction' ? 'property' : 'definition'} groupedTypes={[]} iconOnly singleRow flush />
    {api.hydrated || !workspaceId ? count === 0
      ? <p className="ontology-dashboard-empty">{records.length ? `No ${noun[0]} matches this view. Change the search or the filters.` : emptyLabel}</p>
      : <>
        {view.type === 'gallery' ? <TermGallery groups={visibleGroups} visible={view.visible} onOpen={onOpen} />
          : <DatabaseBody schema={TERMS_SCHEMA} view={view} groups={visibleGroups} facetRecords={records} onViewChange={api.updateActiveView}
            getId={record => record.key} onOpen={onOpen}
            renderCard={(record, visible) => <TermTile record={record} index={0} visible={visible} onOpen={() => onOpen(record)} />}
            renderLeading={record => <OntologyTopicIcon subject={record.term} className="ontology-page-row-icon" />}
            renderValue={(record, key) => <PropertyText record={record} propertyKey={key} />} />}
        {count > limit && <button type="button" className="ontology-dashboard-more" onClick={() => setLimit(limit + PAGE_SIZE)}>
          Show more {noun[1]} ({limit} of {count})</button>}
      </> : null}
  </div>;
}
