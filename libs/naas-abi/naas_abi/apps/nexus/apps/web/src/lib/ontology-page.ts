/**
 * The Ontology page, Datasets-style (#1719): the workspace's ontologies as a database
 * (Gallery grouped by module, Table, List), and one ontology's detail page with its KPIs
 * and the tabs Types · Network · Details. The Types tab lists the ontology's terms as a
 * database too; the sidebar's type picker decides which type, and the type decides the
 * columns. Pure helpers: the components read and route through them.
 */
import { createSchema, type PropertyDef, type ViewConfig } from '@/components/database-view/model';
import type { DatabaseViewsOptions } from '@/components/database-view/use-database-views';
import { BFO_BUCKET_BY_URI } from './bfo-buckets';
import {
  DASHBOARD_KINDS,
  dashboardCoverage,
  dashboardOntologies,
  dashboardRestrictions,
  dashboardRoute,
  type DashboardRestriction,
  type DashboardTile,
  type OntologyDeclaration,
} from './ontology-dashboard';
import type { DictionaryTerm } from './ontology-dictionary-tree';
import { termKey } from './ontology-context';
import { dictionaryFilters, kindForView, viewRoute } from './ontology-navigation';

const one = (value: string | null | undefined): string[] => (value ? [value] : []);
/** Numbers sort as numbers: zero-padded, unknown first. */
const numberKey = (value: number | null): string => (value === null ? '' : String(Math.round(value * 1000)).padStart(16, '0'));
const percent = (ratio: number | null) =>
  ratio === null ? '' : ratio.toLocaleString(undefined, { style: 'percent', maximumFractionDigits: 0 });

export const ontologiesBadge = (count: number) => `${count.toLocaleString()} ${count === 1 ? 'ontology' : 'ontologies'}`;

