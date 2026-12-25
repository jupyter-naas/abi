import { beforeEach, describe, expect, it, vi } from 'vitest';

const authFetch = vi.hoisted(() => vi.fn());
vi.mock('@/stores/auth', () => ({ authFetch, LONG_READ_TIMEOUT_MS: 1 }));
vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.test' }));
vi.mock('@/stores/workspace', () => ({ useWorkspaceStore: { getState: () => ({ currentWorkspaceId: 'ws-1' }) } }));

import { addTerm, deleteTerm, forgetVersion, knownVersion, updateOntology, updateTerm } from './ontology-edit';
import { listVersions, openedVersion, propertyName, restoreVersion, versionSummary } from './ontology-history';

const ONTOLOGY = 'https://example.org/zoo';
const json = (status: number, body: unknown) => ({ ok: status < 400, status, json: async () => body }) as Response;
const page = (latest: number | null) => ({ items: [], total: latest ?? 0, latest, next_before: null });

describe('what a version did', () => {
  it('says it in a sentence', () => {
    expect(versionSummary({ action: 'updated', subject_label: 'Cat', restored_from: null })).toEqual({
      key: 'ontology.history.actions.updated',
      values: { name: 'Cat' },
    });
    expect(versionSummary({ action: 'restored', subject_label: '', restored_from: 3 })).toEqual({
      key: 'ontology.history.actions.restored',
      values: { number: 3 },
    });
    // An action the page does not know reads as a change.
    expect(versionSummary({ action: 'merged', subject_label: 'Zoo', restored_from: null }).key).toBe('ontology.history.actions.updated');
  });

  it('names a changed predicate: a word for the well-known ones, else its local name', () => {
    expect(propertyName('http://www.w3.org/2000/01/rdf-schema#subClassOf')).toEqual({ key: 'ontology.history.properties.parents' });
    expect(propertyName('https://example.org/zoo/hasKeeper')).toBe('hasKeeper');
  });
});

describe('a change names the version it was made on', () => {
  beforeEach(() => {
    authFetch.mockReset();
    forgetVersion(ONTOLOGY);
  });

  it('names none before the page read the history', async () => {
    authFetch.mockResolvedValue(json(200, { changed: true, version: 5 }));
    await updateTerm(ONTOLOGY, `${ONTOLOGY}/Cat`, { label: 'Cat' });
    expect(JSON.parse(authFetch.mock.calls[0][1].body).base_version).toBeNull();
    // The answer's version is the next change's base.
    expect(knownVersion(ONTOLOGY)).toBe(5);
  });

  it('names the latest read as the page opened, and the one each change answered', async () => {
    authFetch.mockResolvedValueOnce(json(200, page(4)));
    await openedVersion(ONTOLOGY);
    expect(authFetch.mock.calls[0][0]).toBe(`https://api.test/api/ontology/versions?ontology=${encodeURIComponent(ONTOLOGY)}&limit=1&workspace_id=ws-1`);
    authFetch.mockResolvedValueOnce(json(200, { label: 'Zoo', changed: true, version: 5 }));
    await updateOntology(ONTOLOGY, { label: 'Zoo' });
    expect(JSON.parse(authFetch.mock.calls[1][1].body).base_version).toBe(4);
    authFetch.mockResolvedValueOnce(json(200, { references: [], version: 6 }));
    await deleteTerm(ONTOLOGY, `${ONTOLOGY}/Cat`);
    expect(new URL(authFetch.mock.calls[2][0]).searchParams.get('base_version')).toBe('5');
    expect(knownVersion(ONTOLOGY)).toBe(6);
  });

  it('remembers nothing from a later listing: the page still shows what it opened', async () => {
    authFetch.mockResolvedValueOnce(json(200, page(4)));
    await openedVersion(ONTOLOGY);
    authFetch.mockResolvedValueOnce(json(200, page(7)));
    await listVersions(ONTOLOGY);
    expect(knownVersion(ONTOLOGY)).toBe(4);
  });

  it('adds a term from the version read, and names the one it made next', async () => {
    authFetch.mockResolvedValueOnce(json(200, page(4)));
    await openedVersion(ONTOLOGY);
    authFetch.mockResolvedValueOnce(json(200, { id: `${ONTOLOGY}/Bird`, version: 5 }));
    await addTerm(ONTOLOGY, 'class', 'Bird', null);
    expect(authFetch.mock.calls[1][0]).toBe('https://api.test/api/ontology/entity?workspace_id=ws-1');
    expect(JSON.parse(authFetch.mock.calls[1][1].body)).toEqual({ ontology: ONTOLOGY, name: 'Bird', description: null, base_version: 4 });
    expect(knownVersion(ONTOLOGY)).toBe(5);
    authFetch.mockResolvedValueOnce(json(500, {}));
    await expect(addTerm(ONTOLOGY, 'property', 'eats', null)).rejects.toMatchObject({
      text: { key: 'ontology.newTermDialog.failedStatus', values: { kind: 'property', status: 500 } },
    });
  });

  it('forgets a stale version when the save is refused, and says why', async () => {
    authFetch.mockResolvedValueOnce(json(200, page(4)));
    await openedVersion(ONTOLOGY);
    authFetch.mockResolvedValueOnce(json(409, { detail: 'Zoo changed since you opened it' }));
    await expect(restoreVersion(ONTOLOGY, 'v2')).rejects.toThrow('changed since you opened it');
    expect(JSON.parse(authFetch.mock.calls[1][1].body)).toEqual({ base_version: 4 });
    expect(knownVersion(ONTOLOGY)).toBeUndefined();
  });
});
