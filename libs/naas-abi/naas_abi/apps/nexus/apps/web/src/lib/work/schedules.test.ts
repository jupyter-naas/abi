// @vitest-environment jsdom
import { describe, expect, it } from 'vitest';

import {
  changesOf,
  createInput,
  defaultStartLabel,
  draftCollides,
  draftFieldOf,
  draftOf,
  draftProblems,
  dueWords,
  emptyDraft,
  formatDue,
  mergeScheduleList,
  ownerWords,
  pausedWords,
  rebaseDraft,
  runWords,
  scheduleFileRefusal,
  shownTaskIds,
  sortSchedules,
  startColumns,
  upsertSchedule,
  workflowOfDraft,
} from './schedules';
import { FAKE_DEFINITION, fakeSchedule, fakeWorkflow } from './work.testkit';
import type { Project } from './types';
import { registerTestCatalog } from '@/i18n/testing';

registerTestCatalog();

const project = (id: number, name: string, workflow_id: number | null = null): Project => ({
  id,
  workspace_id: 'ws',
  name,
  instructions: '',
  setup: '',
  use_workspace: false,
  use_organisation: false,
  workflow_id,
  pull_requests: false,
  issues: false,
  default_branch: null,
  version: 1,
  allowed: [],
});

describe('the form', () => {
  it('sends only what a new schedule names', () => {
    const draft = { ...emptyDraft(3, 'Europe/Paris'), title: '  Nightly ', cron: ' 0 3 * * * ', links: 'a\n\n b \n' };
    expect(createInput(draft)).toEqual({
      title: 'Nightly',
      cron: '0 3 * * *',
      timezone: 'Europe/Paris',
      description: '',
      links: ['a', 'b'],
      lands: true,
      new_branch: false,
    });
    const full = {
      ...draft,
      workflowId: '2',
      stage: 'review',
      target: 'release',
      newBranch: true,
      newFrom: 'main',
      provider: 'claude-code',
      model: 'opus',
      effort: '',
    };
    expect(createInput(full)).toMatchObject({
      workflow_id: 2,
      stage: 'review',
      new_branch: true,
      new_from: 'main',
      choice: { provider: 'claude-code', model: 'opus', effort: null },
    });
    // With a new branch for each task, the service refuses a target: the form does not send it.
    expect(createInput(full).target).toBeUndefined();
    // A base branch counts only with a new branch, and the target only without one.
    expect(createInput({ ...full, newBranch: false }).new_from).toBeUndefined();
    expect(createInput({ ...full, newBranch: false }).target).toBe('release');
  });

  it('names what is missing', () => {
    expect(draftProblems(emptyDraft(null, ''))).toEqual({
      project: 'Choose a project.',
      title: 'Give it a title.',
      timezone: 'Give a time zone.',
    });
    expect(draftProblems({ ...emptyDraft(1, 'UTC'), title: 'x' })).toEqual({});
  });

  it('gives no change for the draft of the schedule itself', () => {
    const schedule = fakeSchedule(4, { stage: 'review', links: ['a'], choice: { provider: 'p', model: null, effort: 'high' } });
    expect(changesOf(schedule, draftOf(schedule))).toBeNull();
  });

  it('sends the changed fields with the version, and clears the emptied ones', () => {
    const schedule = fakeSchedule(4, {
      workflow_id: 2,
      stage: 'review',
      target: 'release',
      new_branch: true,
      new_from: 'main',
      choice: { provider: 'p', model: 'm', effort: null },
      version: 7,
    });
    const draft = {
      ...draftOf(schedule),
      title: 'Renamed',
      cron: '*/30 * * * *',
      projectId: 9,
      workflowId: '',
      stage: '',
      target: '',
      newBranch: false,
      provider: '',
    };
    expect(changesOf(schedule, draft)).toEqual({
      title: 'Renamed',
      cron: '*/30 * * * *',
      project_id: 9,
      new_branch: false,
      clear: ['workflow_id', 'stage', 'target', 'new_from', 'choice'],
      version: 7,
    });
  });

  it('takes the target away with a new branch for each task, and keeps it without one', () => {
    const schedule = fakeSchedule(4, { target: 'release', version: 2 });
    expect(changesOf(schedule, { ...draftOf(schedule), newBranch: true })).toEqual({ new_branch: true, clear: ['target'], version: 2 });
    expect(changesOf(schedule, draftOf(schedule))).toBeNull();
  });

  it('on a move, sends the workflow and the column the draft keeps: else the project\'s first column is taken', () => {
    const schedule = fakeSchedule(4, { workflow_id: 2, stage: 'review', version: 7 });
    expect(changesOf(schedule, { ...draftOf(schedule), projectId: 9 })).toEqual({
      project_id: 9,
      workflow_id: 2,
      stage: 'review',
      version: 7,
    });
    // A new workflow: the column goes too, also when it has the stored id.
    expect(changesOf(schedule, { ...draftOf(schedule), workflowId: '5' })).toEqual({
      workflow_id: 5,
      stage: 'review',
      version: 7,
    });
    // In its own project, on its own workflow: nothing.
    expect(changesOf(schedule, draftOf(schedule))).toBeNull();
  });

  it('maps the field of a refusal to its input', () => {
    expect(draftFieldOf('cron')).toBe('cron');
    expect(draftFieldOf('timezone')).toBe('timezone');
    expect(draftFieldOf('new_from')).toBe('newFrom');
    expect(draftFieldOf('project_id')).toBe('project');
    expect(draftFieldOf('other')).toBeNull();
    expect(draftFieldOf(null)).toBeNull();
  });

  it('offers the start columns of the workflow the schedule follows', () => {
    const standard = fakeWorkflow({ id: 1, default: true });
    const other = fakeWorkflow({ id: 2, name: 'Other' });
    const projects = [project(3, 'Site', 2), project(4, 'App')];
    expect(workflowOfDraft({ projectId: 3, workflowId: '' }, projects, [standard, other])?.id).toBe(2);
    expect(workflowOfDraft({ projectId: 4, workflowId: '' }, projects, [standard, other])?.id).toBe(1);
    expect(workflowOfDraft({ projectId: 4, workflowId: '2' }, projects, [standard, other])?.id).toBe(2);
    expect(startColumns(standard).map((c) => c.id)).not.toContain('done');
    expect(startColumns(null)).toEqual([]);
  });

  it('names the column a schedule that names none starts in: the first that is not Incoming', () => {
    expect(defaultStartLabel(fakeWorkflow())).toBe('Scoping (the first stage)');
    const plain = fakeWorkflow({
      definition: { ...FAKE_DEFINITION, columns: FAKE_DEFINITION.columns.filter((column) => !column.incoming) },
    });
    expect(defaultStartLabel(plain)).toBe('Scoping (the first stage)');
    expect(defaultStartLabel(null)).toBe('The first stage');
  });
});