/** An `owl:imports` IRI by its last part: `…/PlacesOntology.ttl` → PlacesOntology. */
export function importName(iri: string): string {
  const trimmed = iri.replace(/[#/]+$/, '');
  const last = trimmed.split(/[#/]/).pop() || trimmed;
  return last.replace(/\.(ttl|owl|rdf|nt|jsonld)$/i, '');
}

// ---------------------------------------------------------------------------
// Ontologies
// ---------------------------------------------------------------------------

/** What the ontology list API adds to a file: its imports and its source (`module`, or
 *  `workspace` for one created in a workspace: its IRI, the workspace that made it, and
 *  whether the caller may add classes and properties to it from this workspace). */
/** One file's counts as the server's read model computed them (#1737), with when. */
export type OntologyFileStats = { types: number; coverage: number | null; computedAt: string };

export type OntologyFileMeta = {
  imports?: string[] | null; source?: string | null;
  license?: string | null; contributors?: string[] | null; date?: string | null;
  iri?: string | null; workspaceId?: string | null; editable?: boolean;
  stats?: OntologyFileStats | null;
};

export interface OntologyRecord {
  path: string;
  name: string;
  module: string;
  /** "Module" (a module's file) or "Workspace" (created in a workspace, S4). */
  source: 'Module' | 'Workspace';
  description: string;
  /** Unique types it declares, its owl:Ontology included (the detail's "Unique types"). */
  types: number;
  /** The mean of its label, definition and example coverage; null without types. */
  coverage: number | null;
  imports: string[];
  failed: boolean;
  tile: DashboardTile;
  /** When the server computed `types` and `coverage`; null when counted here. */
  computedAt: string | null;
}

export function ontologyRecords(
  tiles: DashboardTile[],
  terms: DictionaryTerm[],
  ontologies: OntologyDeclaration[],
  meta: Map<string, OntologyFileMeta> = new Map(),
): OntologyRecord[] {
  return tiles.map((tile) => {
    const info = meta.get(tile.path);
    const counted = info?.stats ?? null;
    const local = counted ? null : localCounts(tile, ontologies);
    return {
      path: tile.path,
      name: tile.name,
      module: tile.moduleName,
      source: info?.source === 'workspace' ? 'Workspace' : 'Module',
      description: tile.description || '',
      types: counted ? counted.types : local!.types,
      coverage: counted ? counted.coverage : local!.coverage,
      imports: (info?.imports || []).map(importName),
      failed: tile.failed,
      tile,
      computedAt: counted?.computedAt ?? null,
    };
  });
}

/** Types and coverage of one file from the dictionary, when the server has not counted it. */
function localCounts(tile: DashboardTile, ontologies: OntologyDeclaration[]) {
  const declarations = dashboardOntologies(ontologies, [tile.path]);
  const coverage = dashboardCoverage([...tile.terms, ...declarations], [tile.path]);
  const ratios = coverage.metrics.map((metric) => metric.ratio).filter((ratio): ratio is number => ratio !== null);
  return {
    types: coverage.total,
    coverage: ratios.length ? ratios.reduce((sum, ratio) => sum + ratio, 0) / ratios.length : null,
  };
}

/** The oldest server count among `records`: what "computed N min ago" says; null when any
 *  is counted here (no read model yet) or there are none. */
export function oldestComputedAt(records: Array<{ computedAt: string | null }>): string | null {
  if (!records.length || records.some((record) => !record.computedAt)) return null;
  return records.map((record) => record.computedAt!).sort()[0];
}

export type OntologyKey = 'name' | 'module' | 'source' | 'description' | 'types' | 'coverage' | 'imports';
export type OntologyViewType = 'gallery' | 'table' | 'board';

const ONTOLOGY_PROPERTIES: PropertyDef<OntologyRecord, OntologyKey>[] = [
  { key: 'name', label: 'Ontology', type: 'title', values: (r) => [r.name] },
  { key: 'module', label: 'Module', type: 'select', values: (r) => [r.module] },
  { key: 'source', label: 'Source', type: 'select', values: (r) => [r.source], options: ['Module', 'Workspace'] },
  { key: 'description', label: 'Description', type: 'text', values: (r) => one(r.description) },
  { key: 'types', label: 'Types', type: 'text', values: (r) => [r.types.toLocaleString()], sortValue: (r) => numberKey(r.types) },
  {
    key: 'coverage', label: 'Coverage', type: 'text',
    values: (r) => one(percent(r.coverage)), sortValue: (r) => numberKey(r.coverage),
  },
  { key: 'imports', label: 'Imports', type: 'multi', values: (r) => r.imports },
];

export const ONTOLOGIES_SCHEMA = createSchema<OntologyRecord, OntologyKey>(ONTOLOGY_PROPERTIES);

const VIEW_TYPE_LABELS: Record<OntologyViewType, string> = { gallery: 'Gallery', table: 'Table', board: 'Board' };

const ONTOLOGY_VISIBLE: Record<OntologyViewType, OntologyKey[]> = {
  // A card: the module and source as badges, then the figures.
  gallery: ['module', 'source', 'types', 'coverage'],
  table: ['module', 'source', 'types', 'coverage', 'imports'],
  // The module is the column.
  board: ['source', 'types', 'coverage'],
};

export const ONTOLOGY_VIEWS: DatabaseViewsOptions<OntologyKey, OntologyViewType> = {
  // v2: Board replaced List (#1714): views saved before are not read back.
  storagePrefix: 'nexus.ontology.ontologies.views.v2',
  viewTypeLabels: VIEW_TYPE_LABELS,
  propertyKeys: ONTOLOGY_PROPERTIES.map((p) => p.key),
  titleKey: 'name',
  // The Board's columns are the modules.
  createView: (type, name) => ({
    name, type, visible: [...ONTOLOGY_VISIBLE[type]], filters: [], sort: null, groupBy: type === 'board' ? 'module' : null,
  }),
  defaultViews: () => (['gallery', 'table', 'board'] as const).map((type) => ONTOLOGY_VIEWS.createView(type, VIEW_TYPE_LABELS[type])),
};

/** The figures over the ontologies the page lists (after the sidebar's filters): how many and
 *  in how many modules, then their classes, properties (object, data, annotation) and
 *  individuals, each counted once however many of the listed files declare it. */
export function ontologiesKpis(records: OntologyRecord[]) {
  const seen = { entity: new Set<string>(), property: new Set<string>(), individual: new Set<string>() };
  for (const record of records) {
    for (const term of record.tile.terms) {
      if (term.type === 'entity') seen.entity.add(term.id);
      else if (term.type === 'relationship' || term.type === 'attribute' || term.type === 'annotation') seen.property.add(`${term.type}:${term.id}`);
      else if (term.type === 'individual') seen.individual.add(term.id);
    }
  }
  return {
    ontologies: records.length,
    modules: new Set(records.map((record) => record.module)).size,
    classes: seen.entity.size,
    properties: seen.property.size,
    individuals: seen.individual.size,
  };
}

/** The rows a view shows: its filters, the search, its sort, then its grouping. */
export function ontologyGroups(records: OntologyRecord[], view: ViewConfig<OntologyKey, OntologyViewType>, search: string) {
  const { applyFilters, applySearch, applySort, groupRecords } = ONTOLOGIES_SCHEMA;
  return groupRecords(applySort(applySearch(applyFilters(records, view.filters, view.columnFilters), search), view.sort), view.groupBy);
}

// ---------------------------------------------------------------------------
// One ontology: KPIs, tabs and routes
// ---------------------------------------------------------------------------

export type OntologyBreakdown = { type: (typeof DASHBOARD_KINDS)[number]['type']; label: string; symbol: string; color: string; count: number };

/** One ontology's KPIs: unique types, label/definition/example coverage, and its types by kind. */
export function ontologyKpis(tile: DashboardTile, terms: DictionaryTerm[], ontologies: OntologyDeclaration[]) {
  const paths = [tile.path];
  const declarations = dashboardOntologies(ontologies, paths);
  const coverage = dashboardCoverage([...tile.terms, ...declarations], paths);
  const restrictions = dashboardRestrictions(terms, paths);
  // One ontology is in view: counting its owl:Ontology declarations says nothing.
  const breakdown: OntologyBreakdown[] = DASHBOARD_KINDS.filter((kind) => kind.type !== 'ontology').map((kind) => ({
    type: kind.type, label: kind.label, symbol: kind.symbol, color: kind.color,
    count: kind.type === 'restriction' ? restrictions.length : tile.terms.filter((term) => term.type === kind.type).length,
  }));
  return { total: coverage.total, metrics: coverage.metrics, breakdown, restrictions };
}

export type OntologyTab = 'types' | 'network' | 'details';

/**
 * The open ontology's tab: Network; Details (the ontology's own, or the open term's entry);
 * else Types. A type view without a term (the sidebar's type picker) lists the types.
 */
export function ontologyDetailTab(query: string): OntologyTab {
  const params = new URLSearchParams(query);
  const view = params.get('view') || 'overview';
  if (view === 'network') return 'network';
  if (view === 'details' || (kindForView(view) && params.get('term'))) return 'details';
  return 'types';
}

/** A tab of the open ontology: the ontology stays open, and the sidebar's filters too. */
export function ontologyTabRoute(query: string, tab: OntologyTab): URLSearchParams {
  if (tab === 'network') return viewRoute(query, 'network');
  const params = new URLSearchParams(query);
  if (tab === 'details') {
    // An open term keeps its entry; without one, the ontology's own details.
    if (params.get('term')) return viewRoute(query, 'details');
    params.set('view', 'details');
    return params;
  }
  params.set('view', 'overview');
  params.delete('term');
  params.delete('termType');
  return params;
}

/**
 * View menu: with an ontology open, Dashboard, Network and Details open its tabs; without
 * one, Dashboard is the ontologies and the others as before.
 */
export function ontologyMenuRoute(query: string, view: string): URLSearchParams {
  const open = !!new URLSearchParams(query).get('dashboardFile');
  if (view === 'overview') return open ? ontologyTabRoute(query, 'types') : dashboardRoute(query);
  if (open && (view === 'network' || view === 'details')) return ontologyTabRoute(query, view);
  return viewRoute(query, view);
}

// ---------------------------------------------------------------------------
// Terms by type
// ---------------------------------------------------------------------------

export type TermsKind = 'all' | DictionaryTerm['type'] | 'restriction';

/**
 * The type the Types tab lists: the one picked in the sidebar's "All types" picker, or OWL
 * Restriction from the breakdown. Several picked show every type's columns over those types.
 */
export function termsKind(query: string): { kind: TermsKind; kinds: DictionaryTerm['type'][] } {
  if (new URLSearchParams(query).get('dashboardType') === 'restriction') return { kind: 'restriction', kinds: [] };
  const kinds = dictionaryFilters(query);
  return { kind: kinds.length === 1 ? kinds[0] : 'all', kinds };
}

export interface TermRecord {
  key: string;
  /** The term a click opens (a restriction's subject). */
  term: DictionaryTerm;
  name: string;
  type: DictionaryTerm['type'] | 'restriction';
  typeLabel: string;
  iri: string;
  definition: string;
  parents: string[];
  bucket: string;
  domain: string[];
  range: string[];
  inverse: string[];
  examples: string[];
  property: string;
  constraint: string;
  target: string;
}

const KIND_LABEL = Object.fromEntries(DASHBOARD_KINDS.map((kind) => [kind.type, kind.label])) as Record<string, string>;
const names = (links?: Array<{ name: string }>) => (links || []).map((link) => link.name);

function termRecord(term: DictionaryTerm): TermRecord {
  return {
    key: termKey(term), term, name: term.name, type: term.type, typeLabel: KIND_LABEL[term.type] || term.type,
    iri: term.id, definition: term.description || term.definitions?.[0]?.value || '',
    parents: names(term.parents), bucket: BFO_BUCKET_BY_URI[term.bfoBucket || '']?.type || '',
    domain: names(term.domain), range: names(term.range), inverse: names(term.inverse), examples: term.examples || [],
    property: '', constraint: '', target: '',
  };
}

/** The rows of the Types tab: the ontology's terms of the picked types, or its restrictions. */
export function termRecords(
  { kind, kinds }: { kind: TermsKind; kinds: DictionaryTerm['type'][] },
  fileTerms: DictionaryTerm[],
  restrictions: DashboardRestriction[],
): TermRecord[] {
  if (kind === 'restriction') {
    return restrictions.map((item) => ({
      ...termRecord(item.subject), key: item.key, type: 'restriction', typeLabel: KIND_LABEL.restriction,
      property: item.property.name, constraint: item.constraint || 'some', target: item.target.name,
    }));
  }
  return fileTerms.filter((term) => !kinds.length || kinds.includes(term.type)).map(termRecord);
}

export type TermKey =
  | 'name' | 'type' | 'definition' | 'iri' | 'subClassOf' | 'instanceOf' | 'bucket'
  | 'domain' | 'range' | 'inverse' | 'examples' | 'property' | 'constraint' | 'target';
export type TermViewType = 'gallery' | 'table' | 'list';

const TERM_PROPERTIES: PropertyDef<TermRecord, TermKey>[] = [
  { key: 'name', label: 'Name', type: 'title', values: (r) => [r.name] },
  { key: 'type', label: 'Type', type: 'select', values: (r) => [r.typeLabel], options: DASHBOARD_KINDS.map((kind) => kind.label) },
  { key: 'definition', label: 'Definition', type: 'text', values: (r) => one(r.definition) },
  { key: 'iri', label: 'IRI', type: 'text', values: (r) => [r.iri] },
  { key: 'subClassOf', label: 'Subclass of', type: 'multi', values: (r) => (r.type === 'entity' ? r.parents : []) },
  { key: 'instanceOf', label: 'Instance of', type: 'multi', values: (r) => (r.type === 'individual' ? r.parents : []) },
  { key: 'bucket', label: 'BFO bucket', type: 'select', values: (r) => one(r.bucket) },
  { key: 'domain', label: 'Domain', type: 'multi', values: (r) => r.domain },
  { key: 'range', label: 'Range', type: 'multi', values: (r) => r.range },
  { key: 'inverse', label: 'Inverse', type: 'multi', values: (r) => r.inverse },
  { key: 'examples', label: 'Examples', type: 'text', values: (r) => r.examples },
  { key: 'property', label: 'Property', type: 'select', values: (r) => one(r.property) },
  { key: 'constraint', label: 'Constraint', type: 'select', values: (r) => one(r.constraint) },
  { key: 'target', label: 'Target', type: 'select', values: (r) => one(r.target) },
];

export const TERMS_SCHEMA = createSchema<TermRecord, TermKey>(TERM_PROPERTIES);

/** The columns a type shows by default (its table and list). */
export const TERM_COLUMNS: Record<TermsKind, TermKey[]> = {
  all: ['type', 'definition', 'iri'],
  entity: ['subClassOf', 'bucket', 'definition'],
  relationship: ['domain', 'range', 'inverse', 'definition'],
  attribute: ['domain', 'range', 'definition'],
  annotation: ['definition', 'iri'],
  individual: ['instanceOf', 'definition'],
  restriction: ['property', 'constraint', 'target'],
};

const TERM_VIEW_TYPE_LABELS: Record<TermViewType, string> = { gallery: 'Gallery', table: 'Table', list: 'List' };

const TERM_VIEWS = new Map<TermsKind, DatabaseViewsOptions<TermKey, TermViewType>>();

/** A type's views, saved apart from the other types' (each keeps its sort, filters and columns). */
export function termViewsFor(kind: TermsKind): DatabaseViewsOptions<TermKey, TermViewType> {
  const cached = TERM_VIEWS.get(kind);
  if (cached) return cached;
  const options: DatabaseViewsOptions<TermKey, TermViewType> = {
    storagePrefix: `nexus.ontology.terms.${kind}.views.v1`,
    viewTypeLabels: TERM_VIEW_TYPE_LABELS,
    propertyKeys: TERM_PROPERTIES.map((p) => p.key),
    titleKey: 'name',
    // The Gallery keeps the type tiles: their kind shows on each.
    createView: (type, name) => ({ name, type, visible: type === 'gallery' ? [] : [...TERM_COLUMNS[kind]], filters: [], sort: null, groupBy: null }),
    defaultViews: () => [options.createView('gallery', 'Gallery'), options.createView('table', 'Table')],
  };
  TERM_VIEWS.set(kind, options);
  return options;
}

export function termGroups(records: TermRecord[], view: ViewConfig<TermKey, TermViewType>, search: string) {
  const { applyFilters, applySearch, applySort, groupRecords } = TERMS_SCHEMA;
  return groupRecords(applySort(applySearch(applyFilters(records, view.filters, view.columnFilters), search), view.sort), view.groupBy);
}

/** The first ``limit`` rows across the groups, in order (a long list shows more on demand). */
export function limitGroups<R>(groups: Array<{ key: string; label: string; records: R[] }>, limit: number) {
  let left = limit;
  return groups.map((group) => {
    const records = group.records.slice(0, Math.max(0, left));
    left -= records.length;
    return { ...group, records };
  }).filter((group) => group.records.length > 0);
}
