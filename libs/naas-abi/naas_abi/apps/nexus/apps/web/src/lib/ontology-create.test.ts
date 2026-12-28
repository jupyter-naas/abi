import { msg } from '@/i18n/message';
import { describe, expect, it } from 'vitest';
import {
  ONTOLOGY_ACCESS_LEVELS,
  createErrorOf,
  ontologyNameError,
  suggestOntologyName,
  termLocalName,
  termMenuState,
} from './ontology-create';

describe('suggestOntologyName', () => {
  it('turns the label into PascalCase, as the server names the IRI', () => {
    expect(suggestOntologyName('sales pipeline')).toBe('SalesPipeline');
    expect(suggestOntologyName('  Customer-relations 2026 ')).toBe('CustomerRelations2026');
    expect(suggestOntologyName('Données été')).toBe('DonneesEte');
    expect(suggestOntologyName('iPhone apps')).toBe('IPhoneApps');
  });

  it('drops leading digits and gives nothing for a label with no letter', () => {
    expect(suggestOntologyName('2026 forecasts')).toBe('Forecasts');
    expect(suggestOntologyName('!!! ---')).toBe('');
  });
});

describe('ontologyNameError', () => {
  it('accepts a PascalCase name', () => {
    expect(ontologyNameError('SalesPipeline')).toBeNull();
    expect(ontologyNameError('Sales2026')).toBeNull();
  });

  it('refuses an empty name, one not starting with a letter, other characters, and Graph', () => {
    expect(ontologyNameError('  ')).toEqual(msg('ontology.create.nameRequired'));
    expect(ontologyNameError('2026Sales')).toEqual(msg('ontology.create.nameStartsWithLetter'));
    expect(ontologyNameError('Sales pipeline')).toEqual(msg('ontology.create.namePascalCase'));
    expect(ontologyNameError('Graph')).toEqual(msg('ontology.create.nameReserved', { name: 'Graph' }));
    expect(ontologyNameError('graph')).toEqual(msg('ontology.create.nameReserved', { name: 'graph' }));
  });
});

describe('createErrorOf', () => {
  it('says a taken or invalid name on the name', () => {
    expect(createErrorOf(409, 'An ontology named Sales exists already')).toEqual({
      field: 'name',
      message: 'An ontology named Sales exists already',
    });
    expect(createErrorOf(400, undefined).field).toBe('name');
  });

  it('says a refused or invalid target under Access', () => {
    expect(createErrorOf(403, 'You do not administer ws-2').field).toBe('access');
    expect(createErrorOf(422, 'An ontology is given to read').field).toBe('access');
  });

  it('says a refusal with no target, and anything else, on the form', () => {
    expect(createErrorOf(403, undefined, false)).toEqual({
      field: 'form',
      message: msg('ontology.create.mayNotCreate'),
    });
    expect(createErrorOf(500, undefined)).toEqual({
      field: 'form',
      message: msg('ontology.create.failedStatus', { status: 500 }),
    });
  });

  it('gives other workspaces and the organization read only', () => {
    expect(ONTOLOGY_ACCESS_LEVELS).toEqual({ workspace: ['read'], organization: ['read'] });
  });
});

describe('termMenuState', () => {
  const created = { source: 'workspace', editable: true, iri: 'http://ontology.naas.ai/Sales' };

  it('enables New Class and New Object Property for a created ontology the caller edits', () => {
    expect(termMenuState('http://ontology.naas.ai/Sales', created)).toEqual({ enabled: true, note: null });
  });

  it('keeps them disabled for a module ontology, a read-only one, and no open ontology', () => {
    expect(termMenuState('/srv/modules/ReportsOntology.ttl', { source: 'module' }).enabled).toBe(false);
    expect(termMenuState('/srv/modules/ReportsOntology.ttl', { source: 'module' }).note).toEqual(msg('ontology.create.menuModuleReadOnly'));
    expect(termMenuState('http://ontology.naas.ai/Sales', { ...created, editable: false }).note).toEqual(msg('ontology.create.menuReadOnlyHere'));
    expect(termMenuState(null, undefined).enabled).toBe(false);
    expect(termMenuState('http://ontology.naas.ai/Sales', undefined).enabled).toBe(false);
  });
});

describe('termLocalName', () => {
  it('names a class in PascalCase and a property in camelCase', () => {
    expect(termLocalName('deal stage', 'class')).toBe('DealStage');
    expect(termLocalName('has stage', 'property')).toBe('hasStage');
    expect(termLocalName('42', 'class')).toBe('');
  });
});
