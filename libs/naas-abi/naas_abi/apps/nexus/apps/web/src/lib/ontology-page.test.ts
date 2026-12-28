import { describe, expect, it } from 'vitest';
import { sanitizeViews } from '@/components/database-view/use-database-views';
import { testText } from '@/i18n/testing';
import { buildOntologyDashboard, type OntologyDeclaration } from './ontology-dashboard';
import type { DictionaryTerm } from './ontology-dictionary-tree';
import {
  ontologiesSchema,
  ontologyViews,
  termsSchema,
  TERM_COLUMNS,
  importName,
  limitGroups,
  ontologiesBadge,
  ontologiesKpis,
  ontologyDetailTab,
  ontologyGroups,
  ontologyKpis,
  ontologyMetadataCoverage,
  ontologyMenuRoute,
  ontologyRecords,
  oldestComputedAt,
  appliedFilterLabel,
  appliedOntologyFilters,
  presentQuickModules,
  toggleQuickModule,
  ontologyDetailsEntryRoute,
  ontologyKindTermsRoute,
  ontologyTabRoute,
  termPageReturnLabel,
  termPageReturnRoute,
  termPageRoute,
  termGroups,
  termRecords,
  termViewsFor,
  termsKind,
} from './ontology-page';

/** The page's `useText()`, in English (French for the tests that say so). */
const text = testText();
const french = testText('fr');
const ONTOLOGY_VIEWS = ontologyViews(text);
const ONTOLOGIES_SCHEMA = ontologiesSchema(text);
const TERMS_SCHEMA = termsSchema(text);

const people = { path: '/m/people/PeopleOntology.ttl', name: 'People', moduleName: 'people' };
const places = { path: '/m/places/PlacesOntology.ttl', name: 'Places', moduleName: 'places' };
const extra = { path: '/m/people/ExtraOntology.ttl', name: 'Extra', moduleName: 'people' };

const person: DictionaryTerm = {
  id: 'https://example.org/Person', name: 'Person', type: 'entity', sources: [people],
  description: 'A human being.', parents: [{ id: 'http://purl.obolibrary.org/obo/BFO_0000040', name: 'material entity' }],
  bfoBucket: 'http://purl.obolibrary.org/obo/BFO_0000040',
  metadata: { label: [people.path], definition: [people.path], example: [] },
  relations: [{ property: { id: 'https://example.org/livesIn', name: 'lives in' }, target: { id: 'https://example.org/Place', name: 'Place' },
    kind: 'restriction', constraint: 'some', sources: [people] }],
};
const livesIn: DictionaryTerm = {
  id: 'https://example.org/livesIn', name: 'lives in', type: 'relationship', sources: [people],
  domain: [{ id: person.id, name: 'Person' }], range: [{ id: 'https://example.org/Place', name: 'Place' }],
  inverse: [{ id: 'https://example.org/hasResident', name: 'has resident' }],
  metadata: { label: [people.path], definition: [], example: [] },
};
const age: DictionaryTerm = {
  id: 'https://example.org/age', name: 'age', type: 'attribute', sources: [people],
  domain: [{ id: person.id, name: 'Person' }], range: [{ id: 'xsd:integer', name: 'integer' }],
  metadata: { label: [people.path], definition: [people.path], example: [people.path] },
};
const alice: DictionaryTerm = {
  id: 'https://example.org/alice', name: 'Alice', type: 'individual', sources: [people],
  parents: [{ id: person.id, name: 'Person' }], metadata: { label: [people.path], definition: [], example: [] },
};
const place: DictionaryTerm = {
  id: 'https://example.org/Place', name: 'Place', type: 'entity', sources: [places],
  metadata: { label: [places.path], definition: [], example: [] },
};
const TERMS = [person, livesIn, age, alice, place];
const ONTOLOGIES: OntologyDeclaration[] = [{
  id: 'https://example.org/people', name: 'People', type: 'ontology', sources: [people],
  metadata: { label: [people.path], definition: [people.path], example: [] },
}];

const tiles = () => buildOntologyDashboard([people, places, extra], TERMS);

