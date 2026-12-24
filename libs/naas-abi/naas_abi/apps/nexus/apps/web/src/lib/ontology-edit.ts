/**
 * Maintaining the ontologies of a workspace (#2199): an ontology file imported and saved,
 * a term changed or deleted, an ontology renamed or deleted. What the pages decide without
 * the server (which ontology a term is changed in, what a form changed), and the calls.
 *
 * Only an ontology made or imported in this workspace changes here (`editable` in the
 * list): a module's, or one given to the workspace to read, is read-only.
 *
 * Each change names the version it was made from (`base_version`, #2200): the server
 * refuses it (409) when someone saved in between, so nobody overwrites a change they have
 * not seen. The page remembers the latest version it read; each change answers the next.
 */
import { msg, UserError, type MessageKey } from '@/i18n/message';
import { getApiUrl } from '@/lib/config';
import { ontologyApiQuery } from '@/lib/ontology-query';
import { authFetch } from '@/stores/auth';
import type { DictionaryTerm } from './ontology-dictionary-tree';
import type { OntologyFileMeta } from './ontology-page';

const known = new Map<string, number>();

/** The latest version of `ontology` the page read, or the one a change answered. */
export function rememberVersion(ontology: string, version: number | null | undefined): void {
  if (typeof version === 'number') known.set(ontology, version);
  else known.delete(ontology);
}

/** What a change to `ontology` names as its `base_version`; undefined: none known. */
export function knownVersion(ontology: string): number | undefined {
  return known.get(ontology);
}

/** After a change refused, or the ontology deleted: the next change names none. */
export function forgetVersion(ontology: string): void {
  known.delete(ontology);
}

/** A change's answer: the version it made remembered; a refusal forgets the stale one. */
export async function versioned<T extends { version?: number | null }>(
  ontology: string,
  res: Response,
  fallback: MessageKey,
  values: Record<string, string | number> = {},
): Promise<T> {
  if (!res.ok) {
    if (res.status === 409) forgetVersion(ontology);
    throw await apiFailure(res, fallback, values);
  }
  const body = (await res.json()) as T;
  rememberVersion(ontology, body.version);
  return body;
}

/** The kinds of term with a domain and a range. */
const PROPERTY_KINDS: ReadonlyArray<DictionaryTerm['type']> = ['relationship', 'attribute', 'annotation'];

export const isPropertyTerm = (type: DictionaryTerm['type']) => PROPERTY_KINDS.includes(type);

/** The ontology a term is changed in: the first of its sources the caller may change here
 *  (made or imported in this workspace), else null (read-only). */
export function editableSource(
  term: Pick<DictionaryTerm, 'sources'>,
  meta: ReadonlyMap<string, Pick<OntologyFileMeta, 'editable'>> | undefined,
): string | null {
  return term.sources?.find((source) => meta?.get(source.path)?.editable)?.path ?? null;
}

/** An IRI typed into a link field (`scheme:rest`, no space), else null. */
export function typedIri(value: string): string | null {
  const trimmed = value.trim();
  return /^[A-Za-z][A-Za-z0-9+.-]*:\S+$/.test(trimmed) ? trimmed : null;
}

/** A term as its form edits it: its label, definition, and named parents, domain and range. */
export type TermDraft = { label: string; definition: string; parents: string[]; domain: string[]; range: string[] };

const ids = (links: DictionaryTerm['parents']) => (links || []).map((link) => link.id);

export function termDraft(term: Pick<DictionaryTerm, 'name' | 'description' | 'parents' | 'domain' | 'range'> & { description?: string | null }): TermDraft {
  return {
    label: term.name,
    definition: term.description || '',
    parents: ids(term.parents),
    domain: ids(term.domain),
    range: ids(term.range),
  };
}

/** What `PATCH /api/ontology/terms` takes besides the ontology and the term. */
export type TermChanges = Partial<{ label: string; definition: string; parents: string[]; domain: string[]; range: string[] }>;

const sameSet = (a: string[], b: string[]) => a.length === b.length && a.every((value) => b.includes(value));

/** What the form changed, as the API takes it; null when nothing did. An individual's
 *  classes are not changed here, and only a property has a domain and a range. */
export function termChanges(before: TermDraft, after: TermDraft, type: DictionaryTerm['type']): TermChanges | null {
  const changes: TermChanges = {};
  if (after.label.trim() !== before.label.trim()) changes.label = after.label.trim();
  if (after.definition.trim() !== before.definition.trim()) changes.definition = after.definition.trim();
  if (type !== 'individual' && !sameSet(after.parents, before.parents)) changes.parents = after.parents;
  if (isPropertyTerm(type)) {
    if (!sameSet(after.domain, before.domain)) changes.domain = after.domain;
    if (!sameSet(after.range, before.range)) changes.range = after.range;
  }
  return Object.keys(changes).length ? changes : null;
}

/** Why the form cannot be saved, or null. */
export function termDraftError(draft: TermDraft): MessageKey | null {
  return draft.label.trim() ? null : 'ontology.edit.labelRequired';
}

