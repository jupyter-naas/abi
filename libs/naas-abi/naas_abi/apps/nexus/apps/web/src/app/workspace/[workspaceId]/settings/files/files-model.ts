/**
 * Settings › Files as a table, laid out as Settings › Users: one row per kind of files (Workspace,
 * Organization, Platform, System, My Files), in that order, each with the access the workspace gives
 * it. Pure: the view is `workspace-files.tsx`, which keeps the page a form (Save, unsaved bar).
 */

export type FilesChoice = { value: string; label: string; hint?: string; disabled?: boolean };

export type FilesRow = {
  key: string;
  label: string;
  /** What these files are, under the name. */
  description: string;
  /** The access picked (the draft's, else what is saved); none for a row shown only. */
  value: string | null;
  choices: FilesChoice[];
  editable: boolean;
  reason: string | null;
  /** Its place in the page's order: Workspace first, My Files last. */
  order: number;
  /** Where a row shown only is set, in its Access cell: the deployment (My Files) by default; each
   *  workspace, for the files given outside it, above a workspace (#1913). */
  setBy?: string;
};

/** The sections of files with a description of their own, under their name
 *  (`settings.workspace.files.descriptions.<key>`). */
export const DESCRIBED_FILES = ['org_files', 'platform_files', 'system_files'] as const;
export type DescribedFiles = (typeof DESCRIBED_FILES)[number];
export const isDescribedFiles = (key: string): key is DescribedFiles => (DESCRIBED_FILES as readonly string[]).includes(key);

export type FilesColumnId = 'files' | 'access';
/** The table's columns, headed in the page's words (`columns.<id>`). */
export const FILES_COLUMN_IDS: readonly FilesColumnId[] = ['files', 'access'];

/** The access a row gives, in words. */
export function accessLabel(row: FilesRow): string {
  if (row.choices.length === 0) return row.description;
  return row.choices.find((choice) => choice.value === row.value)?.label ?? '';
}

export function filesCellValues(row: FilesRow, column: FilesColumnId): string[] {
  return column === 'files' ? [row.label] : [accessLabel(row)];
}

/** Files sort in the page's order (Workspace first), not A to Z. */
export function filesSortValue(row: FilesRow, column: FilesColumnId): string | number {
  return column === 'files' ? row.order : accessLabel(row);
}

export function filesSearchTexts(row: FilesRow): string[] {
  return [row.label, row.description, accessLabel(row)];
}

/** The export's columns, headed in the page's words. */
export const FILES_EXPORT_COLUMNS = ['files', 'access', 'description'] as const;
export function filesExportRow(row: FilesRow): string[] {
  return [row.label, row.choices.length ? accessLabel(row) : '', row.description];
}
