/**
 * The Ontology page, Datasets-style (#1719): the workspace's ontologies as a database
 * (Gallery grouped by module, Table, List), and one ontology's detail page with its KPIs
 * and the tabs Terms · Details. The Terms tab lists the ontology's terms as a
 * database too; the sidebar's type picker decides which type, and the type decides the
 * columns. Pure helpers: the components read and route through them.
 */
import { createSchema, FILTER_OPERATOR_LABELS, operatorNeedsValue, type Filter, type PropertyDef, type ViewConfig } from '@/components/database-view/model';
import type { DatabaseViewsOptions } from '@/components/database-view/use-database-views';
import { BFO_BUCKET_BY_URI } from './bfo-buckets';
import {
  DASHBOARD_KINDS,
  DASHBOARD_METADATA,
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
import { dictionaryFilterRoute, dictionaryFilters, kindForView, viewRoute } from './ontology-navigation';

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
  /** Classes, object/data/annotation properties and individuals it declares. */
  classes: number;
  properties: number;
  individuals: number;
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
    const kinds = kindCounts(tile.terms);
    return {
      path: tile.path,
      name: tile.name,
      module: tile.moduleName,
      source: info?.source === 'workspace' ? 'Workspace' : 'Module',
      description: tile.description || ontologies.find(item => item.description && item.sources?.some(source => source.path === tile.path))?.description || '',
      types: counted ? counted.types : local!.types,
      ...kinds,
      coverage: counted ? counted.coverage : local!.coverage,
      imports: (info?.imports || []).map(importName),
      failed: tile.failed,
      tile,
      computedAt: counted?.computedAt ?? null,
    };
  });
}

