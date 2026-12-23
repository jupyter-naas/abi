/**
 * The Ontology page, Datasets-style (#1719): the workspace's ontologies as a database
 * (Gallery grouped by module, Table, List), and one ontology's detail page with its KPIs
 * and the tabs Terms · Details. The Terms tab lists the ontology's terms as a
 * database too; the sidebar's type picker decides which type, and the type decides the
 * columns. Pure helpers: the components read and route through them.
 *
 * What a person reads comes from the catalog (`ontology.model`): helpers return a `Message`, or take
 * `text` (the component's `useText()`); the schemas and views are built per language
 * (`useOntologiesSchema`, `useTermsSchema`, `useOntologyViews`, `termViewsFor(kind, text)`).
 */
import { useMemo } from 'react';
import { msg, useText, type Message, type Text } from '@/i18n/message';
import { createSchema, type DatabaseSchema, operatorNeedsValue, type Filter, type PropertyDef, type ViewConfig } from '@/components/database-view/model';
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
/** What `text` is: the component's `useText()`, a `Text` in the page's language. */
export type TextOf = (value: Text) => string;
const figure = (text: TextOf, value: number) => text(msg('ontology.model.number', { value }));
const percent = (text: TextOf, ratio: number | null) =>
  ratio === null ? '' : text(msg('ontology.model.percent', { value: ratio }));

/** "12 ontologies". */
export const ontologiesBadge = (count: number): Message => msg('ontology.model.ontologiesBadge', { count });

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
  /** A module's file, or one created in a workspace (S4); the views name it (`ontology.model.source`). */
  source: 'module' | 'workspace';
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
      source: info?.source === 'workspace' ? 'workspace' : 'module',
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

const ONTOLOGY_KEYS: OntologyKey[] = ['name', 'module', 'source', 'description', 'types', 'classes', 'properties', 'individuals', 'coverage', 'imports'];

function ontologyProperties(text: TextOf): PropertyDef<OntologyRecord, OntologyKey>[] {
  const label = (key: OntologyKey) => text(msg(`ontology.model.ontologyColumns.${key}`));
  const source = (value: OntologyRecord['source']) => text(msg('ontology.model.source', { source: value }));
  return [
    { key: 'name', label: label('name'), type: 'title', values: (r) => [r.name] },
    { key: 'module', label: label('module'), type: 'select', values: (r) => [r.module] },
    { key: 'source', label: label('source'), type: 'select', values: (r) => [source(r.source)], options: [source('module'), source('workspace')] },
    { key: 'description', label: label('description'), type: 'text', values: (r) => one(r.description) },
    { key: 'types', label: label('types'), type: 'text', values: (r) => [figure(text, r.types)], sortValue: (r) => numberKey(r.types) },
    { key: 'classes', label: label('classes'), type: 'text', values: (r) => [figure(text, r.classes)], sortValue: (r) => numberKey(r.classes) },
    { key: 'properties', label: label('properties'), type: 'text', values: (r) => [figure(text, r.properties)], sortValue: (r) => numberKey(r.properties) },
    { key: 'individuals', label: label('individuals'), type: 'text', values: (r) => [figure(text, r.individuals)], sortValue: (r) => numberKey(r.individuals) },
    {
      key: 'coverage', label: label('coverage'), type: 'text',
      values: (r) => one(percent(text, r.coverage)), sortValue: (r) => numberKey(r.coverage),
    },
    { key: 'imports', label: label('imports'), type: 'multi', values: (r) => r.imports },
  ];
}

/** The ontologies as a database, in the language of `text`. */
export function ontologiesSchema(text: TextOf): DatabaseSchema<OntologyRecord, OntologyKey> {
  return createSchema<OntologyRecord, OntologyKey>(ontologyProperties(text));
}

/** `ontologiesSchema` in a component, in the page's language. */
export function useOntologiesSchema(): DatabaseSchema<OntologyRecord, OntologyKey> {
  const text = useText();
  return useMemo(() => ontologiesSchema(text), [text]);
}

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
  return filters.filter((filter) => (ONTOLOGY_KEYS as string[]).includes(filter.property) && (!operatorNeedsValue(filter.operator) || filter.value.trim() !== ''));
}