describe('the ontologies database', () => {
  it('reads one record per ontology: module, source, types, coverage and imports', () => {
    const records = ontologyRecords(tiles(), TERMS, ONTOLOGIES, new Map([
      [people.path, { imports: ['https://example.org/places/PlacesOntology.ttl', 'http://purl.obolibrary.org/obo/bfo.owl'] }],
      [extra.path, { source: 'workspace' }],
    ]));
    const byName = Object.fromEntries(records.map((r) => [r.name, r]));
    // People: Person, lives in, age, Alice and its owl:Ontology declaration.
    expect(byName.People).toMatchObject({
      module: 'people', source: 'module', types: 5, classes: 1, properties: 2, individuals: 1,
      imports: ['PlacesOntology', 'bfo'],
    });
    // Labels 5/5, definitions 3/5, examples 1/5: the mean of the three.
    expect(byName.People.coverage).toBeCloseTo((1 + 0.6 + 0.2) / 3);
    expect(byName.Places).toMatchObject({ types: 1, imports: [] });
    expect(byName.Extra).toMatchObject({ source: 'workspace', types: 0, coverage: null });
    // The views name the source in the page's language.
    expect(ONTOLOGIES_SCHEMA.propertyText(byName.Extra, 'source')).toBe('Workspace');
    expect(ontologiesSchema(french).propertyText(byName.Extra, 'source')).toBe('Espace de travail');
  });

  it('takes types and coverage from the server when it counted them (#1737), with when', () => {
    const records = ontologyRecords(tiles(), TERMS, ONTOLOGIES, new Map([
      [people.path, { stats: { types: 42, coverage: 0.5, computedAt: '2026-12-02T11:00:00+00:00' } }],
    ]));
    const byName = Object.fromEntries(records.map((r) => [r.name, r]));
    expect(byName.People).toMatchObject({ types: 42, coverage: 0.5, computedAt: '2026-12-02T11:00:00+00:00' });
    // Not counted by the server yet: counted here, from the dictionary.
    expect(byName.Places).toMatchObject({ types: 1, computedAt: null });
  });

  it('dates the page by its oldest server count, none while one is counted here', () => {
    expect(oldestComputedAt([{ computedAt: '2026-12-02T11:00:00Z' }, { computedAt: '2026-12-02T10:00:00Z' }]))
      .toBe('2026-12-02T10:00:00Z');
    expect(oldestComputedAt([{ computedAt: '2026-12-02T11:00:00Z' }, { computedAt: null }])).toBeNull();
    expect(oldestComputedAt([])).toBeNull();
  });

  it('names an import by the last part of its IRI', () => {
    expect(importName('https://example.org/ontologies/Core.ttl')).toBe('Core');
    expect(importName('https://example.org/core#')).toBe('core');
    expect(importName('https://example.org/core/')).toBe('core');
  });

  it('starts on a Gallery, then a Table', () => {
    const views = ONTOLOGY_VIEWS.defaultViews();
    expect(views.map((v) => [v.type, v.name])).toEqual([['gallery', 'Gallery'], ['table', 'Table']]);
    expect(views[0].visible).toEqual(['classes', 'properties']);
    expect(views[0].groupBy).toBeNull();
    expect(views[1].visible).toEqual(['module', 'source', 'types', 'coverage', 'imports']);
    expect(ONTOLOGY_VIEWS.storagePrefix).toBe('nexus.ontology.ontologies.views.v4');
  });

  it('offers BFO and CCO as a one-click module filter when those modules are listed', () => {
    expect(presentQuickModules(['people', 'CCO', 'bfo', 'cco'])).toEqual([
      { key: 'bfo', value: 'bfo' },
      { key: 'cco', value: 'CCO' },
    ]);
    expect(presentQuickModules(['people'])).toEqual([]);
    const source = { id: 's', property: 'source' as const, operator: 'is' as const, value: 'Module' };
    const on = toggleQuickModule([source], 'bfo');
    expect(on).toEqual([source, { id: 'quick-module', property: 'module', operator: 'is', value: 'bfo' }]);
    expect(toggleQuickModule(on, 'CCO')).toEqual([source, { id: 'quick-module', property: 'module', operator: 'is', value: 'CCO' }]);
    expect(toggleQuickModule(on, 'bfo')).toEqual([source]);
  });

  it('names an applied filter and skips one still empty', () => {
    const moduleFilter = { id: 'quick-module', property: 'module' as const, operator: 'is' as const, value: 'bfo' };
    const draft = { id: 'd', property: 'source' as const, operator: 'is' as const, value: '  ' };
    expect(appliedFilterLabel(moduleFilter, ONTOLOGIES_SCHEMA, text)).toBe('Module is BFO');
    expect(appliedOntologyFilters([moduleFilter, draft])).toEqual([moduleFilter]);
    expect(appliedFilterLabel({ id: 'e', property: 'description', operator: 'is_empty', value: '' }, ONTOLOGIES_SCHEMA, text)).toBe('Description is empty');
  });

  it('uses an ontology comment when the file lists no description', () => {
    const commented: OntologyDeclaration = {
      id: 'https://example.org/agent', name: 'Agent Ontology', type: 'ontology',
      description: 'Agents and their roles.', sources: [people],
    };
    const [fromComment] = ontologyRecords(buildOntologyDashboard([people], []), [], [commented]);
    expect(fromComment.description).toBe('Agents and their roles.');
    const [stated] = ontologyRecords(buildOntologyDashboard([{ ...people, description: 'From dcterms' }], []), [], [commented]);
    expect(stated.description).toBe('From dcterms');
  });

  it('searches, filters and sorts the ontologies; types sort as numbers', () => {
    const records = ontologyRecords(tiles(), TERMS, ONTOLOGIES);
    const table = { id: 't', ...ONTOLOGY_VIEWS.createView('table', 'Table') };
    const names = (patch: Partial<typeof table>, search = '') =>
      ontologyGroups(records, { ...table, ...patch }, search, ONTOLOGIES_SCHEMA).flatMap((g) => g.records.map((r) => r.name));
    expect(names({})).toEqual(['Extra', 'People', 'Places']);
    expect(names({}, 'plac')).toEqual(['Places']);
    expect(names({ filters: [{ id: 'f', property: 'module', operator: 'is', value: 'people' }] })).toEqual(['Extra', 'People']);
    expect(names({ sort: { property: 'types', direction: 'desc' } })).toEqual(['People', 'Places', 'Extra']);
  });

  it('keeps a saved view on known properties only', () => {
    const [saved] = sanitizeViews(
      [{ id: '1', name: 'Table', type: 'table', visible: ['module', 'nope'], filters: [], sort: null, groupBy: 'module' }],
      ONTOLOGY_VIEWS,
    )!;
    expect(saved.visible).toEqual(['module']);
  });

  it('badges the ontologies shown', () => {
    expect(text(ontologiesBadge(0))).toBe('0 ontologies');
    expect(text(ontologiesBadge(1))).toBe('1 ontology');
    expect(text(ontologiesBadge(12))).toBe('12 ontologies');
    expect(french(ontologiesBadge(1))).toBe('1 ontologie');
  });

  it('breaks the properties of the ontologies listed down by kind and counts their restrictions', () => {
    const records = ontologyRecords(tiles(), TERMS, ONTOLOGIES).filter((record) => record.path === people.path);
    expect(ontologiesKpis(records, TERMS)).toMatchObject({
      ontologies: 1, classes: 1, objectProperties: 1, dataProperties: 1, annotationProperties: 0, properties: 2, restrictions: 1,
    });
    // Without the workspace's terms, no restriction is known.
    expect(ontologiesKpis(records).restrictions).toBe(0);
  });
});

