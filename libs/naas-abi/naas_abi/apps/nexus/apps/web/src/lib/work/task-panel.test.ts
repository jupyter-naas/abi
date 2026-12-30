// @vitest-environment jsdom
import { describe, expect, it } from 'vitest';

import {
  afterCandidates,
  approvableEdges,
  approvingEdges,
  authorLabel,
  fileRefusal,
  formatSize,
  groupRuns,
  historyInOrder,
  historyText,
  isLiveRun,
  manualAgents,
  MAX_FILE_BYTES,
  notesInOrder,
  panelActions,
  personName,
  runsSummary,
  workspaceTasks,
} from './task-panel';
import { FAKE_DEFINITION, fakeEvent, fakeNote, fakeRun, fakeTask } from './work.testkit';
import type { WorkflowDefinition } from './types';
import { registerTestCatalog } from '@/i18n/testing';

registerTestCatalog();

const MB = 1024 * 1024;

describe('panelActions', () => {
  it('keeps every action of a task on the board', () => {
    expect(panelActions(['UpdateTask', 'DeleteTask'], fakeTask(1))).toEqual(['UpdateTask', 'DeleteTask']);
  });

  it('keeps only what an archived task takes: Unarchive, Delete, Stop and the reads', () => {
    const all = ['GetTask', 'UpdateTask', 'MoveTask', 'ApproveStage', 'AddNote', 'AddFile', 'LinkTasks', 'StartRun', 'StopRun', 'ArchiveTask', 'DeleteTask'];
    expect(panelActions(all, fakeTask(1, { archived_at: '2026-12-05T10:00:00Z' }))).toEqual(['GetTask', 'StopRun', 'ArchiveTask', 'DeleteTask']);
  });

  it('is null before the read', () => {
    expect(panelActions(null, fakeTask(1))).toBeNull();
  });
});

describe('workspaceTasks', () => {
  const tasks = new Map([[1, fakeTask(1)]]);
  it("gives the board's tasks only when the board read has no filter", () => {
    expect(workspaceTasks(tasks, { project: null, archived: false })).toBe(tasks);
    expect(workspaceTasks(tasks, { project: 2, archived: false })).toBeNull();
    expect(workspaceTasks(tasks, { project: null, archived: true })).toBeNull();
  });
});

describe('the file limits, before the upload', () => {
  it('refuses a file over 25 MB, and names it', () => {
    expect(fileRefusal([{ name: 'small.txt', size: 10 }, { name: 'video.mp4', size: 26 * MB }], 0)).toBe(
      'video.mp4 is 26 MB: a file can be at most 25 MB.',
    );
  });

  it('takes a file of exactly 25 MB', () => {
    expect(fileRefusal([{ name: 'a.bin', size: MAX_FILE_BYTES }], 0)).toBeNull();
  });

  it('refuses files that take the task over 100 MB', () => {
    expect(fileRefusal([{ name: 'a.bin', size: 20 * MB }], 90 * MB)).toBe(
      'The task would hold 110 MB of files: a task holds at most 100 MB.',
    );
  });

  it('writes sizes for people', () => {
    expect(formatSize(512)).toBe('512 B');
    expect(formatSize(3.4 * 1024)).toBe('3.4 KB');
    expect(formatSize(25 * MB)).toBe('25 MB');
  });
});

