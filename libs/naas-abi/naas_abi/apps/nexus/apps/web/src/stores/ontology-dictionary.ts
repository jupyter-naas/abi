'use client';

import { create } from 'zustand';
import { authFetch } from '@/stores/auth';
import { getApiUrl } from '@/lib/config';
import type { DictionaryLink, DictionaryTerm } from '@/lib/ontology-dictionary-tree';
import type { OntologyDeclaration } from '@/lib/ontology-dashboard';
import { msg, translate, type MessageValues } from '@/i18n/message';

/**
 * The store's failures, in the page's language: the shell's sidebar, the Ontology and Search pages
 * show `error` and a refresh's message as text, so they are written when they happen.
 */
const failure = (key: 'refreshFailed' | 'loadFailedStatus' | 'invalidResponse' | 'metadataUnavailable' | 'loadFailed', values?: MessageValues) =>
  translate(msg(`shell.sidebar.ontology.dictionaryStore.${key}`, values));

type DictionaryState = {
  workspaceId: string | null;
  terms: DictionaryTerm[];
  ontologies: OntologyDeclaration[];
  loading: boolean;
  error: string | null;
  fileCount: number;
  loadedFileCount: number;
  errors: Array<{ path: string; name: string; message: string }>;
  revision: number;
  load: (workspaceId: string, revision?: number, force?: boolean) => Promise<void>;
  /** Clear the server's cached BFO bucket of ``iri``, resolve it again, and apply the result. */
  refreshBfoBucket: (workspaceId: string, iri: string) => Promise<string | null>;
};

/** Apply a re-resolved bucket to the term and to every link that points at it. */
export function withBfoBucket(terms: DictionaryTerm[], iri: string, bucket: string | null): DictionaryTerm[] {
  const link = <T extends DictionaryLink>(item: T): T => item.id === iri ? { ...item, bfoBucket: bucket } : item;
  const links = (items?: DictionaryLink[]) => items?.map(link);
  return terms.map(term => ({
    ...term,
    ...(term.id === iri && term.type === 'entity' ? { bfoBucket: bucket } : {}),
    parents: links(term.parents), equivalents: links(term.equivalents),
    domain: links(term.domain), range: links(term.range),
    relations: term.relations?.map(relation => ({ ...relation, target: link(relation.target as DictionaryLink) })),
  }));
}

let generation = 0;
export const useOntologyDictionaryStore = create<DictionaryState>((set, get) => ({
  workspaceId: null, terms: [], ontologies: [], loading: false, error: null,
  fileCount: 0, loadedFileCount: 0, errors: [], revision: -1,
  refreshBfoBucket: async (workspaceId, iri) => {
    const query = new URLSearchParams({ workspace_id: workspaceId });
    const response = await authFetch(`${getApiUrl()}/api/ontology/bfo-bucket/refresh?${query}`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ iri }),
    });
    if (!response.ok) throw new Error(failure('refreshFailed', { status: response.status }));
    const bucket: string | null = (await response.json()).bfoBucket ?? null;
    if (get().workspaceId === workspaceId) set({ terms: withBfoBucket(get().terms, iri, bucket) });
    return bucket;
  },
  load: async (workspaceId, revision = 0, force = false) => {
    const previous = get();
    // A hot update can retain a dictionary loaded before ledger metadata existed.
    const currentProjection = Array.isArray(previous.ontologies) && previous.terms.every(term => term.metadata && (term.type !== 'entity' || 'processLedger' in term));
    if (!force && currentProjection && previous.workspaceId === workspaceId && previous.revision === revision) return;
    // After an edit made here (the revision moved on) or a forced reload, the server builds it again.
    const fresh = force || (previous.workspaceId === workspaceId && previous.revision !== -1 && previous.revision !== revision);
    const request = ++generation;
    set({ workspaceId, revision, terms: [], ontologies: [], loading: true, error: null, errors: [], fileCount: 0, loadedFileCount: 0 });
    try {
      const query = new URLSearchParams({ workspace_id: workspaceId, ...(fresh ? { fresh: 'true' } : {}) });
      const response = await authFetch(`${getApiUrl()}/api/ontology/dictionary?${query}`);
      if (!response.ok) throw new Error(failure('loadFailedStatus', { status: response.status }));
      const data = await response.json();
      if (!Array.isArray(data.items)) throw new Error(failure('invalidResponse'));
      if (!Array.isArray(data.ontologies) || data.items.some((term: DictionaryTerm) => !term.metadata)) throw new Error(failure('metadataUnavailable'));
      if (request === generation) set({ terms: data.items, ontologies: data.ontologies, fileCount: data.file_count,
        loadedFileCount: data.loaded_file_count, errors: data.errors || [], loading: false });
    } catch (err) {
      if (request === generation) set({ loading: false, error: err instanceof Error ? err.message : failure('loadFailed') });
    }
  },
}));
