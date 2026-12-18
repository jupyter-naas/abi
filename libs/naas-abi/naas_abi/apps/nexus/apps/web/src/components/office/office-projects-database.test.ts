import { describe, expect, it } from 'vitest';
import {
  OFFICE_STATUS,
  officeProjectGroups,
  officeProjectRecords,
  officeProjectViews,
} from './office-projects-database';

const projects = [
  { slug: 'budget', title: 'Budget 2027', template_id: 'finance', updated_at: '2026-11-30T10:00:00Z' },
  { slug: 'hiring', title: 'Hiring plan', template_id: 'blank', updated_at: '2026-12-01T09:00:00Z' },
  { slug: 'old', title: 'Old forecast', template_id: 'gone', updated_at: null, archived: true },
];
const templates = [
  { id: 'finance', name: 'Finance model' },
  { id: 'blank', name: 'Blank' },
];

describe('officeProjectRecords', () => {
  it('names the template, tells archived from active and keeps the last change', () => {
    const records = officeProjectRecords(projects, templates);
    expect(records.map((r) => [r.slug, r.template, r.status, r.updatedAt])).toEqual([
      ['budget', 'Finance model', OFFICE_STATUS.active, '2026-11-30T10:00:00Z'],
      ['hiring', 'Blank', OFFICE_STATUS.active, '2026-12-01T09:00:00Z'],
      // A template no longer listed: its id.
      ['old', 'gone', OFFICE_STATUS.archived, null],
    ]);
  });
});

describe('the default views', () => {
  const options = officeProjectViews('sheets');
  const views = options.defaultViews().map((view, i) => ({ ...view, id: String(i) }));
  const records = officeProjectRecords(projects, templates);
  const slugs = (index: number, search = '') =>
    officeProjectGroups(records, views[index], search).flatMap((g) => g.records.map((r) => r.slug));

  it('are Gallery and Table of the active projects, last changed first, then Archived', () => {
    expect(views.map((v) => [v.name, v.type])).toEqual([
      ['Gallery', 'gallery'],
      ['Table', 'table'],
      ['Archived', 'gallery'],
    ]);
    expect(slugs(0)).toEqual(['hiring', 'budget']);
    expect(slugs(1)).toEqual(['hiring', 'budget']);
    expect(slugs(2)).toEqual(['old']);
  });

  it('search the titles', () => {
    expect(slugs(0, 'budget')).toEqual(['budget']);
  });

  it('are saved per kind', () => {
    expect(options.storagePrefix).toBe('nexus.sheets.projects.views.v1');
    expect(officeProjectViews('slides').storagePrefix).toBe('nexus.slides.projects.views.v1');
  });
});