describe('Approve', () => {
  const targets = (allowed: string[] | null, definition: WorkflowDefinition | null, stage: string, lands?: boolean | null) =>
    approvableEdges(allowed, definition, { stage, lands }).map((edge) => edge.to);

  it("shows only for a column with a person's gate and a caller who holds ApproveStage", () => {
    expect(targets(['ApproveStage'], FAKE_DEFINITION, 'qa')).toEqual(['done']);
    expect(targets(['MoveTask', 'LandTask'], FAKE_DEFINITION, 'qa')).toEqual([]);
    expect(targets(null, FAKE_DEFINITION, 'qa')).toEqual([]);
    // Scoping → Review is the agents'.
    expect(targets(['ApproveStage'], FAKE_DEFINITION, 'scoping')).toEqual([]);
    // An agents' edge marked `approves` is not a person's to take.
    expect(targets(['ApproveStage'], FAKE_DEFINITION, 'review')).toEqual([]);
    expect(targets(['ApproveStage'], null, 'qa')).toEqual([]);
  });

  it('needs the right to land, not to approve, where the approval lands the task', () => {
    const landing: WorkflowDefinition = {
      ...FAKE_DEFINITION,
      columns: FAKE_DEFINITION.columns.map((column) => (column.id === 'done' ? { ...column, lands: true } : column)),
    };
    expect(targets(['MoveTask', 'LandTask'], landing, 'qa', true)).toEqual(['done']);
    expect(targets(['MoveTask', 'ApproveStage'], landing, 'qa', true)).toEqual([]);
    // Its landing is off: nothing merges, so it is an approval as any other.
    expect(targets(['MoveTask', 'LandTask'], landing, 'qa', false)).toEqual([]);
    expect(targets(['ApproveStage'], landing, 'qa', false)).toEqual(['done']);
  });

  it('gives the gates of the column', () => {
    expect(approvingEdges(FAKE_DEFINITION, 'qa').map((edge) => edge.to)).toEqual(['done']);
  });
});

describe('the column', () => {
  it('lists the agents that start by hand', () => {
    expect(manualAgents(FAKE_DEFINITION, 'review').map((a) => a.id)).toEqual(['helper']);
    expect(manualAgents(FAKE_DEFINITION, 'scoping')).toEqual([]);
  });
});

describe('who did it', () => {
  it('names the person, Work, or the agent', () => {
    expect(authorLabel(fakeNote(1), FAKE_DEFINITION)).toBe('Ada');
    expect(authorLabel(fakeEvent('a'), FAKE_DEFINITION)).toBe('Ada');
    expect(authorLabel(fakeNote(1, { author: 'work', by_id: null, by_name: null }), FAKE_DEFINITION)).toBe('Work');
    expect(authorLabel(fakeNote(1, { author: 'review', by_id: null, by_name: null }), FAKE_DEFINITION)).toBe('Reviewer');
    expect(authorLabel(fakeNote(1, { author: 'gone', by_id: null, by_name: null }), FAKE_DEFINITION)).toBe('gone');
  });

  it('says "You" for the reader\'s own lines', () => {
    expect(authorLabel(fakeNote(1, { by_you: true }), FAKE_DEFINITION)).toBe('You');
    expect(authorLabel(fakeEvent('a', { by_you: true, by_name: null }), FAKE_DEFINITION)).toBe('You');
  });

  it('never shows a principal id as a name', () => {
    const id = 'usr_01m99905m8j25p629teqnsa0cj';
    expect(authorLabel(fakeEvent('a', { by_id: id, by_name: id }), FAKE_DEFINITION)).toBe('A person');
    expect(authorLabel(fakeNote(1, { by_id: id, by_name: id }), FAKE_DEFINITION)).toBe('A person');
    expect(authorLabel(fakeNote(1, { by_id: id, by_name: null }), FAKE_DEFINITION)).toBe('A person');
    expect(authorLabel(fakeNote(1, { by_id: null, by_name: null }), FAKE_DEFINITION)).toBe('Someone');
    expect(personName(fakeEvent('a', { by_id: id, by_name: id }))).toBeNull();
    expect(personName(fakeEvent('a'))).toBe('Ada');
  });

  it('keeps the agent and Work when their id is given as their name', () => {
    expect(authorLabel(fakeNote(1, { author: 'work', by_id: 'work', by_name: 'work' }), FAKE_DEFINITION)).toBe('Work');
    expect(authorLabel(fakeEvent('a', { author: 'review', by_id: 'work', by_name: 'work' }), FAKE_DEFINITION)).toBe('Reviewer');
  });

  it('says what a line of the history did, with the column labels', () => {
    expect(historyText(fakeEvent('a'), FAKE_DEFINITION)).toBe('moved it from Incoming to Scoping');
    expect(historyText(fakeEvent('b', { kind: 'edited', field: 'description' }), FAKE_DEFINITION)).toBe('edited the description');
    expect(historyText(fakeEvent('c', { kind: 'archived' }), FAKE_DEFINITION)).toBe('archived it');
  });

  it('puts notes newest last, and history newest first', () => {
    const notes = [fakeNote(2, { created_at: '2026-12-02T00:00:00Z' }), fakeNote(1, { created_at: '2026-12-01T00:00:00Z' })];
    expect(notesInOrder(notes).map((n) => n.id)).toEqual([1, 2]);
    const events = [fakeEvent('old', { at: '2026-12-01T00:00:00Z' }), fakeEvent('new', { at: '2026-12-03T00:00:00Z' })];
    expect(historyInOrder(events).map((e) => e.id)).toEqual(['new', 'old']);
    // The same time: the later one the work service gave (oldest first) is the newer.
    const same = [fakeEvent('first', { at: '2026-12-01T00:00:00Z' }), fakeEvent('second', { at: '2026-12-01T00:00:00Z' })];
    expect(historyInOrder(same).map((e) => e.id)).toEqual(['second', 'first']);
  });
});

