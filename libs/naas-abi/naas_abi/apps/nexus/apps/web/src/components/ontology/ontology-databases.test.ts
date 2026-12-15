/**
 * The Ontology page's databases, rendered: the ontologies' Gallery keeps today's tiles grouped
 * by module, and the Types tab's table shows the columns of the type the sidebar picked.
 */
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { buildOntologyDashboard } from '@/lib/ontology-dashboard';
import type { DictionaryTerm } from '@/lib/ontology-dictionary-tree';
import { ontologyRecords, termRecords } from '@/lib/ontology-page';
import { OntologiesDatabase } from './ontologies-database';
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
    workspaceId: null, records, total: 2, countLabel: (r) => `${r.types} types`, onOpen: () => {},
  }));

  it('opens on the Gallery: one data card per ontology', () => {
    expect(html).toContain('class="data-card');
    expect(html).toContain(`data-ontology="${people.path}"`);
    expect(html).toContain(`aria-label="Open ${people.name}"`);
    expect(html).toContain('2 types');
    expect(html).toContain('2 ontologies');
  });

  it('paints each gallery icon with the workspace colour, not the platform green', () => {
    expect(html).toContain('class="data-card-icon"');
    expect(html).toContain('ontology-card-icon');
    const css = readFileSync(join(dirname(fileURLToPath(import.meta.url)), 'ontology-page.css'), 'utf8');
    const tile = css.slice(css.indexOf('.ontology-page-database .data-card-icon'), css.indexOf('.ontology-page-database .data-card:hover'));
    expect(tile).toContain('color:var(--workspace-accent,var(--color-primary))');
    expect(tile).toContain('background-color:color-mix(in srgb,var(--workspace-accent,var(--color-primary)) 10%,transparent)');
  });

  it('says when nothing matches the sidebar\'s filters', () => {
    const empty = renderToStaticMarkup(createElement(OntologiesDatabase, {
      workspaceId: null, records: [], total: 2, countLabel: () => '', onOpen: () => {},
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
