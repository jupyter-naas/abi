'use client';

/**
 * Writing a workspace's tables (#1689): create from CSV, upload CSV (append or replace),
 * delete. Only the workspace's owners and admins (`canWriteDatasets`); the API decides too.
 * The File menu, the drop on a namespace gallery and the dialogs meet in `useDatasetWrites`.
 */
import { create } from 'zustand';
import type { MenuEntry } from '@/components/ui/menu';
import { msg, type Message } from '@/i18n/message';
import { MAX_CSV_BYTES, csvDropName, csvProblem, nameProblem, newTableCsvProblem } from '@/components/datasets/dataset-csv';
import type { DatasetInfo } from '@/components/datasets/datasets-types';
import { useWorkspaceStore } from '@/stores/workspace';

/** Whether a workspace role may change its tables: owners and admins. */
export function canWriteDatasets(role: string | null | undefined): boolean {
  return role === 'owner' || role === 'admin';
}

/** `canWriteDatasets` for the person in the current workspace. */
export function useCanWriteDatasets(): boolean {
  return useWorkspaceStore((s) => canWriteDatasets(s.getCurrentWorkspace()?.currentUserRole));
}

export type WriteDialog =
  | { kind: 'create'; namespace: string; name?: string; csv?: string }
  | { kind: 'upload'; namespace: string; name: string; csv?: string }
  | { kind: 'delete'; namespace: string; name: string };

interface DatasetWritesState {
  dialog: WriteDialog | null;
  /** Bumped after an upload, so an open table page reads its rows again. */
  revision: number;
  open: (dialog: WriteDialog) => void;
  close: () => void;
  bump: () => void;
}

export const useDatasetWrites = create<DatasetWritesState>()((set) => ({
  dialog: null,
  revision: 0,
  open: (dialog) => set({ dialog }),
  close: () => set({ dialog: null }),
  bump: () => set((s) => ({ revision: s.revision + 1 })),
}));

/** What a delete says before it drops the table. */
export function deleteTableMessage(name: string, rows: number | null | undefined): Message {
  return typeof rows === 'number' && Number.isFinite(rows)
    ? msg('datasets.writes.deleteMessage', { name, count: rows })
    : msg('datasets.writes.deleteMessageAll', { name });
}

export interface FileMenuContext {
  canWrite: boolean;
  /** The namespace on screen (a gallery or a table page), if any. */
  namespace: string | null;
  /** The table on screen, if any. */
  name: string | null;
  open: (dialog: WriteDialog) => void;
  /** A row's name in the page's language. */
  label: (id: 'newTable' | 'uploadCsv' | 'deleteTable') => string;
}

/** The File menu's write rows: none for who can't write; the table rows on a table page. */
export function fileMenuWriteEntries({ canWrite, namespace, name, open, label }: FileMenuContext): MenuEntry[] {
  if (!canWrite) return [];
  const entries: MenuEntry[] = [
    {
      id: 'new-table',
      label: label('newTable'),
      onSelect: () => open({ kind: 'create', namespace: namespace ?? '' }),
    },
  ];
  if (namespace && name) {
    entries.push(
      {
        id: 'upload-csv',
        label: label('uploadCsv'),
        onSelect: () => open({ kind: 'upload', namespace, name }),
      },
      { kind: 'separator', id: 'write-sep' },
      {
        id: 'delete-table',
        label: label('deleteTable'),
        destructive: true,
        onSelect: () => open({ kind: 'delete', namespace, name }),
      },
    );
  }
  entries.push({ kind: 'separator', id: 'refresh-sep' });
  return entries;
}

function sizeProblem(csv: string): Message | null {
  const bytes = new TextEncoder().encode(csv).length;
  return bytes > MAX_CSV_BYTES ? msg('datasets.writes.tooLarge', { megabytes: MAX_CSV_BYTES / (1024 * 1024) }) : null;
}

export interface NewTableProblems {
  namespace?: Message;
  name?: Message;
  csv?: Message;
}

/** What stops a new table, by field: nothing when it can be sent. */
export function newTableProblems(
  { namespace, name, csv }: { namespace: string; name: string; csv: string },
  tables: DatasetInfo[],
): NewTableProblems {
  const problems: NewTableProblems = {};
  const ns = nameProblem(namespace, 'namespace');
  if (ns) problems.namespace = ns;
  const named = nameProblem(name);
  if (named) problems.name = named;
  else if (tables.some((t) => t.namespace === namespace.trim() && t.name === name.trim())) {
    problems.name = msg('datasets.writes.nameTaken', { namespace: namespace.trim(), name: name.trim() });
  }
  const content = newTableCsvProblem(csv) ?? sizeProblem(csv);
  if (content) problems.csv = content;
  return problems;
}

/** What stops an upload, or null. */
export function uploadProblem(csv: string): Message | null {
  return csvProblem(csv) ?? sizeProblem(csv);
}

/**
 * What a CSV dropped on a namespace gallery opens: an upload to the table it is named after
 * (`orders.csv` → `orders`) when the namespace has one, else a new table of that name. Null
 * for a file not named like a table.
 */
export function dropDialog(
  fileName: string,
  csv: string,
  namespace: string,
  tables: DatasetInfo[],
): WriteDialog | null {
  const name = csvDropName({ name: fileName });
  if (!name) return null;
  const exists = tables.some((t) => t.namespace === namespace && t.name === name);
  return exists ? { kind: 'upload', namespace, name, csv } : { kind: 'create', namespace, name, csv };
}
