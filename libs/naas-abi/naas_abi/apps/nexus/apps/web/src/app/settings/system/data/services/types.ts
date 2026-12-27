/** What a service view may customize. Everything is optional except identity. */
import type { ReactNode } from 'react';
import type { LucideIcon } from 'lucide-react';
import type { Text } from '@/i18n/message';
import type { ResourceDetail, ResourceEntry } from '../data-types';
import type { PreviewContext } from '../viewers/preview';

/** What the items are called, as bare words (`dm('nouns.key.one')`); sentences take them as variables. */
export interface Noun {
  one: Text;
  many: Text;
}

/** An extra listing column after the name. */
export interface Column {
  id: string;
  label: Text;
  /** A CSS grid track, e.g. ``"96px"`` or ``"minmax(120px, 0.6fr)"``. */
  width: string;
  align?: 'start' | 'end';
  render: (entry: ResourceEntry) => ReactNode;
}

/** How one depth of the tree is shown (0 = the service root). */
export interface Level {
  noun?: Noun;
  columns?: Column[];
  layout?: 'list' | 'cards';
  /** Card body for ``layout: 'cards'`` (under the title). */
  card?: (entry: ResourceEntry) => ReactNode;
  emptyTitle?: Text;
  emptyText?: Text;
  /** A banner above the entries (e.g. why this container is read-only). */
  notice?: ReactNode;
  /** A group label per entry; the list shows a separator when it changes (e.g. the day). */
  groupBy?: (entry: ResourceEntry) => Text;
}

export interface EditorSpec {
  /** Monaco language for the value of ``id``. */
  language: (id: string, entry?: ResourceEntry) => string;
  /** Initial value of a new entry. */
  template?: (parent: string) => string;
  /** An error message when ``text`` cannot be saved, else ``null``. */
  validate?: (text: string) => Text | null;
  namePlaceholder?: Text;
  /** Checks a new entry's name; an error message or ``null``. */
  validateName?: (name: string) => Text | null;
  allowUpload?: boolean;
  /** A short value: a single field (hidden while typing when ``secret``) instead of Monaco;
   * a function decides per entry (``undefined`` when creating). */
  compact?: boolean | ((entry?: ResourceEntry) => boolean);
  secret?: boolean;
}

export interface CreateProps {
  parent: string;
  busy: boolean;
  /** Writes one entry; resolves false when it failed (the error is already shown). */
  submit: (id: string, body: Blob | string) => Promise<boolean>;
  close: () => void;
}

/** A service's page: its sidebar entry is in lib/service-pages.ts, with the same label and icon. */
export interface ServiceView {
  name: string;
  label: Text;
  description: Text;
  icon: LucideIcon;
  /** Nothing here can be changed (logs, registries): labelled as such in the header. */
  readOnly?: boolean;
  /** What the items are called ("key", "document"...). */
  noun: Noun;
  /** ``entries``: the loaded page, e.g. to derive columns from common keys. */
  level?: (depth: number, parent: string, entries?: ResourceEntry[]) => Level;
  /** False or a reason when nothing can be created at this depth (create stays possible elsewhere). */
  canCreate?: (depth: number, parent: string) => boolean | Text;
  entryIcon?: (entry: ResourceEntry) => LucideIcon;
  /** What one entry is called ("folder", "collection"); defaults to ``noun`` for items. */
  nounFor?: (entry: ResourceEntry, depth: number) => Noun;
  /** The label shown for an entry when its name is an opaque id (e.g. a hash); the name stays in the id. */
  title?: (entry: ResourceEntry) => Text | null;
  /** The line under a name; defaults to ``attributes.summary``. */
  summary?: (entry: ResourceEntry) => ReactNode;
  /** Small badges after a name. */
  badges?: (entry: ResourceEntry) => ReactNode;
  /** Quick facts at the top of the inspector. */
  facts?: (detail: ResourceDetail) => { label: Text; value: ReactNode }[];
  /** A richer preview than the generic one; ``null`` falls back. */
  preview?: (detail: ResourceDetail, ctx: PreviewContext) => ReactNode | null;
  createLabel?: Text;
  editor?: EditorSpec;
  /** A creation form replacing the editor (a composer, an upload zone...). */
  create?: (props: CreateProps) => ReactNode;
  /** Files dropped on the browser are written into the open container. */
  acceptsDrops?: boolean;
  /** The entry name for a dropped file (``null`` refuses it with ``dropHint``); defaults to the file name. */
  dropName?: (file: File) => string | null;
  dropHint?: Text;
  /** Default inspector width in px for wide previews (tables, graphs), until the user resizes it. */
  inspectorWidth?: number;
  /** The verb for deleting here (Evict); defaults to Delete. */
  deleteVerb?: 'evict';
  /** What deleting ``entry`` does, in one or two sentences. */
  deleteWarning?: (entry: ResourceEntry) => Text;
  /** How long a revealed value stays visible. */
  revealSeconds?: number;
}