/** "Module is BFO". BFO and CCO keep the name the quick button shows. */
export function appliedFilterLabel(filter: Filter<OntologyKey>, schema: DatabaseSchema<OntologyRecord, OntologyKey>, text: TextOf): string {
  const property = schema.propertyByKey[filter.property].label;
  const operator = text(msg(`ui.databaseView.operators.${filter.operator}`));
  if (!operatorNeedsValue(filter.operator)) return text(msg('ontology.model.appliedFilterNoValue', { property, operator }));
  const raw = filter.value.trim();
  const value = filter.property === 'module' && (raw.toLowerCase() === 'bfo' || raw.toLowerCase() === 'cco') ? raw.toUpperCase() : raw;
  return text(msg('ontology.model.appliedFilter', { property, operator, value }));
}

type ViewTypeLabels<T extends string> = Record<T, string>;
const viewTypeLabels = <T extends string>(text: TextOf, types: readonly T[]): ViewTypeLabels<T> =>
  Object.fromEntries(types.map((type) => [type, text(msg(`ontology.model.viewTypes.${type as 'gallery'}`))])) as ViewTypeLabels<T>;

const CARD_FIGURES: OntologyKey[] = ['classes', 'properties'];

const ONTOLOGY_VISIBLE: Record<OntologyViewType, OntologyKey[]> = {
  // A card: its description, then its classes and properties (every kind, one total).
  gallery: [...CARD_FIGURES],
  table: ['module', 'source', 'types', 'coverage', 'imports'],
};

/** The ontologies' views; a new view is named in the language of `text`. */
export function ontologyViews(text: TextOf): DatabaseViewsOptions<OntologyKey, OntologyViewType> {
  const labels = viewTypeLabels<OntologyViewType>(text, ['gallery', 'table']);
  const options: DatabaseViewsOptions<OntologyKey, OntologyViewType> = {
    // v4: Board is not a view of this page (#1714). Older saves are not read back.
    storagePrefix: 'nexus.ontology.ontologies.views.v4',
    viewTypeLabels: labels,
    propertyKeys: ONTOLOGY_KEYS,
    titleKey: 'name',
    createView: (type, name) => ({
      name, type, visible: [...ONTOLOGY_VISIBLE[type]], filters: [], sort: null, groupBy: null,
    }),
    defaultViews: () => (['gallery', 'table'] as const).map((type) => options.createView(type, labels[type])),
  };
  return options;
}

/** `ontologyViews` in a component, in the page's language. */
export function useOntologyViews(): DatabaseViewsOptions<OntologyKey, OntologyViewType> {
  const text = useText();
  return useMemo(() => ontologyViews(text), [text]);
}

/** The figures over the ontologies the page lists (after the sidebar's filters): how many and
 *  in how many modules, then their classes, properties (object, data, annotation) and
 *  individuals, each counted once however many of the listed files declare it. */
export function ontologiesKpis(records: OntologyRecord[], terms: DictionaryTerm[] = []) {
  const seen = {
    entity: new Set<string>(), relationship: new Set<string>(), attribute: new Set<string>(),
    annotation: new Set<string>(),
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
  };
}

/** The rows a view shows: its filters, the search, its sort, then its grouping. */
export function ontologyGroups(records: OntologyRecord[], view: ViewConfig<OntologyKey, OntologyViewType>, search: string, schema: DatabaseSchema<OntologyRecord, OntologyKey>) {
  const { applyFilters, applySearch, applySort, groupRecords } = schema;
  return groupRecords(applySort(applySearch(applyFilters(records, view.filters, view.columnFilters), search), view.sort), view.groupBy);
}

// ---------------------------------------------------------------------------
// One ontology: KPIs, tabs and routes
// ---------------------------------------------------------------------------

export type OntologyBreakdown = { type: (typeof DASHBOARD_KINDS)[number]['type']; label: Message; symbol: string; color: string; count: number };

/** The five figures of one ontology, in the order the detail page shows them (`ontology.model.figures`). */
const KIND_FIGURES = ['entity', 'relationship', 'attribute', 'annotation', 'restriction'] as const;

