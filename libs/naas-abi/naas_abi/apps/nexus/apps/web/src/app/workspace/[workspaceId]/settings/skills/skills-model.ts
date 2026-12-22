/**
 * Settings › Skills: the columns of its table (search, sort, filter, export, as Settings › Users).
 * Pure: the view is `page.tsx`, which gives the words (`SkillText`).
 */
import { parseDate, type Formatter } from '@/i18n/format';
import type { Skill, SkillScope } from '@/stores/skills';

/** The page's words for what the cells read as text (filters, search, export). */
export type SkillText = {
  /** A visibility's name: Private, Workspace, Organization. */
  scope: (scope: SkillScope) => string;
  /** Enabled or Disabled. */
  status: (enabled: boolean) => string;
  /** Yes or No (the export's Enabled). */
  yesNo: (value: boolean) => string;
  /** What Last used says of a skill never used. */
  never: string;
  format: Formatter;
};

export type SkillColumnId = 'skill' | 'command' | 'visibility' | 'lastUsed' | 'enabled';
/** The table's columns, headed in the page's words (`columns.<id>`). */
export const SKILL_COLUMN_SPECS: readonly { id: SkillColumnId; className?: string }[] = [
  { id: 'skill' },
  { id: 'command' },
  { id: 'visibility' },
  { id: 'lastUsed' },
  { id: 'enabled', className: 'w-24' },
];

/** The day a skill was last used, as its row shows it; empty when never. */
export function lastUsedDay(skill: Skill, format: Formatter): string {
  const date = parseDate(skill.lastUsedAt);
  return date ? format.dateTime(date, { year: 'numeric', month: 'numeric', day: 'numeric' }) : '';
}

/** What a column filter sees of a row. */
export function skillCellValues(skill: Skill, column: SkillColumnId, text: SkillText): string[] {
  if (column === 'skill') return [skill.name];
  if (column === 'command') return [`/${skill.slug}`];
  if (column === 'visibility') return [text.scope(skill.scope)];
  if (column === 'lastUsed') return [lastUsedDay(skill, text.format) || text.never];
  return [text.status(skill.enabled)];
}

/** What a column sorts on: Last used by time (never first), the others by their cell. */
export function skillSortValue(skill: Skill, column: SkillColumnId, text: SkillText): string | number {
  if (column === 'lastUsed') return skill.lastUsedAt ? Date.parse(skill.lastUsedAt) : 0;
  return skillCellValues(skill, column, text).join(', ');
}

/** What the search bar reads of a row: name, slug, description, visibility and status. */
export function skillSearchTexts(skill: Skill, text: SkillText): string[] {
  return [skill.name, skill.slug, skill.description, text.scope(skill.scope), text.status(skill.enabled)];
}

/** The export's columns, headed in the page's words. */
export const SKILL_EXPORT_COLUMNS = ['skill', 'command', 'description', 'visibility', 'lastUsed', 'enabled'] as const;

/** A row of the CSV / Excel export, as the table shows it. */
export function skillExportRow(skill: Skill, text: SkillText): string[] {
  return [
    skill.name,
    `/${skill.slug}`,
    skill.description,
    text.scope(skill.scope),
    lastUsedDay(skill, text.format),
    text.yesNo(skill.enabled),
  ];
}
