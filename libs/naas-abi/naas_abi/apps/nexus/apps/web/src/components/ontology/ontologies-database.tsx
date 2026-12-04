'use client';

/**
 * The workspace's ontologies as a database (the Datasets pattern, `components/database-view`):
 * Gallery, Table and List views, a search, filters, a sort, a grouping and the properties
 * shown, saved per workspace. The Gallery keeps the ontology tiles, grouped by module.
 */
import { useMemo, useState, type CSSProperties } from 'react';
import { ArrowUpRight, LayoutGrid, List, Table2 } from 'lucide-react';
import type { RecordGroup } from '@/components/database-view/model';
import { useDatabaseViews } from '@/components/database-view/use-database-views';
import { ViewBar, type ViewTypeDef } from '@/components/database-view/view-bar';
import { DatabaseBody } from '@/components/database-view/views';
import { DASHBOARD_KINDS, isPseudoKind } from '@/lib/ontology-dashboard';
import { ONTOLOGIES_SCHEMA, ONTOLOGY_VIEWS, ontologyGroups, type OntologyKey, type OntologyRecord, type OntologyViewType } from '@/lib/ontology-page';
import { OntologyTopicIcon } from './ontology-topic-icon';
import './ontology-dashboard.css';
import './ontology-page.css';

const VIEW_TYPES: ViewTypeDef<OntologyViewType>[] = [
  { type: 'gallery', label: 'Gallery', icon: LayoutGrid },
  { type: 'table', label: 'Table', icon: Table2 },
  { type: 'list', label: 'List', icon: List },
];
const tint = (color: string) => ({ '--tile-color': color } as CSSProperties);

function PropertyText({ record, propertyKey }: { record: OntologyRecord; propertyKey: OntologyKey }) {
  const text = ONTOLOGIES_SCHEMA.propertyText(record, propertyKey);
  return <span className={text ? undefined : 'text-muted-foreground'}>{text || '—'}</span>;
}

/** Today's ontology tile: its index, icon, name and count; the view's other properties under the name. */
function OntologyTile({ record, visible, countLabel, onOpen }: {
  record: OntologyRecord; visible: OntologyKey[]; countLabel: (record: OntologyRecord) => string; onOpen: () => void;
}) {
  const { tile } = record;
  const dominant = DASHBOARD_KINDS.filter(item => !isPseudoKind(item.type))
    .sort((a, b) => tile.terms.filter(term => term.type === b.type).length - tile.terms.filter(term => term.type === a.type).length)[0];
  const facts = visible.filter(key => key !== 'types');
  return <button type="button" className="ontology-dashboard-tile" style={tint(dominant.color)} data-failed={tile.failed || undefined}
    data-ontology={record.path} title={`${tile.name}\n${tile.path.split('/').pop()}`} onClick={onOpen}>
    <span className="ontology-dashboard-tile-index">{String(tile.index).padStart(2, '0')}<ArrowUpRight size={12} /></span>
    <OntologyTopicIcon subject={tile} className="ontology-dashboard-tile-icon" />
    <strong>{tile.name}</strong>
    {facts.map(key => {
      const text = ONTOLOGIES_SCHEMA.propertyText(record, key);
      return text ? <span key={key} className="ontology-page-tile-fact" title={`${ONTOLOGIES_SCHEMA.propertyByKey[key].label}: ${text}`}>{text}</span> : null;
    })}
    <span className="ontology-dashboard-tile-meta">{tile.failed ? 'Could not load' : visible.includes('types') ? countLabel(record) : ''}</span>
  </button>;
}

function OntologyGallery({ groups, visible, countLabel, onOpen }: {
  groups: RecordGroup<OntologyRecord>[]; visible: OntologyKey[]; countLabel: (record: OntologyRecord) => string; onOpen: (record: OntologyRecord) => void;
}) {
  return <>{groups.map(group => {
    const grid = <div className="ontology-dashboard-grid">
      {group.records.map(record => <OntologyTile key={record.path} record={record} visible={visible} countLabel={countLabel} onOpen={() => onOpen(record)} />)}
    </div>;
    return group.key === '__all__' ? <div key={group.key} className="ontology-dashboard-group">{grid}</div>
      : <section className="ontology-dashboard-group" key={group.key} aria-label={group.label}><h3>{group.label}<span>{group.records.length}</span></h3>{grid}</section>;
  })}</>;
}

export function OntologiesDatabase({ workspaceId, records, total, countLabel, onOpen }: {
  workspaceId: string | null;
  /** The ontologies after the sidebar's filters. */
  records: OntologyRecord[];
  /** Every ontology of the workspace: tells "none yet" from "none match". */
  total: number;
  /** A tile's count ("12 types", "3 classes" while a type is picked). */
  countLabel: (record: OntologyRecord) => string;
  onOpen: (record: OntologyRecord) => void;
}) {
  const api = useDatabaseViews(workspaceId, ONTOLOGY_VIEWS);
  const [search, setSearch] = useState('');
  const view = api.activeView;
  const shown = useMemo(() => ontologyGroups(records, view, search), [records, view, search]);
  const count = shown.reduce((n, group) => n + group.records.length, 0);

  return <div className="ontology-page-database">
    <ViewBar api={api} schema={ONTOLOGIES_SCHEMA} viewTypes={VIEW_TYPES} records={records} search={search} onSearchChange={setSearch}
      count={count} countLabel={n => `${n} ${n === 1 ? 'ontology' : 'ontologies'}`}
      defaultFilterProperty="module" groupedTypes={[]} defaultGroupBy="module" iconOnly singleRow flush />
    {api.hydrated || !workspaceId ? count === 0
      ? <p className="ontology-dashboard-empty">{total ? 'No ontology matches this view. Change the search, the filters or the sidebar.' : 'No ontology files are available in this workspace.'}</p>
      : view.type === 'gallery' ? <OntologyGallery groups={shown} visible={view.visible} countLabel={countLabel} onOpen={onOpen} />
      : <DatabaseBody schema={ONTOLOGIES_SCHEMA} view={view} groups={shown} facetRecords={records} onViewChange={api.updateActiveView}
        getId={record => record.path} onOpen={onOpen}
        renderCard={(record, visible) => <OntologyTile record={record} visible={visible} countLabel={countLabel} onOpen={() => onOpen(record)} />}
        renderLeading={record => <OntologyTopicIcon subject={record.tile} className="ontology-page-row-icon" />}
        renderValue={(record, key) => <PropertyText record={record} propertyKey={key} />} />
      : null}
  </div>;
}