export type OntologyKindFigure = {
  type: (typeof KIND_FIGURES)[number];
  label: Message;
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
  const figures: OntologyKindFigure[] = KIND_FIGURES.map((type) => {
    const members = type === 'restriction' ? [] : ofKind(type);
    const count = type === 'restriction' ? restrictions.length : members.length;
    // A restriction is a statement, not a named term, so none of these literals apply.
    const ratio = (key: 'label' | 'definition' | 'example') => members.length ? annotationShare(members, tile.path, key) : count ? 0 : null;
    return {
      type, label: msg(`ontology.model.figures.${type}`), count,
      labelRatio: ratio('label'), definitionRatio: ratio('definition'), exampleRatio: ratio('example'),
    };
  });
  return { total: coverage.total, metrics: coverage.metrics, breakdown, figures, restrictions };
}

/** Labels on the detail page's metadata coverage visuals: the predicates, as Turtle writes them. */
export const ONTOLOGY_METADATA_LABELS = {
  label: 'RDFS:label',
  definition: 'SKOS:definition',
  example: 'SKOS:example',
} as const;

/** Shown on hover over each metadata coverage card title. */
export const ONTOLOGY_METADATA_DEFINITIONS = {
  label: msg('ontology.model.metadataDefinitions.label'),
  definition: msg('ontology.model.metadataDefinitions.definition'),
  example: msg('ontology.model.metadataDefinitions.example'),
} as const;

const FIGURE_METADATA_RATIO = {
  label: 'labelRatio',
  definition: 'definitionRatio',
  example: 'exampleRatio',
} as const satisfies Record<(typeof DASHBOARD_METADATA)[number]['key'], keyof OntologyKindFigure>;