/** What the API said, as received; else the catalog's message with the status. */
export async function apiFailure(res: Response, fallback: MessageKey, values: Record<string, string | number> = {}): Promise<Error> {
  const payload = await res.json().catch(() => ({}));
  return typeof payload?.detail === 'string' ? new Error(payload.detail) : new UserError(msg(fallback, { ...values, status: res.status }));
}

const api = (route: string, params: Record<string, string> = {}) => `${getApiUrl()}/api/ontology${route}${ontologyApiQuery(params)}`;
const json = (method: string, body: unknown): RequestInit => ({
  method,
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body),
});

/** Add a class (`POST /entity`) or an object property (`/relationship`) to `ontology`. */
export async function addTerm(ontology: string, kind: 'class' | 'property', name: string, description: string | null): Promise<void> {
  const res = await authFetch(
    api(kind === 'class' ? '/entity' : '/relationship'),
    json('POST', { ontology, name, description, base_version: knownVersion(ontology) ?? null }),
  );
  await versioned<{ version?: number | null }>(ontology, res, 'ontology.newTermDialog.failedStatus', { kind });
}

export async function updateTerm(ontology: string, iri: string, changes: TermChanges): Promise<{ changed: boolean }> {
  const res = await authFetch(api('/terms'), json('PATCH', { ontology, iri, ...changes, base_version: knownVersion(ontology) ?? null }));
  return versioned<{ changed: boolean; version?: number | null }>(ontology, res, 'ontology.edit.saveFailedStatus');
}

/** A term that names another: what deleting the other takes from it. */
export type TermReference = { iri: string; label: string; type: string };

export async function termReferences(ontology: string, iri: string): Promise<TermReference[]> {
  const res = await authFetch(api('/terms/references', { ontology, iri }));
  if (!res.ok) throw await apiFailure(res, 'ontology.edit.referencesFailedStatus');
  return ((await res.json()) as { items: TermReference[] }).items;
}

export async function deleteTerm(ontology: string, iri: string): Promise<TermReference[]> {
  const base = knownVersion(ontology);
  const params: Record<string, string> = { ontology, iri };
  if (base !== undefined) params.base_version = String(base);
  const res = await authFetch(api('/terms', params), { method: 'DELETE' });
  return (await versioned<{ references: TermReference[]; version?: number | null }>(ontology, res, 'ontology.edit.deleteFailedStatus')).references;
}

export type OntologyChanges = Partial<{ label: string; description: string }>;

/** What the Details form changed; null when nothing did. */
export function ontologyChanges(
  before: { label: string; description?: string | null },
  after: { label: string; description: string },
): OntologyChanges | null {
  const changes: OntologyChanges = {};
  if (after.label.trim() !== before.label.trim()) changes.label = after.label.trim();
  if (after.description.trim() !== (before.description || '').trim()) changes.description = after.description.trim();
  return Object.keys(changes).length ? changes : null;
}

export async function updateOntology(ontology: string, changes: OntologyChanges): Promise<{ label: string; changed: boolean }> {
  const res = await authFetch(api('/ontologies', { ontology }), json('PATCH', { ...changes, base_version: knownVersion(ontology) ?? null }));
  return versioned<{ label: string; changed: boolean; version?: number | null }>(ontology, res, 'ontology.edit.saveFailedStatus');
}

export async function deleteOntology(ontology: string): Promise<void> {
  const res = await authFetch(api('/ontologies', { ontology }), { method: 'DELETE' });
  if (!res.ok) throw await apiFailure(res, 'ontology.edit.deleteFailedStatus');
  forgetVersion(ontology);
}

/** What an import accepts, from the server. */
export type ImportLimits = { formats: string[]; maxBytes: number };

export async function importLimits(): Promise<ImportLimits> {
  const res = await authFetch(api('/import/limits'));
  if (!res.ok) throw await apiFailure(res, 'ontology.importPage.limitsFailedStatus');
  const body = (await res.json()) as { formats: string[]; max_bytes: number };
  return { formats: body.formats, maxBytes: body.max_bytes };
}

/** Why a file cannot be imported, said before it is sent (`ontology.importPage.<reason>`),
 *  or null. */
export function importFileError(file: Pick<File, 'name' | 'size'>, limits: ImportLimits | null): 'unsupported' | 'tooLarge' | null {
  if (!limits) return null;
  const name = file.name.toLowerCase();
  if (!limits.formats.some((format) => name.endsWith(format))) return 'unsupported';
  if (file.size > limits.maxBytes) return 'tooLarge';
  return null;
}

/** An ontology just imported, as the API answers it. */
export type ImportedOntology = {
  iri: string; path: string; label: string; source_file: string;
  triples: number; classes: number; properties: number;
};

export async function importOntologyFile(file: File): Promise<ImportedOntology> {
  const body = new FormData();
  body.append('file', file, file.name);
  const res = await authFetch(api('/import'), { method: 'POST', body });
  if (!res.ok) throw await apiFailure(res, 'ontology.importPage.failedStatus');
  return res.json();
}
