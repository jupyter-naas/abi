import { describe, expect, it } from 'vitest';

import type { ChangeReads } from '@/lib/work/changes';
import type { Task, TaskState, WorkflowDefinition } from '@/lib/work/types';
import { changeKnown, mergeStates } from '../use-board';
import { moveChoices } from './move-dialog';

const task = (id: number, project_id = 1, version = 1) => ({ id, project_id, version }) as Task;
const state = (task_id: number, held: string | null = null): TaskState => ({ task_id, held, after: [], after_hold: null, runs: [] });
const reads = (extra: Partial<ChangeReads> = {}): ChangeReads => ({ projects: false, workflows: false, project: null, tasks: new Map(), ...extra });

describe("the board's reads", () => {
  it("replaces the states of the project read, and keeps the other projects'", () => {
    const tasks = new Map([
      [1, task(1, 1)],
      [2, task(2, 2)],
    ]);
    const kept = new Map([
      [1, state(1, 'Old.')],
      [2, state(2)],
    ]);
    const next = mergeStates(kept, { tasks: [], states: [state(3)] }, 1, tasks);
    expect([...next.keys()].sort()).toEqual([2, 3]);
    expect([...mergeStates(kept, { tasks: [], states: [state(3)] }, null, tasks).keys()]).toEqual([3]);
  });

  it('reads nothing for a change of cards the board already holds at that version', () => {
    const tasks = new Map([[1, task(1, 1, 3)]]);
    expect(changeKnown(reads({ tasks: new Map([[1, { version: 3, deleted: false }]]) }), tasks)).toBe(true);
    expect(changeKnown(reads({ tasks: new Map([[1, { version: 4, deleted: false }]]) }), tasks)).toBe(false);
    // Another document of the task (a run, a hold) gives no version: read it.
    expect(changeKnown(reads({ tasks: new Map([[1, { version: null, deleted: false }]]) }), tasks)).toBe(false);
    expect(changeKnown(reads({ tasks: new Map([[1, { version: 3, deleted: true }]]) }), tasks)).toBe(false);
    expect(changeKnown(reads({ tasks: new Map([[9, { version: 1, deleted: false }]]) }), tasks)).toBe(false);
    expect(changeKnown(reads({ project: 1 }), tasks)).toBe(false);
    expect(changeKnown(reads(), tasks)).toBe(false);
  });
});

describe('the "Move to…" choices', () => {
  const definition = {
    columns: [
      { id: 'ready', label: 'Ready', agents: [] },
      { id: 'build', label: 'Build', agents: [{ id: 'b', role: 'builds' }] },
      { id: 'qa', label: 'QA', agents: [] },
      { id: 'done', label: 'Done', agents: [], final: true },
    ],
    edges: [
      { from: 'ready', to: 'build', by: 'you' },
      { from: 'build', to: 'qa', by: 'agents' },
      { from: 'qa', to: 'done', by: 'you' },
    ],
  } as unknown as WorkflowDefinition;

  it('lists each column and refuses those the caller may not move to, with the reason', () => {
    const choices = moveChoices({ stage: 'qa' }, definition, ['MoveTask']);
    expect(choices.map((c) => [c.id, c.here, c.refused])).toEqual([
      ['ready', false, null],
      ['build', false, null],
      ['qa', true, null],
      ['done', false, 'This move approves a stage: you may not approve it.'],
    ]);
    expect(moveChoices({ stage: 'qa' }, definition, ['MoveTask', 'ApproveStage'])[3].refused).toBeNull();
    expect(moveChoices({ stage: 'ready' }, definition, ['MoveTask'])[1].refused).toBeNull();
    expect(moveChoices({ stage: 'qa' }, definition, null).every((c) => c.refused === 'You may not move this task.')).toBe(true);
    expect(moveChoices({ stage: 'qa' }, null, ['MoveTask'])).toEqual([]);
  });
});
