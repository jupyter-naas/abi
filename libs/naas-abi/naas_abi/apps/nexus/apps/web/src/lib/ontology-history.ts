/**
 * The version history of a workspace's ontologies (#2200): each saved change is a version
 * (who, when, what it did), listed newest first, compared with another, downloaded as
 * Turtle and restored as a new version. What the History tab decides without the server,
 * and the calls.
 *
 * Opening an ontology remembers its latest version (`openedVersion`, `rememberVersion` in
 * `ontology-edit`): the next change names it, and is refused when someone saved in between.
 * A listing afterwards remembers nothing: the content on the page is still the one opened.
 * Each version saved is told to the ontology's workspace (`ONTOLOGY_VERSION_EVENT`, its
 * Socket.IO room), so an open page shows it without asking.
 */
import { msg, type Message } from '@/i18n/message';
import { getApiUrl } from '@/lib/config';
import { apiFailure, knownVersion, rememberVersion, versioned } from '@/lib/ontology-edit';
import { ontologyApiQuery } from '@/lib/ontology-query';
import { authFetch, LONG_READ_TIMEOUT_MS } from '@/stores/auth';

const VERSION_ACTIONS = ['created', 'imported', 'baseline', 'added', 'updated', 'deleted', 'renamed', 'restored'] as const;

export type VersionAction = (typeof VERSION_ACTIONS)[number];

export type OntologyVersion = {
  id: string;
  number: number;
  author_id: string | null;
  author_name: string;
  created_at: string;
  action: VersionAction | string;
  subject: string | null;
  subject_label: string;
  restored_from: number | null;
  triples: number;
  removed_count: number;
  added_count: number;
};

export type VersionPage = { items: OntologyVersion[]; total: number; latest: number | null; next_before: number | null };

export type VersionTermChange = { iri: string; label: string; type: string; properties: string[] };

export type VersionComparison = {
  base: OntologyVersion | null;
  target: OntologyVersion;
  added: VersionTermChange[];
  removed: VersionTermChange[];
  changed: VersionTermChange[];
  triples_added: number;
  triples_removed: number;
};

// ── What a version did, in a sentence ──────────────────────────────────────────────

const ACTIONS: ReadonlySet<string> = new Set(VERSION_ACTIONS);

/** What `version` did, for its row: "Changed Cat", "Restored version 3". */
export function versionSummary(version: Pick<OntologyVersion, 'action' | 'subject_label' | 'restored_from'>): Message {
  const action = ACTIONS.has(version.action) ? version.action : 'updated';
  if (action === 'restored') return msg('ontology.history.actions.restored', { number: version.restored_from ?? 0 });
  return msg(`ontology.history.actions.${action as Exclude<VersionAction, 'restored'>}`, { name: version.subject_label || '' });
}

// What a changed term's predicate is called, for the well-known ones.
const PROPERTY_WORDS: Record<string, 'label' | 'definition' | 'parents' | 'domain' | 'range' | 'type'> = {
  'http://www.w3.org/2000/01/rdf-schema#label': 'label',
  'http://www.w3.org/2004/02/skos/core#definition': 'definition',
  'http://www.w3.org/2000/01/rdf-schema#comment': 'definition',
  'http://www.w3.org/2000/01/rdf-schema#subClassOf': 'parents',
  'http://www.w3.org/2000/01/rdf-schema#subPropertyOf': 'parents',
  'http://www.w3.org/2000/01/rdf-schema#domain': 'domain',
  'http://www.w3.org/2000/01/rdf-schema#range': 'range',
  'http://www.w3.org/1999/02/22-rdf-syntax-ns#type': 'type',
};

/** A changed predicate as the page names it: a word for the well-known ones, else its local name. */
export function propertyName(iri: string): Message | string {
  const word = PROPERTY_WORDS[iri];
  if (word) return msg(`ontology.history.properties.${word}`);
  return iri.split(/[#/]/).filter(Boolean).pop() || iri;
}

// ── Calls ─────────────────────────────────────────────────────────────────────────────

/** The event a saved version is told by, to every page that follows the ontology. */
export const ONTOLOGY_VERSION_EVENT = 'ontology.version';
export type OntologyVersionEvent = {
  ontology?: string;
  label?: string;
  version?: number;
  action?: string;
  author_id?: string | null;
  author_name?: string;
};
/** Asked by a page with its workspace: the server follows each ontology the workspace reads,
 *  and answers their latest version numbers (`versions`). */
export const FOLLOW_ONTOLOGIES_EVENT = 'follow_ontologies';
export type FollowedOntologies = { versions?: Record<string, number>; error?: string };

const api = (route: string, params: Record<string, string | null | undefined> = {}) =>
  `${getApiUrl()}/api/ontology${route}${ontologyApiQuery(params)}`;

/** The versions of `ontology`, newest first, `limit` at a time (`before`: the page's `next_before`). */
export async function listVersions(ontology: string, opts: { before?: number | null; limit?: number } = {}, signal?: AbortSignal): Promise<VersionPage> {
  const params: Record<string, string> = { ontology, limit: String(opts.limit ?? 50) };
  if (opts.before) params.before = String(opts.before);
  const res = await authFetch(api('/versions', params), { signal });
  if (!res.ok) throw await apiFailure(res, 'ontology.history.loadFailedStatus');
  return (await res.json()) as VersionPage;
}

/** Its latest version as the page opens it: what the next change names. */
export async function openedVersion(ontology: string, signal?: AbortSignal): Promise<OntologyVersion | null> {
  const page = await listVersions(ontology, { limit: 1 }, signal);
  rememberVersion(ontology, page.latest);
  return page.items[0] ?? null;
}

/** What changed from `base` (default: the version before) to `target`. */
export async function compareVersions(ontology: string, target: string, base?: string | null, signal?: AbortSignal): Promise<VersionComparison> {
  const res = await authFetch(api('/versions/compare', { ontology, target, base: base || null }), { signal }, { timeoutMs: LONG_READ_TIMEOUT_MS });
  if (!res.ok) throw await apiFailure(res, 'ontology.history.compareFailedStatus');
  return res.json();
}

/** A version as a Turtle file, and the name it downloads as. */
export async function versionFile(ontology: string, version: string): Promise<{ blob: Blob; disposition: string | null }> {
  const res = await authFetch(api('/versions/export', { ontology, version }), {}, { timeoutMs: LONG_READ_TIMEOUT_MS });
  if (!res.ok) throw await apiFailure(res, 'ontology.history.downloadFailedStatus');
  return { blob: await res.blob(), disposition: res.headers.get('content-disposition') };
}

/** Give `ontology` the content of `version` again: a new version, the later ones kept. */
export async function restoreVersion(ontology: string, version: string): Promise<{ changed: boolean; version: number | null; label: string }> {
  const res = await authFetch(api('/versions/restore', { ontology, version }), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ base_version: knownVersion(ontology) ?? null }),
  });
  return versioned<{ changed: boolean; version: number | null; label: string }>(ontology, res, 'ontology.history.restoreFailedStatus');
}
