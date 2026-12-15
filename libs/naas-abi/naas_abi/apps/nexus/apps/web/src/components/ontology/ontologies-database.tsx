'use client';

/**
 * The workspace's ontologies as a database (the Datasets pattern, `components/database-view`):
 * Gallery, Table and Board views, a search, filters, a sort, a grouping and the properties
 * shown, saved per workspace. Gallery and Board show the platform's data cards (`DataCard`,
 * as Vectors and Datasets), with each ontology's topic icon; the Board's columns are the modules.
 */
import { useMemo, useState } from 'react';
import { Columns3, LayoutGrid, Table2 } from 'lucide-react';
import { DataCard } from '@/components/data-card';
import { Badge } from '@/components/ui/badge';
import { useDatabaseViews } from '@/components/database-view/use-database-views';
import { ViewBar, type ViewTypeDef } from '@/components/database-view/view-bar';
import { DatabaseBody } from '@/components/database-view/views';
import { ONTOLOGIES_SCHEMA, ONTOLOGY_VIEWS, ontologyGroups, type OntologyKey, type OntologyRecord, type OntologyViewType } from '@/lib/ontology-page';
import { OntologyTopicIcon } from './ontology-topic-icon';
import './ontology-dashboard.css';
import './ontology-page.css';

const VIEW_TYPES: ViewTypeDef<OntologyViewType>[] = [
  { type: 'gallery', label: 'Gallery', icon: LayoutGrid },
  { type: 'table', label: 'Table', icon: Table2 },
  { type: 'board', label: 'Board', icon: Columns3 },
];

/** The properties a card shows as badges; the others are its facts. */
const BADGE_KEYS: OntologyKey[] = ['module', 'source', 'imports'];

function PropertyText({ record, propertyKey }: { record: OntologyRecord; propertyKey: OntologyKey }) {
  const text = ONTOLOGIES_SCHEMA.propertyText(record, propertyKey);
  return <span className={text ? undefined : 'text-muted-foreground'}>{text || '—'}</span>;
}

/** An ontology as the platform's data card: its topic icon and name, its description, the
 *  view's badge properties, then its figures (`countLabel` for the types, which follows the
 *  sidebar's type picker). */
export function OntologyCard({ record, visible, countLabel, onOpen }: {
  record: OntologyRecord;
  visible: OntologyKey[];
  countLabel: (record: OntologyRecord) => string;
  onOpen: () => void;
}) {
  const badges = visible
    .filter((key) => BADGE_KEYS.includes(key))
    .map((key) => {
      const text = ONTOLOGIES_SCHEMA.propertyText(record, key);
      // A module's ontology is the default: only one created in a workspace gets a source badge.
      if (key === 'source' && record.source === 'Module') return null;
      return text ? <Badge key={key} variant={key === 'source' ? 'primary' : 'neutral'} title={ONTOLOGIES_SCHEMA.propertyByKey[key].label}>{text}</Badge> : null;
    })
    .filter(Boolean);
  if (record.failed) badges.push(<Badge key="failed" variant="destructive">Could not load</Badge>);
  const facts = visible
    .filter((key) => !BADGE_KEYS.includes(key) && key !== 'name' && key !== 'description')
    .map((key) => ({
      id: key,
      label: ONTOLOGIES_SCHEMA.propertyByKey[key].label,
      value: key === 'types' ? countLabel(record) : <PropertyText record={record} propertyKey={key} />,
    }));
  return <DataCard
    iconNode={<OntologyTopicIcon subject={record.tile} className="ontology-card-icon" />}
    title={record.name}
    titleHint={`${record.name}\n${record.path.split('/').pop()}`}
    badges={badges.length > 0 ? badges : undefined}
    summary={visible.includes('description') || !record.description ? undefined : record.description}
    facts={facts}
    data-ontology={record.path}
    data-failed={record.failed || undefined}
    aria-label={`Open ${record.name}`}
    role="button"
    tabIndex={0}
    onClick={onOpen}
    onKeyDown={(event) => {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        onOpen();
      }
    }}
  />;
}

export function OntologiesDatabase({ workspaceId, records, total, countLabel, onOpen, emptyHint }: {
  workspaceId: string | null;
  /** The ontologies after the sidebar's filters. */
  records: OntologyRecord[];
  /** Every ontology of the workspace: tells "none yet" from "none match". */
  total: number;
  /** A card's count ("12 types", "3 classes" while a type is picked). */
  countLabel: (record: OntologyRecord) => string;
  onOpen: (record: OntologyRecord) => void;
  /** What to say when the workspace has none. */
  emptyHint?: string;
}) {
  const api = useDatabaseViews(workspaceId, ONTOLOGY_VIEWS);
  const [search, setSearch] = useState('');
  const view = api.activeView;
  const shown = useMemo(() => ontologyGroups(records, view, search), [records, view, search]);
  const count = shown.reduce((n, group) => n + group.records.length, 0);

  return <div className="ontology-page-database">
    <ViewBar api={api} schema={ONTOLOGIES_SCHEMA} viewTypes={VIEW_TYPES} records={records} search={search} onSearchChange={setSearch}
      count={count} countLabel={n => `${n} ${n === 1 ? 'ontology' : 'ontologies'}`}
      defaultFilterProperty="module" groupedTypes={['board']} defaultGroupBy="module" iconOnly singleRow flush />
    {api.hydrated || !workspaceId ? count === 0
      ? <p className="ontology-dashboard-empty">{total ? 'No ontology matches this view. Change the search, the filters or the sidebar.' : emptyHint || 'No ontology is available in this workspace.'}</p>
      : <DatabaseBody schema={ONTOLOGIES_SCHEMA} view={view} groups={shown} facetRecords={records} onViewChange={api.updateActiveView}
        getId={record => record.path} onOpen={onOpen} fitColumns
        renderCard={(record, visible) => <OntologyCard record={record} visible={visible} countLabel={countLabel} onOpen={() => onOpen(record)} />}
        renderLeading={record => <OntologyTopicIcon subject={record.tile} className="ontology-page-row-icon" />}
        renderValue={(record, key) => <PropertyText record={record} propertyKey={key} />} />
      : null}
  </div>;
}