describe('the runs', () => {
  const runs = [
    fakeRun('a', { column: 'scoping', started_at: '2026-12-01T10:00:00Z' }),
    fakeRun('b', { column: 'review', agent: 'review', started_at: '2026-12-02T10:00:00Z' }),
    fakeRun('c', { column: 'scoping', started_at: '2026-12-03T10:00:00Z', status: 'running' }),
  ];

  it('groups them by column, newest first, the column of the newest run first', () => {
    const groups = groupRuns(runs, FAKE_DEFINITION);
    expect(groups.map((g) => [g.label, g.runs.map((r) => r.id)])).toEqual([
      ['Scoping', ['c', 'a']],
      ['Review', ['b']],
    ]);
  });

  it('keeps a column the workflow no longer has, by its id', () => {
    expect(groupRuns([fakeRun('x', { column: 'gone' })], FAKE_DEFINITION)[0].label).toBe('gone');
  });

  it('knows the live ones, and sums them up for the header', () => {
    expect(isLiveRun(fakeRun('l', { status: 'needs_you' }))).toBe(true);
    expect(isLiveRun(fakeRun('e', { status: 'stopped' }))).toBe(false);
    expect(runsSummary(runs)).toEqual({ label: '1 agent runs', tone: 'info' });
    expect(runsSummary([fakeRun('n', { status: 'needs_you' })])).toEqual({ label: 'Needs you', tone: 'warning' });
    expect(runsSummary([fakeRun('f', { status: 'failed' })])).toEqual({ label: 'Last run: did not start', tone: 'destructive' });
    expect(runsSummary([])).toBeNull();
    // One that waits for a free place starts by itself: it is live, and does not count as an agent that runs.
    const waiting = fakeRun('w', { status: 'waiting', ahead: 2 });
    expect(isLiveRun(waiting)).toBe(true);
    expect(runsSummary([waiting])).toEqual({ label: 'Waiting for a free place', tone: 'neutral' });
    expect(runsSummary([waiting, fakeRun('r', { status: 'running' })])).toEqual({ label: '1 agent runs', tone: 'info' });
  });
});

describe('"comes after"', () => {
  it('offers the top-level tasks it does not come after yet, that the search finds', () => {
    const tasks = [
      fakeTask(1, { title: 'Write the spec' }),
      fakeTask(2, { title: 'Ship the spec' }),
      fakeTask(3, { title: 'Spec subtask', parent_id: 2 }),
      fakeTask(4, { title: 'Old spec', archived_at: '2026-11-01T00:00:00Z' }),
      fakeTask(7, { title: 'This spec' }),
    ];
    const self = fakeTask(7);
    expect(afterCandidates(tasks, self, [{ other_id: 1 }], 'spec').map((t) => t.id)).toEqual([2]);
    expect(afterCandidates(tasks, self, [], '#1').map((t) => t.id)).toEqual([1]);
    expect(afterCandidates(tasks, self, [], '').map((t) => t.id)).toEqual([2, 1]);
  });
});
