import { describe, expect, it } from 'vitest';

import type { Task, TaskState, WorkflowDefinition } from '@/lib/work/types';
import { inGroups, mergeNamedStates, mergeStates, replaceNamedTasks } from '../use-board';
import { moveChoices } from './move-dialog';

const task = (id: number, project_id = 1, version = 1) => ({ id, project_id, version }) as Task;
const state = (task_id: number, held: string | null = null): TaskState => ({ task_id, held, after: [], after_hold: null, runs: [] });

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

  it('replaces the states of the tasks read, and keeps the others\'', () => {
    const kept = new Map([
      [1, state(1, 'Held.')],
      [2, state(2, 'Held.')],
      [3, state(3)],
    ]);
    // Task 1 is read again with no hold; task 2 is named but not brought: it has no state now.
    const next = mergeNamedStates(kept, { states: [state(1)] }, [1, 2]);
    expect([...next.entries()].sort()).toEqual([
      [1, state(1)],
      [3, state(3)],
    ]);
  });

  it('merges the tasks read, and removes a named one the read does not bring', () => {
    const before = new Map([
      [1, task(1, 1, 3)],
      [2, task(2, 1, 1)],
      [3, task(3, 1, 1)],
      [4, task(4, 1, 1)],
    ]);
    // Task 4 changed (version 2) while the read ran: its copy stays.
    const map = new Map([...before, [4, task(4, 1, 2)]]);
    const next = replaceNamedTasks(map, [task(1, 1, 4)], before, [1, 2, 4, 9]);
    expect([...next.keys()].sort()).toEqual([1, 3, 4]);
    expect(next.get(1)?.version).toBe(4);
    // An older copy never replaces a newer one.
    expect(replaceNamedTasks(map, [task(1, 1, 2)], before, [1]).get(1)?.version).toBe(3);
  });

  it('reads at most the route\'s limit of tasks at once', () => {
    expect(inGroups([5, 1, 3], 2)).toEqual([[1, 3], [5]]);
    expect(inGroups([])).toEqual([]);
    expect(inGroups(Array.from({ length: 101 }, (_, i) => i + 1)).map((g) => g.length)).toEqual([100, 1]);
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
