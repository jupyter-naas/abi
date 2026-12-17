/**
 * An instance's page as a draft (`graph-individual-page.tsx`): its data properties grouped by
 * property (a property with several literals is one field with several values), the values
 * as edited, and what saving them removes and inserts (`POST /api/graph/nodes/save`).
 */
import { sortInstanceProperties } from '@/lib/instance-property-order';

export const RDF_TYPE = 'http://www.w3.org/1999/02/22-rdf-syntax-ns#type';
export const DEFAULT_LOGO_PREDICATE = 'http://ontology.naas.ai/abi/logo';
export const DEFAULT_LOGO_PATH_PREDICATE = 'http://ontology.naas.ai/abi/logo_path';

export type PropertyRow = { predicate_uri: string; predicate_label?: string; value: string };
export type PropertyGroup = { uri: string; label: string; values: string[] };
/** Values by property, as edited; a property absent keeps its values. */
export type ValuesDraft = Record<string, string[]>;
/** `direction: 'in'`: an incoming relation, (value, predicate, this instance). */
export type SaveValue = { predicate_uri: string; value: string; kind: 'literal' | 'iri'; direction?: 'out' | 'in' };

const localName = (uri: string) => uri.split(/[#/]/).filter(Boolean).pop() || uri;

/** The data properties, one group per property, in the page's order, values as read. */
export function groupProperties(rows: PropertyRow[]): PropertyGroup[] {
  const groups = new Map<string, PropertyGroup>();
  for (const row of sortInstanceProperties(rows)) {
    const group = groups.get(row.predicate_uri);
    if (group) group.values.push(row.value);
    else groups.set(row.predicate_uri, { uri: row.predicate_uri, label: row.predicate_label || localName(row.predicate_uri), values: [row.value] });
  }
  return [...groups.values()];
}

/** A property's values as the draft has them (blank ones dropped). */
export function draftValues(group: PropertyGroup, draft: ValuesDraft): string[] {
  return group.uri in draft ? draft[group.uri] : group.values;
}

function kept(values: string[]): string[] {
  return values.map((value) => value.trim()).filter(Boolean);
}

/**
 * What saving removes and inserts: each property's values read but no longer in the draft,
 * and those in the draft not read; the type, the old one for the new one.
 */
export function saveChanges(
  groups: PropertyGroup[],
  draft: ValuesDraft,
  type: { from: string; to: string },
): { remove: SaveValue[]; add: SaveValue[] } {
  const remove: SaveValue[] = [];
  const add: SaveValue[] = [];
  const read = new Map(groups.map((group) => [group.uri, group.values]));
  for (const uri of new Set([...read.keys(), ...Object.keys(draft)])) {
    const before = read.get(uri) ?? [];
    const after = kept(uri in draft ? draft[uri] : before);
    for (const value of new Set(before)) if (!after.includes(value)) remove.push({ predicate_uri: uri, value, kind: 'literal' });
    for (const value of new Set(after)) if (!before.includes(value)) add.push({ predicate_uri: uri, value, kind: 'literal' });
  }
  if (type.to && type.to !== type.from) {
    if (type.from) remove.push({ predicate_uri: RDF_TYPE, value: type.from, kind: 'iri' });
    add.push({ predicate_uri: RDF_TYPE, value: type.to, kind: 'iri' });
  }
  return { remove, add };
}

export function isDirty(groups: PropertyGroup[], draft: ValuesDraft, type: { from: string; to: string }): boolean {
  const { remove, add } = saveChanges(groups, draft, type);
  return remove.length + add.length > 0;
}

// ── The logo ────────────────────────────────────────────────────────────────

const LOGO_URL = /^(logo|logo_?url|logourl)$/i;
const LOGO_PATH = /^(logo_?path|logopath)$/i;
const HAS_LOGO = /^has_?logo$/i;

function key(uri: string, label = ''): string[] {
  return [localName(uri), label.trim().replace(/[\s-]+/g, '_')].filter(Boolean);
}

export function isLogoUrlProperty(uri: string, label = ''): boolean {
  return key(uri, label).some((name) => LOGO_URL.test(name));
}

export function isLogoPathProperty(uri: string, label = ''): boolean {
  return key(uri, label).some((name) => LOGO_PATH.test(name));
}

export function isHasLogoRelation(uri: string, label = ''): boolean {
  return key(uri, label).some((name) => HAS_LOGO.test(name));
}

const isWebImage = (value: string) => /^https?:\/\//i.test(value) || value.startsWith('/uploads/');

export type LogoSource = { kind: 'url' | 'path'; value: string };

/** The logo of a draft: a `logo` URL first, then a `logo_path` in the files. */
export function draftLogo(groups: PropertyGroup[], draft: ValuesDraft): LogoSource | null {
  return draftLogos(groups, draft)[0] ?? null;
}

/** Every logo of a draft, in the order to try them: its URLs, then its paths. */
export function draftLogos(groups: PropertyGroup[], draft: ValuesDraft): LogoSource[] {
  const urls: string[] = [];
  const paths: string[] = [];
  for (const group of groups) {
    const values = kept(draftValues(group, draft));
    if (isLogoUrlProperty(group.uri, group.label)) urls.push(...values.filter(isWebImage));
    else if (isLogoPathProperty(group.uri, group.label)) paths.push(...values);
  }
  for (const [uri, values] of Object.entries(draft)) {
    if (groups.some((group) => group.uri === uri)) continue;
    if (isLogoUrlProperty(uri)) urls.push(...kept(values).filter(isWebImage));
    else if (isLogoPathProperty(uri)) paths.push(...kept(values));
  }
  return [...urls.map((value) => ({ kind: 'url' as const, value })), ...paths.map((value) => ({ kind: 'path' as const, value }))];
}

/** A logo instance's (`hasLogo`'s target) image: its URL, else its storage path. */
export function logoOfLogoInstance(rows: PropertyRow[]): LogoSource | null {
  const url = rows.find((row) => /url$/i.test(key(row.predicate_uri, row.predicate_label).join(' ')) && isWebImage(row.value.trim()));
  if (url) return { kind: 'url', value: url.value.trim() };
  const path = rows.find((row) => /path$/i.test(key(row.predicate_uri, row.predicate_label).join(' ')) && row.value.trim());
  return path ? { kind: 'path', value: path.value.trim() } : null;
}

/** The property a new logo goes in: the instance's own `logo` (or `logo_path`), else ABI's. */
export function logoPredicate(groups: PropertyGroup[], kind: 'url' | 'path'): string {
  const own = groups.find((group) => (kind === 'url' ? isLogoUrlProperty(group.uri, group.label) : isLogoPathProperty(group.uri, group.label)));
  return own?.uri ?? (kind === 'url' ? DEFAULT_LOGO_PREDICATE : DEFAULT_LOGO_PATH_PREDICATE);
}

const RDFS_LABEL = 'http://www.w3.org/2000/01/rdf-schema#label';
const SKOS_ALT_LABEL = 'http://www.w3.org/2004/02/skos/core#altLabel';

/**
 * The fields of an instance's page: its label and altLabel (the top block, with Graph and
 * Type), then every other property by name, alphabetically (its Data Properties).
 */
export function orderFields(groups: PropertyGroup[]): { label: PropertyGroup | null; altLabel: PropertyGroup | null; rest: PropertyGroup[] } {
  const label = groups.find((group) => group.uri === RDFS_LABEL) ?? null;
  const altLabel = groups.find((group) => group.uri === SKOS_ALT_LABEL) ?? null;
  const rest = groups
    .filter((group) => group !== label && group !== altLabel)
    .sort((a, b) => a.label.localeCompare(b.label, undefined, { sensitivity: 'base', numeric: true }) || a.uri.localeCompare(b.uri));
  return { label, altLabel, rest };
}