describe('a 409', () => {
  it("keeps the person's changed fields and takes the stored value of each other field", () => {
    const read = fakeSchedule(1, { title: 'Nightly', cron: '0 9 * * *', description: 'Mine', version: 3 });
    const stored = fakeSchedule(1, { title: 'Nightly', cron: '0 6 * * *', description: 'Theirs', version: 4 });
    const draft = { ...draftOf(read), title: 'Nightly run' };
    const rebased = rebaseDraft(draftOf(read), stored, draft);
    expect(rebased).toEqual({ ...draftOf(stored), title: 'Nightly run' });
    // The next save sends only the title, on the stored version: the other person's cron stays.
    expect(changesOf(stored, rebased)).toEqual({ title: 'Nightly run', version: 4 });
  });

  it("keeps the person's value of a field the other person changed too", () => {
    const read = fakeSchedule(1, { cron: '0 9 * * *', version: 3 });
    const stored = fakeSchedule(1, { cron: '0 6 * * *', version: 4 });
    const rebased = rebaseDraft(draftOf(read), stored, { ...draftOf(read), cron: '0 7 * * *' });
    expect(rebased.cron).toBe('0 7 * * *');
  });

  it('collides only on a field that both changed, to two values', () => {
    const read = fakeSchedule(1, { title: 'Nightly', cron: '0 9 * * *' });
    const mine = { ...draftOf(read), title: 'Mine' };
    expect(draftCollides(read, { ...read, paused: true, version: 2 }, mine)).toBe(false);
    expect(draftCollides(read, { ...read, cron: '0 6 * * *', version: 2 }, mine)).toBe(false);
    expect(draftCollides(read, { ...read, title: 'Mine', version: 2 }, mine)).toBe(false);
    expect(draftCollides(read, { ...read, title: 'Theirs', version: 2 }, mine)).toBe(true);
  });
});

