import { describe, expect, it } from 'vitest';

import {
  changesOf,
  createInput,
  draftFieldOf,
  draftOf,
  draftProblems,
  emptyDraft,
  formatDue,
  ownerWords,
  pausedWords,
  runWords,
  scheduleFileRefusal,
  shownTaskIds,
  sortSchedules,
  startColumns,
  upsertSchedule,
  workflowOfDraft,
} from './schedules';
import { fakeSchedule, fakeWorkflow } from './testing';
import type { Project } from './types';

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
      target: 'release',
      new_branch: true,
      new_from: 'main',
      choice: { provider: 'claude-code', model: 'opus', effort: null },
    });
    // A base branch counts only with a new branch.
    expect(createInput({ ...full, newBranch: false }).new_from).toBeUndefined();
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
});

describe('the list', () => {
  it('says a run in words, with its task', () => {
    const at = '2026-12-08T08:00:00Z';
    expect(runWords(null)).toBeNull();
    expect(runWords({ due: at, at, outcome: 'created #12', task_id: 12 })).toEqual({ label: 'Created', tone: 'success', taskId: 12 });
    expect(runWords({ due: at, at, outcome: 'skipped: #12 still open', task_id: 12 })).toMatchObject({
      label: 'Skipped: the last task is still open',
      tone: 'warning',
      taskId: 12,
    });
    expect(runWords({ due: at, at, outcome: 'failed: no column review', task_id: null })).toMatchObject({
      label: 'Failed: no column review',
      tone: 'destructive',
    });
    expect(runWords({ due: at, at, outcome: 'caught up', task_id: 3 }).tone).toBe('neutral');
  });

  it('says why it is paused', () => {
    expect(pausedWords({ paused: false, paused_reason: null })).toBeNull();
    expect(pausedWords({ paused: true, paused_reason: null })).toBe('Paused');
    expect(pausedWords({ paused: true, paused_reason: 'owner lost' })).toContain('no longer works on this project');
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
