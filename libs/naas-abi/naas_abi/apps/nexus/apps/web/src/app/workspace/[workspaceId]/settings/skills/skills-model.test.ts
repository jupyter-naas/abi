import { describe, expect, it } from 'vitest';
import type { Skill } from '@/stores/skills';
import { formatter } from '@/i18n/format';
import { testTranslator } from '@/i18n/testing';
import { skillCellValues, skillExportRow, skillSearchTexts, skillSortValue, type SkillText } from './skills-model';

const t = testTranslator('en');
/** The page's words, in English. */
const text: SkillText = {
  scope: (scope) => t(`settings.workspace.skills.scopes.${scope}`),
  status: (on) => (on ? t('common.enabled') : t('common.disabled')),
  yesNo: (on) => (on ? t('common.yes') : t('common.no')),
  never: t('settings.workspace.skills.never'),
  format: formatter('en'),
};

function skill(over: Partial<Skill> & Pick<Skill, 'id' | 'name' | 'slug'>): Skill {
  return {
    workspaceId: 'ws-1',
    organizationId: null,
    userId: 'user-1',
    description: '',
    prompt: 'Do it',
    scope: 'workspace',
    enabled: true,
    lastUsedAt: null,
    createdAt: '2026-11-01T00:00:00Z',
    updatedAt: '2026-11-01T00:00:00Z',
    ...over,
  };
}

describe('the skills table (as Settings › Users)', () => {
  const report = skill({
    id: 's1',
    name: 'Weekly report',
    slug: 'weekly-report',
    description: 'Writes the weekly report',
    scope: 'user',
    lastUsedAt: '2026-11-20T10:00:00Z',
  });
  const draft = skill({ id: 's2', name: 'Draft', slug: 'draft', enabled: false });

  it('filters Visibility and Enabled on what a row shows, Never for a skill never used', () => {
    expect(skillCellValues(report, 'skill', text)).toEqual(['Weekly report']);
    expect(skillCellValues(report, 'command', text)).toEqual(['/weekly-report']);
    expect(skillCellValues(report, 'visibility', text)).toEqual(['Private']);
    expect(skillCellValues(draft, 'visibility', text)).toEqual(['Workspace']);
    expect(skillCellValues(report, 'enabled', text)).toEqual(['Enabled']);
    expect(skillCellValues(draft, 'enabled', text)).toEqual(['Disabled']);
    expect(skillCellValues(report, 'lastUsed', text)).toEqual(['11/20/2026']);
    expect(skillCellValues(draft, 'lastUsed', text)).toEqual(['Never']);
  });

  it('sorts Last used by time, never used first', () => {
    expect(skillSortValue(draft, 'lastUsed', text)).toBe(0);
    expect(skillSortValue(report, 'lastUsed', text)).toBe(Date.parse('2026-11-20T10:00:00Z'));
    expect(skillSortValue(report, 'skill', text)).toBe('Weekly report');
  });

  it('searches the name, slug, description, visibility and status', () => {
    expect(skillSearchTexts(report, text)).toEqual([
      'Weekly report',
      'weekly-report',
      'Writes the weekly report',
      'Private',
      'Enabled',
    ]);
    expect(skillSearchTexts(draft, text)).toContain('Disabled');
  });

  it('exports a row as the table shows it', () => {
    expect(skillExportRow(draft, text)).toEqual(['Draft', '/draft', '', 'Workspace', '', 'No']);
    expect(skillExportRow(report, text)[5]).toBe('Yes');
  });
});
