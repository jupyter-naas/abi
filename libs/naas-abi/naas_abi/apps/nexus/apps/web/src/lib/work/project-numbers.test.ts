// @vitest-environment jsdom
import { describe, expect, it } from 'vitest';
import { registerTestCatalog } from '@/i18n/testing';
import { filterTasks, DEFAULT_BOARD_QUERY, taskActions } from './board-model';
import { projectNumbers } from './project-numbers';
import { fakeTask, fakeWorkflow } from './work.testkit';
import type { Task } from './types';

registerTestCatalog();

const workflow = fakeWorkflow();
const allowed = { '1': ['MoveTask', 'StartRun', 'ApproveStage', 'LandTask'], '2': ['GetTask'] };
const context = {
  workflowOf: () => workflow,
  factsOf: (task: Task) => ({ state: null, allowed: taskActions(task, allowed), waiting: new Set(['session-1']) }),
};

describe('projectNumbers', () => {
  it('counts the open tasks: not the archived ones, not those in a final stage; a subtask counts', () => {
    const numbers = projectNumbers(
      [
        fakeTask(1, { stage: 'incoming' }),
        fakeTask(2, { stage: 'review', parent_id: 1 }),
        fakeTask(3, { stage: 'done' }),
        fakeTask(4, { stage: 'review', archived_at: '2026-12-02T00:00:00Z' }),
      ],
      context,
    );
    expect(numbers.get(1)?.open).toBe(2);
    expect(numbers.has(2)).toBe(false);
  });

  it('gives the newest change, a closed task too, and not an archived one', () => {
    const numbers = projectNumbers(
      [
        fakeTask(1, { updated_at: '2026-12-01T10:00:00+00:00' }),
        fakeTask(2, { stage: 'done', updated_at: '2026-12-01T12:30:00+01:00' }),
        fakeTask(3, { archived_at: '2026-12-02T00:00:00Z', updated_at: '2026-12-05T00:00:00Z' }),
      ],
      context,
    );
    expect(numbers.get(1)?.changed).toBe('2026-12-01T12:30:00+01:00');
  });

  it("counts what needs the reader as the board's filter does, for each project", () => {
    const stages = workflow.definition.columns.map((column) => column.id);
    const tasks = [1, 2].flatMap((project) =>
      stages.map((stage, at) => fakeTask(project * 100 + at, { project_id: project, stage, agents: at === 0 ? ['session-1'] : [] })),
    );
    const numbers = projectNumbers(tasks, context);
    for (const project of [1, 2]) {
      const shown = filterTasks(tasks, { ...DEFAULT_BOARD_QUERY, project, needs: true }, { me: null, ...context });
      expect(numbers.get(project)?.needs).toBe(shown.length);
    }
    expect(numbers.get(1)!.needs).toBeGreaterThan(numbers.get(2)!.needs);
  });
});
