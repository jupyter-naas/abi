/**
 * Settings › Access › Services: the core services' access levels as the Users table shows them.
 * Pure: the view is `core-services.tsx`, which gives the levels' names (`useLevelLabel`); the
 * levels are `access-levels`' (`kind=service`).
 */
import type { AccessLevel, LevelRow } from '@/lib/access-model/access-levels';

/** A level's name in the page's words. */
export type LevelText = (level: AccessLevel) => string;

export type ServiceColumnId = 'service' | 'access';
/** The table's columns, headed in the page's words (`columns.<id>`). */
export const SERVICE_COLUMN_IDS: readonly ServiceColumnId[] = ['service', 'access'];

export function serviceCellValues(row: LevelRow, column: ServiceColumnId, level: LevelText): string[] {
  return column === 'service' ? [row.label] : [level(row.level)];
}

export function serviceSearchTexts(row: LevelRow, level: LevelText): string[] {
  return [row.label, row.name, level(row.level), ...Object.values(row.actions).flat()];
}

/** The export's columns: the service, its name, its access, then the actions of each level. */
export const SERVICE_EXPORT_COLUMNS = ['service', 'name', 'access', 'read', 'write', 'admin'] as const;
export function serviceExportRow(row: LevelRow, level: LevelText): string[] {
  return [
    row.label,
    row.name,
    level(row.level),
    (row.actions.read ?? []).join('; '),
    (row.actions.write ?? []).join('; '),
    (row.actions.admin ?? []).join('; '),
  ];
}