/** Classes, properties and individuals declared in one file (the gallery card's figures). */
function kindCounts(terms: DictionaryTerm[]) {
  let classes = 0;
  let properties = 0;
  let individuals = 0;
  for (const term of terms) {
    if (term.type === 'entity') classes += 1;
    else if (term.type === 'relationship' || term.type === 'attribute' || term.type === 'annotation') properties += 1;
    else if (term.type === 'individual') individuals += 1;
  }
  return { classes, properties, individuals };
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

export type OntologyKey = 'name' | 'module' | 'source' | 'description' | 'types' | 'classes' | 'properties' | 'individuals' | 'coverage' | 'imports';
export type OntologyViewType = 'gallery' | 'table';

const ONTOLOGY_PROPERTIES: PropertyDef<OntologyRecord, OntologyKey>[] = [
  { key: 'name', label: 'Ontology', type: 'title', values: (r) => [r.name] },
  { key: 'module', label: 'Module', type: 'select', values: (r) => [r.module] },
  { key: 'source', label: 'Source', type: 'select', values: (r) => [r.source], options: ['Module', 'Workspace'] },
  { key: 'description', label: 'Description', type: 'text', values: (r) => one(r.description) },
  { key: 'types', label: 'Types', type: 'text', values: (r) => [r.types.toLocaleString()], sortValue: (r) => numberKey(r.types) },
  { key: 'classes', label: 'Classes', type: 'text', values: (r) => [r.classes.toLocaleString()], sortValue: (r) => numberKey(r.classes) },
  { key: 'properties', label: 'Properties', type: 'text', values: (r) => [r.properties.toLocaleString()], sortValue: (r) => numberKey(r.properties) },
  { key: 'individuals', label: 'Individuals', type: 'text', values: (r) => [r.individuals.toLocaleString()], sortValue: (r) => numberKey(r.individuals) },
  {
    key: 'coverage', label: 'Coverage', type: 'text',
    values: (r) => one(percent(r.coverage)), sortValue: (r) => numberKey(r.coverage),
  },
  { key: 'imports', label: 'Imports', type: 'multi', values: (r) => r.imports },
];

export const ONTOLOGIES_SCHEMA = createSchema<OntologyRecord, OntologyKey>(ONTOLOGY_PROPERTIES);

/** Upper-ontology modules that get a one-click filter beside the views, when the list has them. */
const QUICK_MODULES = ['bfo', 'cco'] as const;
export type QuickModule = (typeof QUICK_MODULES)[number];

/** BFO and CCO, in that order, using the module name the list actually stores. */
export function presentQuickModules(modules: Iterable<string>): { key: QuickModule; value: string }[] {
  const found = new Map<string, string>();
  for (const name of modules) {
    const key = name.trim().toLowerCase();
    if ((key === 'bfo' || key === 'cco') && !found.has(key)) found.set(key, name);
  }
  return QUICK_MODULES.filter((key) => found.has(key)).map((key) => ({ key, value: found.get(key)! }));
}

/** The module filter the quick button applies: on again clears it, and it replaces any other module filter. */
export function toggleQuickModule(filters: Filter<OntologyKey>[], value: string): Filter<OntologyKey>[] {
  const needle = value.trim().toLowerCase();
  const on = filters.some((filter) => filter.property === 'module' && filter.operator === 'is' && filter.value.trim().toLowerCase() === needle);
  const rest = filters.filter((filter) => filter.property !== 'module');
  return on ? rest : [...rest, { id: 'quick-module', property: 'module', operator: 'is', value }];
}

/** Filters that actually narrow the list. A row still being filled in the menu is left out. */
export function appliedOntologyFilters(filters: Filter<OntologyKey>[]): Filter<OntologyKey>[] {
  return filters.filter((filter) => filter.property in ONTOLOGIES_SCHEMA.propertyByKey && (!operatorNeedsValue(filter.operator) || filter.value.trim() !== ''));
}

/** "Module is BFO". BFO and CCO keep the name the quick button shows. */
export function appliedFilterLabel(filter: Filter<OntologyKey>): string {
  const property = ONTOLOGIES_SCHEMA.propertyByKey[filter.property].label;
  const operator = FILTER_OPERATOR_LABELS[filter.operator];
  if (!operatorNeedsValue(filter.operator)) return `${property} ${operator}`;
  const raw = filter.value.trim();
  const value = filter.property === 'module' && (raw.toLowerCase() === 'bfo' || raw.toLowerCase() === 'cco') ? raw.toUpperCase() : raw;
  return `${property} ${operator} ${value}`;
}

const VIEW_TYPE_LABELS: Record<OntologyViewType, string> = { gallery: 'Gallery', table: 'Table' };

const CARD_FIGURES: OntologyKey[] = ['classes', 'properties'];

const ONTOLOGY_VISIBLE: Record<OntologyViewType, OntologyKey[]> = {
  // A card: its description, then its classes and properties (every kind, one total).
  gallery: [...CARD_FIGURES],
  table: ['module', 'source', 'types', 'coverage', 'imports'],
};

export const ONTOLOGY_VIEWS: DatabaseViewsOptions<OntologyKey, OntologyViewType> = {
  // v4: Board is not a view of this page (#1714). Older saves are not read back.
  storagePrefix: 'nexus.ontology.ontologies.views.v4',
  viewTypeLabels: VIEW_TYPE_LABELS,
  propertyKeys: ONTOLOGY_PROPERTIES.map((p) => p.key),
  titleKey: 'name',
  createView: (type, name) => ({
    name, type, visible: [...ONTOLOGY_VISIBLE[type]], filters: [], sort: null, groupBy: null,
  }),
  defaultViews: () => (['gallery', 'table'] as const).map((type) => ONTOLOGY_VIEWS.createView(type, VIEW_TYPE_LABELS[type])),
};

/** The figures over the ontologies the page lists (after the sidebar's filters): how many and
 *  in how many modules, then their classes, properties (object, data, annotation) and
 *  individuals, each counted once however many of the listed files declare it. */
export function ontologiesKpis(records: OntologyRecord[], terms: DictionaryTerm[] = []) {
  const seen = {
    entity: new Set<string>(), relationship: new Set<string>(), attribute: new Set<string>(),
    annotation: new Set<string>(), individual: new Set<string>(),
  };
  for (const record of records) {
    for (const term of record.tile.terms) {
      if (term.type in seen) seen[term.type as keyof typeof seen].add(term.id);
    }
  }
  return {
    ontologies: records.length,
    modules: new Set(records.map((record) => record.module)).size,
    classes: seen.entity.size,
    objectProperties: seen.relationship.size,
    dataProperties: seen.attribute.size,
    annotationProperties: seen.annotation.size,
    properties: seen.relationship.size + seen.attribute.size + seen.annotation.size,
    // Restrictions made in the listed ontologies, on the workspace's terms (their subjects may be declared elsewhere).
    restrictions: dashboardRestrictions(terms, records.map((record) => record.path)).length,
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

/** The five figures of one ontology, in the order the detail page shows them. */
const KIND_FIGURES = [
  { type: 'entity', label: 'Classes' },
  { type: 'relationship', label: 'Object Properties' },
  { type: 'attribute', label: 'Data Properties' },
  { type: 'annotation', label: 'Annotation Properties' },
  { type: 'restriction', label: 'Restrictions' },
] as const;

export type OntologyKindFigure = {
  type: (typeof KIND_FIGURES)[number]['type'];
  label: string;
  count: number;
  /** Share of this kind carrying the literal in this file; null when the kind is empty. */
  labelRatio: number | null;
  definitionRatio: number | null;
  exampleRatio: number | null;
};

/** How many of `terms` carry that literal in this file. Empty kinds have no share. */
function annotationShare(terms: DictionaryTerm[], path: string, key: 'label' | 'definition' | 'example') {
  if (!terms.length) return null;
  return terms.filter((term) => term.metadata?.[key]?.includes(path)).length / terms.length;
}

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
  const ofKind = (type: OntologyKindFigure['type']) => tile.terms.filter((term) => term.type === type);
  const figures: OntologyKindFigure[] = KIND_FIGURES.map((kind) => {
    const members = kind.type === 'restriction' ? [] : ofKind(kind.type);
    const count = kind.type === 'restriction' ? restrictions.length : members.length;
    // A restriction is a statement, not a named term, so none of these literals apply.
    const ratio = (key: 'label' | 'definition' | 'example') => members.length ? annotationShare(members, tile.path, key) : count ? 0 : null;
    return {
      type: kind.type, label: kind.label, count,
      labelRatio: ratio('label'), definitionRatio: ratio('definition'), exampleRatio: ratio('example'),
    };
  });
  return { total: coverage.total, metrics: coverage.metrics, breakdown, figures, restrictions };
}

/** Labels on the detail page's metadata coverage visuals. */
export const ONTOLOGY_METADATA_LABELS = {
  label: 'RDFS:label',
  definition: 'SKOS:definition',
  example: 'SKOS:example',
} as const;

/** Shown on hover over each metadata coverage card title. */
export const ONTOLOGY_METADATA_DEFINITIONS = {
  label: 'rdfs:label provides a human-readable name for a resource (class, property, individual, or ontology).',
  definition: 'skos:definition states the meaning of a concept, in prose or another literal.',
  example: 'skos:example gives an example of how a concept is used or instantiated.',
} as const;

const FIGURE_METADATA_RATIO = {
  label: 'labelRatio',
  definition: 'definitionRatio',
  example: 'exampleRatio',
} as const satisfies Record<(typeof DASHBOARD_METADATA)[number]['key'], keyof OntologyKindFigure>;

export type OntologyMetadataCoverageCard = {
  key: (typeof DASHBOARD_METADATA)[number]['key'];
  label: string;
  definition: string;
  average: number | null;
  byKind: Array<{ label: string; ratio: number | null }>;
};

/** Weighted mean over kinds that declare terms; restrictions carry no literals and are omitted. */
function metadataCoverageAverage(figures: OntologyKindFigure[], key: (typeof DASHBOARD_METADATA)[number]['key']) {
  const ratioKey = FIGURE_METADATA_RATIO[key];
  let total = 0;
  let weighted = 0;
  for (const figure of figures) {
    if (!figure.count) continue;
    const ratio = figure[ratioKey];
    if (ratio === null) continue;
    total += figure.count;
    weighted += ratio * figure.count;
  }
  return total ? weighted / total : null;
}

/** Global average and per-kind shares for the three metadata visuals under the KPIs. */
export function ontologyMetadataCoverage(figures: OntologyKindFigure[]): OntologyMetadataCoverageCard[] {
  const kinds = figures.filter((figure) => figure.type !== 'restriction');
  return DASHBOARD_METADATA.map((field) => ({
    key: field.key,
    label: ONTOLOGY_METADATA_LABELS[field.key],
    definition: ONTOLOGY_METADATA_DEFINITIONS[field.key],
    average: metadataCoverageAverage(kinds, field.key),
    byKind: kinds.map((figure) => ({
      label: figure.label,
      ratio: figure[FIGURE_METADATA_RATIO[field.key]],
    })),
  }));
}

export type OntologyTab = 'overview' | 'types' | 'terms' | 'details';

/**
 * The open ontology's tab: Overview by default; Network (`view=types` or `view=network`);
 * Terms (`view=terms`, Gallery and Table); Details (the ontology's own facts).
 * A term is a different page (`view=term`), not a tab.
 */
export function ontologyDetailTab(query: string): OntologyTab {
  const params = new URLSearchParams(query);
  const view = params.get('view') || 'overview';
  if (view === 'details') return 'details';
  if (view === 'terms') return 'terms';
  if (view === 'types' || view === 'network' || kindForView(view)) return 'types';
  return 'overview';
}

/** A tab of the open ontology: the ontology stays open, and the sidebar's filters too. */
export function ontologyTabRoute(query: string, tab: OntologyTab): URLSearchParams {
  const params = new URLSearchParams(query);
  if (tab === 'details') {
    params.delete('term');
    params.delete('termType');
    params.delete('from');
    params.set('view', 'details');
    return params;
  }
  params.set('view', tab);
  params.delete('term');
  params.delete('termType');
  return params;
}

/** A KPI figure of the open ontology: its Terms tab, filtered to that kind, however often it is clicked. */
export function ontologyKindTermsRoute(query: string, type: OntologyKindFigure['type']): URLSearchParams {
  const params = dictionaryFilterRoute(query, type === 'restriction' ? 'all' : type);
  if (type === 'restriction') params.set('dashboardType', 'restriction');
  return ontologyTabRoute(params.toString(), 'terms');
}

const TERM_RETURN_VIEWS = ['overview', 'types', 'network', 'terms', 'details'] as const;
export type TermReturnView = (typeof TERM_RETURN_VIEWS)[number];

export const TERM_RETURN_LABELS: Record<TermReturnView, string> = {
  overview: 'Overview',
  types: 'Network',
  network: 'BFO 7 Buckets',
  terms: 'Terms',
  details: 'Details',
};

function termReturnView(value: string | null): TermReturnView | null {
  return TERM_RETURN_VIEWS.find((view) => view === value) ?? null;
}

/**
 * A term's own page (`view=term`), shareable as a URL. An open ontology stays in
 * `dashboardFile`; `from` is the ontology tab to return to. The ontology's Details tab
 * is not this page.
 */
export function termPageRoute(current: string, term: Pick<DictionaryTerm, 'id' | 'type'>): URLSearchParams {
  const previous = new URLSearchParams(current);
  const params = new URLSearchParams(current);
  params.set('term', term.id);
  params.set('termType', term.type);
  params.set('view', 'term');
  params.set('browser', 'dictionary');
  if (params.get('dashboardFile')) {
    const from = termReturnView(previous.get('view')) ?? termReturnView(previous.get('from')) ?? 'overview';
    params.set('from', from);
  } else {
    params.delete('from');
  }
  return params;
}

/** Leave the term page: the ontology tab named in `from`, or the ontologies list. */
export function termPageReturnRoute(current: string): URLSearchParams {
  const params = new URLSearchParams(current);
  const from = termReturnView(params.get('from')) ?? 'overview';
  params.delete('term');
  params.delete('termType');
  params.delete('from');
  if (!params.get('dashboardFile')) return dashboardRoute(params.toString());
  if (from === 'network') return viewRoute(params.toString(), 'network');
  return ontologyTabRoute(params.toString(), from);
}

export function termPageReturnLabel(current: string): string {
  const params = new URLSearchParams(current);
  if (!params.get('dashboardFile')) return 'All Ontologies';
  return TERM_RETURN_LABELS[termReturnView(params.get('from')) ?? 'overview'];
}

/** The ontology declaration as its own term page (not the ontology's Details tab). */
export function ontologyDetailsEntryRoute(query: string, declarationId: string): URLSearchParams {
  const params = termPageRoute(query, { id: declarationId, type: 'entity' });
  params.set('termType', 'ontology');
  return params;
}

/**
 * View menu: with an ontology open, Dashboard keeps its Overview page; other views leave
 * the detail page and use the dictionary canvas. Without an open file, unchanged.
 */
export function ontologyMenuRoute(query: string, view: string): URLSearchParams {
  const open = !!new URLSearchParams(query).get('dashboardFile');
  if (view === 'overview') return open ? ontologyTabRoute(query, 'overview') : dashboardRoute(query);
  if (open) {
    const params = viewRoute(query, view);
    params.delete('dashboardFile');
    return params;
  }
  return viewRoute(query, view);
}

// ---------------------------------------------------------------------------
// Terms by type
// ---------------------------------------------------------------------------

export type TermsKind = 'all' | DictionaryTerm['type'] | 'restriction';

/**
 * The type the Terms tab lists: the one picked in the sidebar's "All types" picker, or OWL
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

/** The rows of the Terms tab: the ontology's terms of the picked types, or its restrictions. */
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
export type TermViewType = 'gallery' | 'table' | 'list' | 'network';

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

const TERM_VIEW_TYPE_LABELS: Record<TermViewType, string> = { gallery: 'Gallery', table: 'Table', list: 'List', network: 'Network' };

/** A set saved before BFO 7 Buckets was a view (version 1) gains one, once. */
function upgradeTermViews(
  views: ViewConfig<TermKey, TermViewType>[],
  from: number,
  options: DatabaseViewsOptions<TermKey, TermViewType>,
): (ViewConfig<TermKey, TermViewType> | Omit<ViewConfig<TermKey, TermViewType>, 'id'>)[] {
  if (from >= 2 || views.some((view) => view.type === 'network')) return views;
  return [...views, options.createView('network', 'BFO 7 Buckets')];
}

const TERM_VIEWS = new Map<TermsKind, DatabaseViewsOptions<TermKey, TermViewType>>();

/** A type's views, saved apart from the other types' (each keeps its sort, filters and columns). */
export function termViewsFor(kind: TermsKind): DatabaseViewsOptions<TermKey, TermViewType> {
  const cached = TERM_VIEWS.get(kind);
  if (cached) return cached;
  const options: DatabaseViewsOptions<TermKey, TermViewType> = {
    storagePrefix: `nexus.ontology.terms.${kind}.views.v1`,
    version: 2,
    upgrade: (views, from) => upgradeTermViews(views, from, options),
    viewTypeLabels: TERM_VIEW_TYPE_LABELS,
    propertyKeys: TERM_PROPERTIES.map((p) => p.key),
    titleKey: 'name',
    // The Gallery keeps the type tiles: their kind shows on each. Network draws the classes.
    createView: (type, name) => ({
      name, type, visible: type === 'gallery' || type === 'network' ? [] : [...TERM_COLUMNS[kind]], filters: [], sort: null, groupBy: null,
    }),
    defaultViews: () => [
      options.createView('gallery', 'Gallery'),
      options.createView('table', 'Table'),
      options.createView('network', 'BFO 7 Buckets'),
    ],
  };
  TERM_VIEWS.set(kind, options);
  return options;
}

const TERM_NETWORK_VIEWS = new Map<TermsKind, DatabaseViewsOptions<TermKey, TermViewType>>();

/** Named 7 buckets views for the Network tab. Each view keeps the properties it draws. */
export function termNetworkViewsFor(kind: TermsKind): DatabaseViewsOptions<TermKey, TermViewType> {
  const cached = TERM_NETWORK_VIEWS.get(kind);
  if (cached) return cached;
  const options: DatabaseViewsOptions<TermKey, TermViewType> = {
    storagePrefix: `nexus.ontology.terms.${kind}.network.views.v1`,
    version: 1,
    viewTypeLabels: TERM_VIEW_TYPE_LABELS,
    propertyKeys: TERM_PROPERTIES.map((p) => p.key),
    titleKey: 'name',
    createView: (type, name) => ({
      name, type, visible: [], filters: [], sort: null, groupBy: null,
    }),
    defaultViews: () => [options.createView('network', 'BFO 7 Buckets')],
  };
  TERM_NETWORK_VIEWS.set(kind, options);
  return options;
}

const TERM_CATALOG_VIEWS = new Map<TermsKind, DatabaseViewsOptions<TermKey, TermViewType>>();

/** Gallery and Table for the ontology Details tab, saved apart from the Network graph. */
export function termCatalogViewsFor(kind: TermsKind): DatabaseViewsOptions<TermKey, TermViewType> {
  const cached = TERM_CATALOG_VIEWS.get(kind);
  if (cached) return cached;
  const options: DatabaseViewsOptions<TermKey, TermViewType> = {
    storagePrefix: `nexus.ontology.terms.${kind}.catalog.views.v1`,
    version: 1,
    viewTypeLabels: TERM_VIEW_TYPE_LABELS,
    propertyKeys: TERM_PROPERTIES.map((p) => p.key),
    titleKey: 'name',
    createView: (type, name) => ({
      name, type, visible: type === 'gallery' ? [] : [...TERM_COLUMNS[kind]], filters: [], sort: null, groupBy: null,
    }),
    defaultViews: () => [
      options.createView('gallery', 'Gallery'),
      options.createView('table', 'Table'),
    ],
  };
  TERM_CATALOG_VIEWS.set(kind, options);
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
