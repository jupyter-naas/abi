'use client';

/**
 * The workspace's ontologies as a database (the Datasets pattern, `components/database-view`):
 * Gallery and Table views, a search, filters, a sort and the properties shown, saved per
 * workspace. The Gallery shows the platform's data cards (`DataCard`, as Vectors and
 * Datasets), with each ontology's topic icon. BFO and CCO, when present, sit beside the views.
 */
import { useEffect, useMemo, useRef, useState } from 'react';
import { LayoutGrid, Table2, X } from 'lucide-react';
import { DataCard } from '@/components/data-card';
import { Badge } from '@/components/ui/badge';
import { useDatabaseViews } from '@/components/database-view/use-database-views';
import { ViewBar, type ViewTypeDef } from '@/components/database-view/view-bar';
import { DatabaseBody } from '@/components/database-view/views';
import { ONTOLOGIES_SCHEMA, ONTOLOGY_VIEWS, appliedFilterLabel, appliedOntologyFilters, ontologyGroups, presentQuickModules, toggleQuickModule, type OntologyKey, type OntologyRecord, type OntologyViewType } from '@/lib/ontology-page';
import type { Filter } from '@/components/database-view/model';
import { OntologyTopicIcon } from './ontology-topic-icon';
import './ontology-dashboard.css';
import './ontology-page.css';

const VIEW_TYPES: ViewTypeDef<OntologyViewType>[] = [
  { type: 'gallery', label: 'Gallery', icon: LayoutGrid },
  { type: 'table', label: 'Table', icon: Table2 },
];

/** The figures a card shows under its description: classes, and properties of every kind in one total.
 *  Types, individuals and coverage stay on the table. */
const CARD_FIGURES = ['classes', 'properties'] as const;

/** The description, held to three lines, with the rest behind "See more". */
function CardDescription({ text }: { text: string }) {
  const ref = useRef<HTMLParagraphElement>(null);
  const [open, setOpen] = useState(false);
  const [overflows, setOverflows] = useState(false);
  useEffect(() => {
    const node = ref.current;
    if (!node || open) return;
    setOverflows(node.scrollHeight > node.clientHeight + 1);
  }, [text, open]);
  return <div className="ontology-card-description">
    <p ref={ref} className={open ? 'is-open' : undefined}>{text}</p>
    {(overflows || open) && <button type="button" className="ontology-card-more" onClick={(event) => { event.stopPropagation(); setOpen((value) => !value); }}
      onKeyDown={(event) => event.stopPropagation()}>{open ? 'See less' : 'See more'}</button>}
  </div>;
}

function PropertyText({ record, propertyKey }: { record: OntologyRecord; propertyKey: OntologyKey }) {
  const text = ONTOLOGIES_SCHEMA.propertyText(record, propertyKey);
  return <span className={text ? undefined : 'text-muted-foreground'}>{text || '—'}</span>;
}

/** An ontology as the platform's data card: its topic icon and name, its description on three
 *  lines, then its classes and properties. */
export function OntologyCard({ record, visible, onOpen }: {
  record: OntologyRecord;
  visible: OntologyKey[];
  onOpen: () => void;
}) {
  const badges = record.failed ? [<Badge key="failed" variant="destructive">Could not load</Badge>] : [];
  const facts = CARD_FIGURES.filter((key) => visible.includes(key)).map((key) => ({
    id: key,
    label: ONTOLOGIES_SCHEMA.propertyByKey[key].label,
    value: record[key].toLocaleString(),
  }));
  return <DataCard
    iconNode={<OntologyTopicIcon subject={record.tile} className="ontology-card-icon" />}
    title={record.name}
    titleHint={`${record.name}\n${record.path.split('/').pop()}`}
    badges={badges.length > 0 ? badges : undefined}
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
  >{record.description ? <CardDescription text={record.description} /> : <div className="ontology-card-description" />}</DataCard>;
}

/** The filters in effect, under the bar: each one leaves on its own, Clear drops them all. */
export function OntologyFilterStrip({ filters, onRemove, onClear }: {
  filters: Filter<OntologyKey>[];
  onRemove: (id: string) => void;
  onClear: () => void;
}) {
  const applied = appliedOntologyFilters(filters);
  if (!applied.length) return null;
  return <div className="ontology-filter-strip" role="status" aria-label="Applied filters">
    {applied.map((filter) => {
      const label = appliedFilterLabel(filter);
      return <span key={filter.id} className="ontology-filter-chip">
        {label}
        <button type="button" aria-label={`Clear ${label}`} onClick={() => onRemove(filter.id)}><X size={12} /></button>
      </span>;
    })}
    <button type="button" className="ontology-filter-clear" onClick={onClear}>Clear</button>
  </div>;
}

export function OntologiesDatabase({ workspaceId, records, total, onOpen, emptyHint }: {
  workspaceId: string | null;
  /** The ontologies after the sidebar's filters. */
  records: OntologyRecord[];
  /** Every ontology of the workspace: tells "none yet" from "none match". */
  total: number;
  onOpen: (record: OntologyRecord) => void;
  /** What to say when the workspace has none. */
  emptyHint?: string;
}) {
  const api = useDatabaseViews(workspaceId, ONTOLOGY_VIEWS);
  const [search, setSearch] = useState('');
  const view = api.activeView;
  const shown = useMemo(() => ontologyGroups(records, view, search), [records, view, search]);
  const count = shown.reduce((n, group) => n + group.records.length, 0);
  const quick = presentQuickModules(records.map((record) => record.module));

  return <div className="ontology-page-database">
    <ViewBar api={api} schema={ONTOLOGIES_SCHEMA} viewTypes={VIEW_TYPES} records={records} search={search} onSearchChange={setSearch}
      count={count} countLabel={n => `${n} ${n === 1 ? 'ontology' : 'ontologies'}`}
      defaultFilterProperty="module" iconOnly singleRow flush
      afterViews={quick.length > 0 && <div className="ml-2 flex shrink-0 items-center gap-1" role="group" aria-label="Filter by module">
        {quick.map((module) => {
          const on = view.filters.some((filter) => filter.property === 'module' && filter.operator === 'is' && filter.value.trim().toLowerCase() === module.value.trim().toLowerCase());
          return <button type="button" key={module.key} className="ontology-quick-filter" aria-pressed={on}
            onClick={() => api.updateActiveView({ filters: toggleQuickModule(view.filters, module.value) })}>
            {module.key.toUpperCase()}
          </button>;
        })}
      </div>} />
    <OntologyFilterStrip filters={view.filters} onClear={() => api.updateActiveView({ filters: [] })}
      onRemove={(id) => api.updateActiveView({ filters: view.filters.filter((filter) => filter.id !== id) })} />
    {api.hydrated || !workspaceId ? count === 0
      ? <p className="ontology-dashboard-empty">{total ? 'No ontology matches this view. Change the search, the filters or the sidebar.' : emptyHint || 'No ontology is available in this workspace.'}</p>
      : <DatabaseBody schema={ONTOLOGIES_SCHEMA} view={view} groups={shown} facetRecords={records} onViewChange={api.updateActiveView}
        getId={record => record.path} onOpen={onOpen} fitColumns
        renderCard={(record, visible) => <OntologyCard record={record} visible={visible} onOpen={() => onOpen(record)} />}
        renderLeading={record => <OntologyTopicIcon subject={record.tile} className="ontology-page-row-icon" />}
        renderValue={(record, key) => <PropertyText record={record} propertyKey={key} />} />
      : null}
  </div>;
}
