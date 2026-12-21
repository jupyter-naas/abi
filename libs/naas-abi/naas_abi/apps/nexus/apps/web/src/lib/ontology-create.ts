/**
 * Creating an ontology in a workspace (#1718), what the form and the menus decide without
 * the server: the name suggested from the label, the name's own errors, the server's
 * answers said where they belong, and which ontologies take a new class or property.
 *
 * An ontology's IRI is `<namespace><Name>`: the name is PascalCase (letters and digits,
 * starting with a letter) and `Graph` is reserved (`<namespace>graph/` holds the graphs).
 */
import { msg, type Message, type Text } from '@/i18n/message';
import type { AccessLevels } from '@/components/resource-access/access-picker-model';
import type { OntologyFileMeta } from './ontology-page';

export const RESERVED_ONTOLOGY_NAMES = ['Graph'] as const;

/** A created ontology is given to read: its own workspace edits it. */
export const ONTOLOGY_ACCESS_LEVELS: AccessLevels = { workspace: ['read'], organization: ['read'] };

/** The words of `text`, accents folded to ASCII (the server's `ontology_name`). */
function words(text: string): string[] {
  return text
    .normalize('NFKD')
    .replace(/[̀-ͯ]/g, '')
    .split(/[^A-Za-z0-9]+/)
    .filter(Boolean);
}

/** The PascalCase name a label suggests: "Sales pipeline 2026" gives "SalesPipeline2026".
 *  Leading digits are dropped (a name starts with a letter). */
export function suggestOntologyName(label: string): string {
  const pascal = words(label).map((word) => word[0].toUpperCase() + word.slice(1)).join('');
  return pascal.replace(/^[0-9]+/, '');
}

/** What is wrong with `name` as typed, or null. */
export function ontologyNameError(name: string): Message | null {
  const trimmed = name.trim();
  if (!trimmed) return msg('ontology.create.nameRequired');
  if (!/^[A-Za-z]/.test(trimmed)) return msg('ontology.create.nameStartsWithLetter');
  if (!/^[A-Za-z][A-Za-z0-9]*$/.test(trimmed)) return msg('ontology.create.namePascalCase');
  if (RESERVED_ONTOLOGY_NAMES.some((reserved) => reserved.toLowerCase() === trimmed.toLowerCase())) {
    return msg('ontology.create.nameReserved', { name: trimmed });
  }
  return null;
}

export type CreateErrorField = 'name' | 'access' | 'form';

/** Where a refused creation is said: a name taken (409) or invalid (400) on the name, a
 *  target refused (403) or invalid (422) under Access, anything else (a refusal with no
 *  target: the caller creates none here) above the buttons. */
export function createErrorOf(
  status: number,
  detail: unknown,
  withTargets = true,
): { field: CreateErrorField; message: Text } {
  const said = typeof detail === 'string' && detail.trim() ? detail : null;
  if (status === 409) return { field: 'name', message: said || msg('ontology.create.nameTaken') };
  if (status === 400) return { field: 'name', message: said || msg('ontology.create.nameInvalid') };
  // Refused with no target: the caller may not create one here at all.
  if (status === 403 && !withTargets) return { field: 'form', message: said || msg('ontology.create.mayNotCreate') };
  if (status === 403) return { field: 'access', message: said || msg('ontology.create.targetRefused') };
  if (status === 422) return { field: 'access', message: said || msg('ontology.create.targetInvalid') };
  return { field: 'form', message: said || msg('ontology.create.failedStatus', { status }) };
}

/** The list API's answer for a created ontology, as the inventory keeps it. */
export type CreatedOntologyMeta = Pick<OntologyFileMeta, 'source' | 'editable' | 'iri'>;

/** Whether `meta` is an ontology created in a workspace (`source: workspace`). */
export function isCreatedOntology(meta: CreatedOntologyMeta | null | undefined): boolean {
  return meta?.source === 'workspace';
}

export type TermMenuState = { enabled: boolean; note: Message | null };

/** The File menu's New Class / New Object Property: enabled on an open ontology created in
 *  this workspace that the caller may change; else disabled, with why. */
export function termMenuState(openPath: string | null, meta: CreatedOntologyMeta | null | undefined): TermMenuState {
  if (!openPath) return { enabled: false, note: msg('ontology.create.menuOpenFirst') };
  if (!isCreatedOntology(meta)) return { enabled: false, note: msg('ontology.create.menuModuleReadOnly') };
  if (!meta?.editable) return { enabled: false, note: msg('ontology.create.menuReadOnlyHere') };
  return { enabled: true, note: null };
}

/** The local name a new class (PascalCase) or property (camelCase) gets, as the server does. */
export function termLocalName(name: string, kind: 'class' | 'property'): string {
  const pascal = words(name).map((word) => word[0].toUpperCase() + word.slice(1)).join('');
  if (!pascal || !/^[A-Za-z]/.test(pascal)) return '';
  return kind === 'class' ? pascal : pascal[0].toLowerCase() + pascal.slice(1);
}