export type OntologyMetadataCoverageCard = {
  key: (typeof DASHBOARD_METADATA)[number]['key'];
  label: string;
  definition: Message;
  average: number | null;
  byKind: Array<{ label: Message; ratio: number | null }>;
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

export type OntologyTab = 'overview' | 'types' | 'terms' | 'details' | 'history';

/**
 * The open ontology's tab: Overview by default; Network (`view=types` or `view=network`);
 * Terms (`view=terms`, Gallery and Table); Details (the ontology's own facts); History
 * (`view=history`, a workspace ontology's versions, #2200). A term is a different page (`view=term`), not a tab.
 */
export function ontologyDetailTab(query: string): OntologyTab {
  const params = new URLSearchParams(query);
  const view = params.get('view') || 'overview';
  if (view === 'details') return 'details';
  if (view === 'history') return 'history';
  if (view === 'terms') return 'terms';
  if (view === 'types' || view === 'network' || kindForView(view)) return 'types';
  return 'overview';
}

/** A tab of the open ontology: the ontology stays open, and the sidebar's filters too. */
export function ontologyTabRoute(query: string, tab: OntologyTab): URLSearchParams {
  const params = new URLSearchParams(query);
  if (tab === 'details' || tab === 'history') {
    params.delete('term');
    params.delete('termType');
    params.delete('from');
    params.set('view', tab);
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

/** Where the term page's Back goes: the ontology tab it left ("BFO 7 Buckets"), or "All Ontologies". */
export function termPageReturnLabel(current: string): Message {
  const params = new URLSearchParams(current);
  const view = params.get('dashboardFile') ? termReturnView(params.get('from')) ?? 'overview' : 'all';
  return msg('ontology.model.returnTo', { view });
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

const KIND_LABEL = Object.fromEntries(DASHBOARD_KINDS.map((kind) => [kind.type, kind.label])) as Record<string, Message>;
const names = (links?: Array<{ name: string }>) => (links || []).map((link) => link.name);

function termRecord(term: DictionaryTerm): TermRecord {
  return {
    key: termKey(term), term, name: term.name, type: term.type,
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
      ...termRecord(item.subject), key: item.key, type: 'restriction',
      property: item.property.name, constraint: item.constraint || 'some', target: item.target.name,
    }));
  }
  return fileTerms.filter((term) => !kinds.length || kinds.includes(term.type)).map(termRecord);
}

export type TermKey =
  | 'name' | 'type' | 'definition' | 'iri' | 'subClassOf' | 'instanceOf' | 'bucket'
  | 'domain' | 'range' | 'inverse' | 'examples' | 'property' | 'constraint' | 'target';
export type TermViewType = 'gallery' | 'table' | 'list' | 'network';

const TERM_KEYS: TermKey[] = ['name', 'type', 'definition', 'iri', 'subClassOf', 'instanceOf', 'bucket', 'domain', 'range', 'inverse', 'examples', 'property', 'constraint', 'target'];

/** A term record's kind as the views name it ("Class", "OWL Restriction"). */
export const termTypeLabel = (record: Pick<TermRecord, 'type'>): Message => KIND_LABEL[record.type];

function termProperties(text: TextOf): PropertyDef<TermRecord, TermKey>[] {
  const label = (key: TermKey) => text(msg(`ontology.model.termColumns.${key}`));
  return [
    { key: 'name', label: label('name'), type: 'title', values: (r) => [r.name] },
    { key: 'type', label: label('type'), type: 'select', values: (r) => [text(termTypeLabel(r))], options: DASHBOARD_KINDS.map((kind) => text(kind.label)) },
    { key: 'definition', label: label('definition'), type: 'text', values: (r) => one(r.definition) },
    { key: 'iri', label: label('iri'), type: 'text', values: (r) => [r.iri] },
    { key: 'subClassOf', label: label('subClassOf'), type: 'multi', values: (r) => (r.type === 'entity' ? r.parents : []) },
    { key: 'instanceOf', label: label('instanceOf'), type: 'multi', values: (r) => (r.type === 'individual' ? r.parents : []) },
    { key: 'bucket', label: label('bucket'), type: 'select', values: (r) => one(r.bucket) },
    { key: 'domain', label: label('domain'), type: 'multi', values: (r) => r.domain },
    { key: 'range', label: label('range'), type: 'multi', values: (r) => r.range },
    { key: 'inverse', label: label('inverse'), type: 'multi', values: (r) => r.inverse },
    { key: 'examples', label: label('examples'), type: 'text', values: (r) => r.examples },
    { key: 'property', label: label('property'), type: 'select', values: (r) => one(r.property) },
    { key: 'constraint', label: label('constraint'), type: 'select', values: (r) => one(r.constraint) },
    { key: 'target', label: label('target'), type: 'select', values: (r) => one(r.target) },
  ];
}

/** The terms as a database, in the language of `text`. */
export function termsSchema(text: TextOf): DatabaseSchema<TermRecord, TermKey> {
  return createSchema<TermRecord, TermKey>(termProperties(text));
}

/** `termsSchema` in a component, in the page's language. */
export function useTermsSchema(): DatabaseSchema<TermRecord, TermKey> {
  const text = useText();
  return useMemo(() => termsSchema(text), [text]);
}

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

const TERM_VIEW_TYPES: readonly TermViewType[] = ['gallery', 'table', 'list', 'network'];

/** The names a new term view gets, per language: one set per `text` (a component's `useText()`). */
type TermViewNames = { types: Record<TermViewType, string>; buckets: string };
const TERM_VIEW_NAMES = new WeakMap<TextOf, TermViewNames>();
function termViewNames(text: TextOf): TermViewNames {
  let names = TERM_VIEW_NAMES.get(text);
  if (!names) {
    names = { types: viewTypeLabels(text, TERM_VIEW_TYPES), buckets: text(msg('ontology.model.bucketsView')) };
    TERM_VIEW_NAMES.set(text, names);
  }
  return names;
}

/** One cache of views per language (`text`) and kind: the same object while the page is open. */
function cachedViews(
  cache: WeakMap<TextOf, Map<TermsKind, DatabaseViewsOptions<TermKey, TermViewType>>>,
  text: TextOf,
  kind: TermsKind,
  build: (names: TermViewNames) => DatabaseViewsOptions<TermKey, TermViewType>,
): DatabaseViewsOptions<TermKey, TermViewType> {
  let byKind = cache.get(text);
  if (!byKind) {
    byKind = new Map();
    cache.set(text, byKind);
  }
  let options = byKind.get(kind);
  if (!options) {
    options = build(termViewNames(text));
    byKind.set(kind, options);
  }
  return options;
}

/** A set saved before BFO 7 Buckets was a view (version 1) gains one, once. */
function upgradeTermViews(
  views: ViewConfig<TermKey, TermViewType>[],
  from: number,
  options: DatabaseViewsOptions<TermKey, TermViewType>,
  bucketsName: string,
): (ViewConfig<TermKey, TermViewType> | Omit<ViewConfig<TermKey, TermViewType>, 'id'>)[] {
  if (from >= 2 || views.some((view) => view.type === 'network')) return views;
  return [...views, options.createView('network', bucketsName)];
}

const TERM_VIEWS = new WeakMap<TextOf, Map<TermsKind, DatabaseViewsOptions<TermKey, TermViewType>>>();

/** A type's views, saved apart from the other types' (each keeps its sort, filters and columns). */
export function termViewsFor(kind: TermsKind, text: TextOf): DatabaseViewsOptions<TermKey, TermViewType> {
  return cachedViews(TERM_VIEWS, text, kind, (names) => {
  const options: DatabaseViewsOptions<TermKey, TermViewType> = {
    storagePrefix: `nexus.ontology.terms.${kind}.views.v1`,
    version: 2,
    upgrade: (views, from) => upgradeTermViews(views, from, options, names.buckets),
    viewTypeLabels: names.types,
    propertyKeys: TERM_KEYS,
    titleKey: 'name',
    // The Gallery keeps the type tiles: their kind shows on each. Network draws the classes.
    createView: (type, name) => ({
      name, type, visible: type === 'gallery' || type === 'network' ? [] : [...TERM_COLUMNS[kind]], filters: [], sort: null, groupBy: null,
    }),
    defaultViews: () => [
      options.createView('gallery', names.types.gallery),
      options.createView('table', names.types.table),
      options.createView('network', names.buckets),
    ],
  };
  return options;
  });
}

const TERM_NETWORK_VIEWS = new WeakMap<TextOf, Map<TermsKind, DatabaseViewsOptions<TermKey, TermViewType>>>();

/** Named 7 buckets views for the Network tab. Each view keeps the properties it draws. */
export function termNetworkViewsFor(kind: TermsKind, text: TextOf): DatabaseViewsOptions<TermKey, TermViewType> {
  return cachedViews(TERM_NETWORK_VIEWS, text, kind, (names) => {
  const options: DatabaseViewsOptions<TermKey, TermViewType> = {
    storagePrefix: `nexus.ontology.terms.${kind}.network.views.v1`,
    version: 1,
    viewTypeLabels: names.types,
    propertyKeys: TERM_KEYS,
    titleKey: 'name',
    createView: (type, name) => ({
      name, type, visible: [], filters: [], sort: null, groupBy: null,
    }),
    defaultViews: () => [options.createView('network', names.buckets)],
  };
  return options;
  });
}

const TERM_CATALOG_VIEWS = new WeakMap<TextOf, Map<TermsKind, DatabaseViewsOptions<TermKey, TermViewType>>>();

/** Gallery and Table for the ontology Details tab, saved apart from the Network graph. */
export function termCatalogViewsFor(kind: TermsKind, text: TextOf): DatabaseViewsOptions<TermKey, TermViewType> {
  return cachedViews(TERM_CATALOG_VIEWS, text, kind, (names) => {
  const options: DatabaseViewsOptions<TermKey, TermViewType> = {
    storagePrefix: `nexus.ontology.terms.${kind}.catalog.views.v1`,
    version: 1,
    viewTypeLabels: names.types,
    propertyKeys: TERM_KEYS,
    titleKey: 'name',
    createView: (type, name) => ({
      name, type, visible: type === 'gallery' ? [] : [...TERM_COLUMNS[kind]], filters: [], sort: null, groupBy: null,
    }),
    defaultViews: () => [
      options.createView('gallery', names.types.gallery),
      options.createView('table', names.types.table),
    ],
  };
  return options;
  });
}

export function termGroups(records: TermRecord[], view: ViewConfig<TermKey, TermViewType>, search: string, schema: DatabaseSchema<TermRecord, TermKey>) {
  const { applyFilters, applySearch, applySort, groupRecords } = schema;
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