describe('the list', () => {
  it('says a run in words, with its task', () => {
    const at = '2026-12-08T08:00:00Z';
    expect(runWords(null)).toBeNull();
    const task = (id: number) => `#${id} · Review`;
    expect(runWords({ due: at, at, outcome: 'created #12', task_id: 12 }, task)).toEqual({ sign: 'done', label: 'Made #12 · Review', taskId: 12 });
    expect(runWords({ due: at, at, outcome: 'created #12', task_id: null })?.label).toBe('Made a task');
    expect(runWords({ due: at, at, outcome: 'skipped: #12 still open', task_id: 12 }, task)).toEqual({
      sign: 'wait',
      label: 'Skipped, the last task is open',
      taskId: 12,
    });
    expect(runWords({ due: at, at, outcome: 'failed: no column review', task_id: null })).toEqual({
      sign: 'fail',
      label: 'Failed: no column review',
      taskId: null,
    });
    expect(runWords({ due: at, at, outcome: 'caught up', task_id: 3 })?.sign).toBeNull();
  });

  it('says why the service paused it, and nothing for a pause by hand', () => {
    expect(pausedWords({ paused: false, paused_reason: null })).toBeNull();
    expect(pausedWords({ paused: true, paused_reason: null })).toBeNull();
    expect(pausedWords({ paused: true, paused_reason: 'owner lost' })).toContain('no longer works on this project');
  });

  it('says a run to come by its day in the zone of the schedule: today, tomorrow, the day of the week, the date', () => {
    const now = Date.parse('2026-12-08T22:30:00Z');
    const words = (iso: string, zone = 'Europe/Paris') => dueWords(iso, zone, now, 'en-GB');
    expect(words('2026-12-08T22:45:00Z')).toBe('Today, 23:45');
    expect(words('2026-12-09T06:00:00Z')).toBe('Tomorrow, 07:00');
    // 23:30 in Paris is 07:30 of the next day in Tokyo.
    expect(words('2026-12-09T06:00:00Z', 'Asia/Tokyo')).toBe('Today, 15:00');
    expect(words('2026-12-10T06:00:00Z')).toBe('Thursday, 07:00');
    expect(words('2026-12-14T05:00:00Z')).toBe('Monday, 06:00');
    expect(words('2026-12-15T05:00:00Z')).toBe('15 Dec, 06:00');
    expect(words('2027-02-01T05:00:00Z')).toBe('1 Feb 2027, 06:00');
    expect(words('2026-12-09T06:00:00Z', 'Nowhere/Here')).toContain('UTC');
    expect(words('not a date')).toBe('not a date');
  });

  it('names the owner', () => {
    expect(ownerWords({ owner_id: 'p1', owner_name: 'Ada', owner_is_you: true })).toBe('You');
    expect(ownerWords({ owner_id: 'p1', owner_name: 'Ada', owner_is_you: false })).toBe('Ada');
    expect(ownerWords({ owner_id: 'p1', owner_name: null, owner_is_you: false })).toBe('A person');
  });

  it('shows a due time in the schedule zone', () => {
    expect(formatDue('2026-12-08T08:00:00Z', 'Europe/Paris', 'en-GB')).toContain('09:00');
    expect(formatDue('2026-12-08T08:00:00Z', 'UTC', 'en-GB')).toContain('08:00');
    expect(formatDue('not a date', 'UTC')).toBe('not a date');
    expect(formatDue('2026-12-08T08:00:00Z', 'Nowhere/Here', 'en-GB')).toContain('UTC');
  });

  it('sorts by project, then title, and keeps the newer copy', () => {
    const list = [
      fakeSchedule(1, { project_id: 4, title: 'b' }),
      fakeSchedule(2, { project_id: 3, title: 'z' }),
      fakeSchedule(3, { project_id: 4, title: 'a' }),
    ];
    expect(sortSchedules(list, [project(3, 'App'), project(4, 'Site')]).map((s) => s.id)).toEqual([2, 3, 1]);
    const newer = fakeSchedule(1, { title: 'new', version: 3 });
    const older = fakeSchedule(1, { title: 'old', version: 2 });
    expect(upsertSchedule([newer], older)[0].title).toBe('new');
    expect(upsertSchedule([older], newer)[0].title).toBe('new');
  });

  it('merges a full read: no older copy, no deleted schedule, and keeps one written after the read began', () => {
    const paused = fakeSchedule(1, { paused: true, version: 5 });
    const made = fakeSchedule(2, { title: 'made meanwhile', version: 1 });
    const left = fakeSchedule(3, { title: 'deleted elsewhere', version: 1 });
    const read = [fakeSchedule(1, { paused: false, version: 4 }), fakeSchedule(4, { version: 2 }), fakeSchedule(5, { version: 1 })];
    const merged = mergeScheduleList([paused, made, left], read, new Set([5]), (id) => id === 2);
    expect(merged.map((s) => s.id).sort()).toEqual([1, 2, 4]);
    expect(merged.find((s) => s.id === 1)?.paused).toBe(true);
    // The first read: the list as read, less the deleted ones.
    expect(mergeScheduleList(null, read, new Set([5]), () => false).map((s) => s.id)).toEqual([1, 4]);
  });

  it('lists the tasks it shows', () => {
    const at = '2026-12-08T08:00:00Z';
    const list = [
      fakeSchedule(1, { latest_task: 7, last_run: { due: at, at, outcome: 'skipped: #7 still open', task_id: 7 } }),
      fakeSchedule(2, { latest_task: null, last_run: null }),
    ];
    expect([...shownTaskIds(list)]).toEqual([7]);
  });

  it('refuses a file over 25 MB, or a schedule over 100 MB', () => {
    expect(scheduleFileRefusal([{ name: 'a', size: 26 * 1024 * 1024 }], 0)).toContain('at most 25 MB');
    expect(scheduleFileRefusal([{ name: 'a', size: 20 * 1024 * 1024 }], 90 * 1024 * 1024)).toContain('at most 100 MB');
    expect(scheduleFileRefusal([{ name: 'a', size: 10 }], 0)).toBeNull();
  });
});