describe('the ontology detail', () => {
  it('measures one ontology: types, coverage and the breakdown by kind', () => {
    const tile = tiles().find((t) => t.path === people.path)!;
    const kpis = ontologyKpis(tile, TERMS, ONTOLOGIES);
    expect(kpis.total).toBe(5);
    expect(kpis.metrics.map((m) => [m.key, m.present, m.missing])).toEqual([['label', 5, 0], ['definition', 3, 2], ['example', 1, 4]]);
    // Its own owl:Ontology is no row of the breakdown: one ontology is in view.
    expect(kpis.breakdown.map((b) => [b.type, b.count])).toEqual([
      ['entity', 1], ['relationship', 1], ['attribute', 1], ['annotation', 0], ['individual', 1], ['restriction', 1],
    ]);
    expect(kpis.figures.map((figure) => [text(figure.label), figure.count, figure.labelRatio, figure.definitionRatio, figure.exampleRatio])).toEqual([
      ['Classes', 1, 1, 1, 0],
      ['Object Properties', 1, 1, 0, 0],
      ['Data Properties', 1, 1, 1, 1],
      ['Annotation Properties', 0, null, null, null],
      ['Restrictions', 1, 0, 0, 0],
    ]);
    // Places' terms are not counted.
    const placesKpis = ontologyKpis(tiles().find((t) => t.path === places.path)!, TERMS, ONTOLOGIES);
    expect(placesKpis.total).toBe(1);
    expect(placesKpis.breakdown.find((b) => b.type === 'restriction')!.count).toBe(0);
  });

  it('builds metadata coverage cards: global average and per-kind shares', () => {
    const tile = tiles().find((t) => t.path === people.path)!;
    const kpis = ontologyKpis(tile, TERMS, ONTOLOGIES);
    const cards = ontologyMetadataCoverage(kpis.figures);
    expect(cards.map((card) => card.label)).toEqual(['RDFS:label', 'SKOS:definition', 'SKOS:example']);
    expect(cards.every((card) => text(card.definition).length > 20)).toBe(true);
    // Weighted over Class, properties and annotations only; restrictions are excluded.
    expect(cards.map((card) => card.average)).toEqual([1, 2 / 3, 1 / 3]);
    expect(cards[1].byKind.map((row) => [text(row.label), row.ratio])).toEqual([
      ['Classes', 1],
      ['Object Properties', 0],
      ['Data Properties', 1],
      ['Annotation Properties', null],
    ]);
  });

  it('reads its tab off the route: Overview, Network, Terms, Details or History', () => {
    const base = `browser=dictionary&dashboardFile=${encodeURIComponent(people.path)}`;
    expect(ontologyDetailTab(`${base}&view=overview`)).toBe('overview');
    expect(ontologyDetailTab(`${base}&view=hierarchy`)).toBe('overview');
    expect(ontologyDetailTab(`${base}&view=types`)).toBe('types');
    expect(ontologyDetailTab(`${base}&view=network`)).toBe('types');
    expect(ontologyDetailTab(`${base}&view=terms`)).toBe('terms');
    expect(ontologyDetailTab(`${base}&view=classes&term=x&termType=entity`)).toBe('types');
    expect(ontologyDetailTab(`${base}&view=term&term=x&termType=entity`)).toBe('overview');
    expect(ontologyDetailTab(`${base}&view=details`)).toBe('details');
    expect(ontologyDetailTab(`${base}&view=history`)).toBe('history');
    // A type view without a term (the sidebar's type picker) lists the types.
    expect(ontologyDetailTab(`${base}&view=classes`)).toBe('types');
  });

  it('opens a tab and keeps the open ontology', () => {
    const base = `browser=dictionary&dashboardFile=${encodeURIComponent(people.path)}&view=overview&termFilter=entity`;
    const details = ontologyTabRoute(`${base}&term=${encodeURIComponent(person.id)}&termType=entity&view=term`, 'details');
    expect(details.get('view')).toBe('details');
    expect(details.has('term')).toBe(false);
    // No term open: the ontology's own details.
    expect(ontologyTabRoute(base, 'details').get('view')).toBe('details');
    const ontologyDetails = ontologyDetailsEntryRoute(base, ONTOLOGIES[0].id);
    expect(ontologyDetails.get('view')).toBe('term');
    expect(ontologyDetails.get('term')).toBe(ONTOLOGIES[0].id);
    expect(ontologyDetails.get('termType')).toBe('ontology');
    expect(ontologyDetails.get('from')).toBe('overview');
    const types = ontologyTabRoute(details.toString(), 'types');
    expect(types.get('view')).toBe('types');
    expect(types.get('dashboardFile')).toBe(people.path);
    expect(types.getAll('termFilter')).toEqual(['entity']);
    expect(ontologyTabRoute(base, 'overview').get('view')).toBe('overview');
    const history = ontologyTabRoute(`${base}&term=${encodeURIComponent(person.id)}&termType=entity&view=term`, 'history');
    expect(history.get('view')).toBe('history');
    expect(history.has('term')).toBe(false);
    expect(history.get('dashboardFile')).toBe(people.path);
  });

  it('a KPI figure opens Terms filtered to its kind, even when that kind is already picked', () => {
    const base = `browser=dictionary&dashboardFile=${encodeURIComponent(people.path)}&view=overview&termFilter=all`;
    const classes = ontologyKindTermsRoute(base, 'entity');
    expect(classes.get('view')).toBe('terms');
    expect(classes.getAll('termFilter')).toEqual(['entity']);
    expect(classes.get('dashboardFile')).toBe(people.path);
    // Back on Overview, the same figure again: still Classes, not every kind.
    const again = ontologyKindTermsRoute(ontologyTabRoute(classes.toString(), 'overview').toString(), 'entity');
    expect(termsKind(again.toString())).toEqual({ kind: 'entity', kinds: ['entity'] });
    const restrictions = ontologyKindTermsRoute(classes.toString(), 'restriction');
    expect(termsKind(restrictions.toString()).kind).toBe('restriction');
    expect(termsKind(ontologyKindTermsRoute(restrictions.toString(), 'restriction').toString()).kind).toBe('restriction');
    expect(termsKind(ontologyKindTermsRoute(restrictions.toString(), 'relationship').toString())).toEqual({ kind: 'relationship', kinds: ['relationship'] });
  });

  it('View › Dashboard opens the Overview of the open ontology, else the ontologies', () => {
    const open = `browser=dictionary&dashboardFile=${encodeURIComponent(people.path)}&dictionaryFile=${encodeURIComponent(people.path)}&view=network`;
    const inside = ontologyMenuRoute(open, 'overview');
    expect(inside.get('view')).toBe('overview');
    expect(inside.get('dashboardFile')).toBe(people.path);
    const landing = ontologyMenuRoute('browser=dictionary&view=network', 'overview');
    expect(landing.get('view')).toBe('overview');
    expect(landing.has('dashboardFile')).toBe(false);
    expect(ontologyMenuRoute(open, 'network').has('dashboardFile')).toBe(false);
    expect(ontologyMenuRoute(open, 'network').get('view')).toBe('network');
    expect(ontologyMenuRoute(open, 'details').has('dashboardFile')).toBe(false);
    // Without an ontology open, Details is the dictionary's type view, as before.
    expect(ontologyMenuRoute('browser=dictionary&view=overview', 'details').get('view')).toBe('classes');
  });

  it('opens a term on its own URL and returns to the ontology tab it left', () => {
    const open = `browser=dictionary&dashboardFile=${encodeURIComponent(people.path)}&view=network`;
    const page = termPageRoute(open, person);
    expect(page.get('view')).toBe('term');
    expect(page.get('term')).toBe(person.id);
    expect(page.get('termType')).toBe('entity');
    expect(page.get('from')).toBe('network');
    expect(page.get('dashboardFile')).toBe(people.path);
    expect(text(termPageReturnLabel(page.toString()))).toBe('BFO 7 Buckets');
    const back = termPageReturnRoute(page.toString());
    expect(back.get('view')).toBe('network');
    expect(back.has('term')).toBe(false);
    expect(back.has('from')).toBe(false);
    const direct = termPageRoute('browser=dictionary&view=overview', person);
    expect(direct.get('view')).toBe('term');
    expect(direct.has('dashboardFile')).toBe(false);
    expect(text(termPageReturnLabel(direct.toString()))).toBe('All Ontologies');
  });
});

