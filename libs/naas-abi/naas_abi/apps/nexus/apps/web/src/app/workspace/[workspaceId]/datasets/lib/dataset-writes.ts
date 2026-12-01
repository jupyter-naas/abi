'use client';

/**
 * Writing a workspace's tables (#1689): create from CSV, upload CSV (append or replace),
 * delete. Only the workspace's owners and admins (`canWriteDatasets`); the API decides too.
 * The File menu, the drop on a namespace gallery and the dialogs meet in `useDatasetWrites`.
 */
import { create } from 'zustand';
import type { MenuEntry } from '@/components/ui/menu';
import { plural } from '@/components/datasets/datasets-model';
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
export function deleteTableMessage(name: string, rows: number | null | undefined): string {
  const what = typeof rows === 'number' && Number.isFinite(rows) ? `its ${plural(rows, 'row')}` : 'all its rows';
  return `Drops ${name} and ${what}. Jobs and queries reading it fail afterwards.`;
}

export interface FileMenuContext {
  canWrite: boolean;
  /** The namespace on screen (a gallery or a table page), if any. */
  namespace: string | null;
  /** The table on screen, if any. */
  name: string | null;
  open: (dialog: WriteDialog) => void;
}

/** The File menu's write rows: none for who can't write; the table rows on a table page. */
export function fileMenuWriteEntries({ canWrite, namespace, name, open }: FileMenuContext): MenuEntry[] {
  if (!canWrite) return [];
  const entries: MenuEntry[] = [
    {
      id: 'new-table',
      label: 'New table…',
      onSelect: () => open({ kind: 'create', namespace: namespace ?? '' }),
    },
  ];
  if (namespace && name) {
    entries.push(
      {
        id: 'upload-csv',
        label: 'Upload CSV…',
        onSelect: () => open({ kind: 'upload', namespace, name }),
      },
      { kind: 'separator', id: 'write-sep' },
      {
        id: 'delete-table',
        label: 'Delete table…',
        destructive: true,
        onSelect: () => open({ kind: 'delete', namespace, name }),
      },
    );
  }
  entries.push({ kind: 'separator', id: 'refresh-sep' });
  return entries;
}

function sizeProblem(csv: string): string | null {
  const bytes = new TextEncoder().encode(csv).length;
  return bytes > MAX_CSV_BYTES ? `The CSV is over ${MAX_CSV_BYTES / (1024 * 1024)} MB: split it into smaller uploads.` : null;
}

export interface NewTableProblems {
  namespace?: string;
  name?: string;
  csv?: string;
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
    problems.name = `${namespace.trim()} already has a table named ${name.trim()}.`;
  }
  const content = newTableCsvProblem(csv) ?? sizeProblem(csv);
  if (content) problems.csv = content;
  return problems;
}

/** What stops an upload, or null. */
export function uploadProblem(csv: string): string | null {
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
