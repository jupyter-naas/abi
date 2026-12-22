/**
 * The Ontology page's databases, rendered: the ontologies' Gallery keeps today's tiles grouped
 * by module, and the Terms tab's table shows the columns of the type the sidebar picked.
 */
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import { createElement } from 'react';
import { renderWithIntl as renderToStaticMarkup } from '@/i18n/testing';
import { buildOntologyDashboard } from '@/lib/ontology-dashboard';
import type { DictionaryTerm } from '@/lib/ontology-dictionary-tree';
import { ontologyRecords, termRecords } from '@/lib/ontology-page';
import { OntologiesDatabase, OntologyFilterStrip } from './ontologies-database';
import { OntologyTermsDatabase } from './ontology-terms-database';

const people = { path: '/m/people/PeopleOntology.ttl', name: 'People', moduleName: 'people' };
const places = { path: '/m/places/PlacesOntology.ttl', name: 'Places', moduleName: 'places' };
const livesIn: DictionaryTerm = {
  id: 'https://example.org/livesIn', name: 'lives in', type: 'relationship', sources: [people],
  domain: [{ id: 'https://example.org/Person', name: 'Person' }], range: [{ id: 'https://example.org/Place', name: 'Place' }],
};
const person: DictionaryTerm = { id: 'https://example.org/Person', name: 'Person', type: 'entity', sources: [people] };

describe('the ontologies database', () => {
  const records = ontologyRecords(buildOntologyDashboard([people, places], [person, livesIn]), [person, livesIn], []);
  const html = renderToStaticMarkup(createElement(OntologiesDatabase, {
    workspaceId: null, records, total: 2, onOpen: () => {},
  }));

  it('opens on the Gallery: logo, title, description, classes and properties', () => {
    expect(html).toContain('class="data-card');
    expect(html).toContain(`data-ontology="${people.path}"`);
    expect(html).toContain(`aria-label="Open ${people.name}"`);
    expect(html).toContain('ontology-card-description');
    expect(html).toContain('>Classes<');
    expect(html).toContain('>Properties<');
    expect(html).not.toContain('>Individuals<');
    expect(html).not.toContain('>Types<');
    expect(html).not.toContain('>Coverage<');
    expect(html).not.toContain('>Board<');
    expect(html).not.toContain('>BFO<');
    expect(html).not.toContain('>CCO<');
    expect(html).not.toContain('Applied filters');
    expect(html).toContain('2 ontologies');
  });

  it('puts BFO and CCO beside the views when those modules are listed', () => {
    const bfo = { path: '/m/bfo/bfo-core.ttl', name: 'BFO', moduleName: 'bfo' };
    const cco = { path: '/m/cco/AgentOntology.ttl', name: 'Agent Ontology', moduleName: 'cco' };
    const html = renderToStaticMarkup(createElement(OntologiesDatabase, {
      workspaceId: null, total: 2, onOpen: () => {},
      records: ontologyRecords(buildOntologyDashboard([bfo, cco], []), [], []),
    }));
    expect(html).toContain('aria-label="Filter by module"');
    expect(html).toContain('ontology-quick-filter');
    expect(html).toContain('>BFO<');
    expect(html).toContain('>CCO<');
    const css = readFileSync(join(dirname(fileURLToPath(import.meta.url)), 'ontology-page.css'), 'utf8');
    const quick = css.slice(css.indexOf('.ontology-quick-filter {'), css.indexOf('.ontology-overview-kpis'));
    expect(quick).toContain('border:0');
    expect(quick).toContain('color:var(--workspace-accent,var(--color-primary))');
    expect(quick).toContain('background-color:var(--workspace-accent,var(--color-primary))');
    expect(quick).toContain('color:#fff');
  });

  it('shows an applied filter under the bar, with a way to clear it', () => {
    const html = renderToStaticMarkup(createElement(OntologyFilterStrip, {
      filters: [{ id: 'quick-module', property: 'module', operator: 'is', value: 'cco' }],
      onRemove: () => {}, onClear: () => {},
    }));
    expect(html).toContain('Applied filters');
    expect(html).toContain('Module is CCO');
    expect(html).toContain('aria-label="Clear Module is CCO"');
    expect(html).toContain('>Clear<');
    expect(renderToStaticMarkup(createElement(OntologyFilterStrip, { filters: [], onRemove: () => {}, onClear: () => {} }))).toBe('');
  });

  it('paints each gallery icon with the workspace colour, not the platform green', () => {
    expect(html).toContain('class="data-card-icon"');
    expect(html).toContain('ontology-card-icon');
    const css = readFileSync(join(dirname(fileURLToPath(import.meta.url)), 'ontology-page.css'), 'utf8');
    const tile = css.slice(css.indexOf('.ontology-page-database .data-card-icon'), css.indexOf('.ontology-page-database .data-card:hover'));
    expect(tile).toContain('color:var(--workspace-accent,var(--color-primary))');
    expect(tile).toContain('background-color:color-mix(in srgb,var(--workspace-accent,var(--color-primary)) 10%,transparent)');
    expect(css).toContain('.ontology-page-database .database-gallery { grid-auto-rows:1fr; }');
    expect(css).toContain('-webkit-line-clamp:3');
  });

  it('says when nothing matches the sidebar\'s filters', () => {
    const empty = renderToStaticMarkup(createElement(OntologiesDatabase, {
      workspaceId: null, records: [], total: 2, onOpen: () => {},
    }));
    expect(empty).toContain('No ontology matches this view');
  });
});

describe('the terms database', () => {
  it('lists the picked type, as tiles in the Gallery', () => {
    const html = renderToStaticMarkup(createElement(OntologyTermsDatabase, {
      workspaceId: null, kind: 'relationship', emptyLabel: 'none', onOpen: () => {},
      records: termRecords({ kind: 'relationship', kinds: ['relationship'] }, [person, livesIn], []),
    }));
    expect(html).toContain('data-term="relationship:https://example.org/livesIn"');
    expect(html).not.toContain('data-term="entity:');
    expect(html).toContain('Object Property');
    expect(html).toContain('1 type');
  });
});