describe('the terms by type', () => {
  it('takes its type from the sidebar picker, or OWL Restriction from the breakdown', () => {
    expect(termsKind('view=overview')).toEqual({ kind: 'all', kinds: [] });
    expect(termsKind('view=overview&termFilter=all')).toEqual({ kind: 'all', kinds: [] });
    expect(termsKind('view=overview&termFilter=relationship')).toEqual({ kind: 'relationship', kinds: ['relationship'] });
    // Several picked: every type's columns, the rows of the picked types only.
    expect(termsKind('view=overview&termFilter=entity&termFilter=attribute')).toEqual({ kind: 'all', kinds: ['entity', 'attribute'] });
    expect(termsKind('view=overview&dashboardType=restriction')).toEqual({ kind: 'restriction', kinds: [] });
  });

  it('lists the terms of the picked types, restrictions as subject, property, constraint and target', () => {
    const fileTerms = [person, livesIn, age, alice];
    expect(termRecords({ kind: 'all', kinds: [] }, fileTerms, []).map((r) => r.name)).toEqual(['Person', 'lives in', 'age', 'Alice']);
    expect(termRecords({ kind: 'all', kinds: ['entity', 'individual'] }, fileTerms, []).map((r) => r.name)).toEqual(['Person', 'Alice']);
    const [cls] = termRecords({ kind: 'entity', kinds: ['entity'] }, fileTerms, []);
    expect(TERMS_SCHEMA.propertyText(cls, 'type')).toBe('Class');
    expect(cls).toMatchObject({ name: 'Person', definition: 'A human being.', parents: ['material entity'], bucket: 'Material Entity' });
    const [property] = termRecords({ kind: 'relationship', kinds: ['relationship'] }, fileTerms, []);
    expect(property).toMatchObject({ domain: ['Person'], range: ['Place'], inverse: ['has resident'] });
    const [restriction] = termRecords({ kind: 'restriction', kinds: [] }, fileTerms, [
      { key: 'k', subject: person, property: { id: livesIn.id, name: 'lives in' }, target: { id: place.id, name: 'Place' }, constraint: 'some', sources: [people] },
    ]);
    expect(restriction).toMatchObject({ name: 'Person', property: 'lives in', constraint: 'some', target: 'Place', term: person });
  });

  it('shows the columns of the type', () => {
    expect(TERM_COLUMNS.all).toEqual(['type', 'definition', 'iri']);
    expect(TERM_COLUMNS.entity).toEqual(['subClassOf', 'bucket', 'definition']);
    expect(TERM_COLUMNS.relationship).toEqual(['domain', 'range', 'inverse', 'definition']);
    expect(TERM_COLUMNS.attribute).toEqual(['domain', 'range', 'definition']);
    expect(TERM_COLUMNS.individual).toEqual(['instanceOf', 'definition']);
    expect(TERM_COLUMNS.restriction).toEqual(['property', 'constraint', 'target']);
    const table = termViewsFor('relationship', text).defaultViews().find((v) => v.type === 'table')!;
    expect(table.visible).toEqual(TERM_COLUMNS.relationship);
  });

  it('saves each type\'s views apart, and gives the same options for a type every time', () => {
    expect(termViewsFor('entity', text).storagePrefix).not.toBe(termViewsFor('relationship', text).storagePrefix);
    expect(termViewsFor('entity', text)).toBe(termViewsFor('entity', text));
    expect(termViewsFor('entity', text).defaultViews().map((v) => [v.type, v.name])).toEqual([
      ['gallery', 'Gallery'],
      ['table', 'Table'],
      ['network', 'BFO 7 Buckets'],
    ]);
  });

  it('searches and sorts the terms', () => {
    const records = termRecords({ kind: 'all', kinds: [] }, [person, livesIn, age, alice], []);
    const view = { id: 'v', ...termViewsFor('all', text).createView('table', 'Table') };
    const names = (patch: Partial<typeof view>, search = '') => termGroups(records, { ...view, ...patch }, search, TERMS_SCHEMA).flatMap((g) => g.records.map((r) => r.name));
    expect(names({})).toEqual(['age', 'Alice', 'lives in', 'Person']);
    expect(names({}, 'human')).toEqual(['Person']);
    expect(names({ filters: [{ id: 'f', property: 'type', operator: 'is', value: 'Data Property' }] })).toEqual(['age']);
  });
});

describe('a long list', () => {
  it('shows the first rows across the groups', () => {
    const groups = [{ key: 'a', label: 'a', records: [1, 2, 3] }, { key: 'b', label: 'b', records: [4, 5] }, { key: 'c', label: 'c', records: [6] }];
    expect(limitGroups(groups, 4).map((g) => g.records)).toEqual([[1, 2, 3], [4]]);
    expect(limitGroups(groups, 10).map((g) => g.records)).toEqual([[1, 2, 3], [4, 5], [6]]);
  });
});
