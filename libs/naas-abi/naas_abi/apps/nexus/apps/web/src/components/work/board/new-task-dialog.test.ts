// @vitest-environment jsdom
/** "New task" in a column of the board: the task starts in that column, in a project that has it. */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import type { WorkApi } from '@/lib/work/api';
import { mergedColumns } from '@/lib/work/board-model';
import type { Project, Workflow } from '@/lib/work/types';
import { FAKE_DEFINITION, fakeProject, fakeTask, fakeWorkflow } from '@/lib/work/work.testkit';
import { NewTaskDialog, startStage } from './new-task-dialog';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test' }));

/** Standard has Review; Short does not. */
const STANDARD = fakeWorkflow();
const SHORT = fakeWorkflow({
  id: 2,
  name: 'Short',
  default: false,
  definition: { columns: FAKE_DEFINITION.columns.filter((column) => column.id === 'incoming' || column.id === 'done'), edges: [] },
});
const ADS = fakeProject(1, { name: 'Ads', workflow_id: 2 });
const SHOP = fakeProject(2, { name: 'Shop', workflow_id: 1 });
const workflowOf = (project: Project): Workflow => (project.workflow_id === 2 ? SHORT : STANDARD);
const columnOf = (label: string) => mergedColumns([STANDARD, SHORT]).find((column) => column.label === label)!;

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
});

async function make(project: number | null, column: string | null) {
  const createTask = vi.fn(async () => fakeTask(9));
  mounted = await mount(NewTaskDialog, {
    api: { createTask } as unknown as WorkApi,
    projects: [ADS, SHOP],
    project,
    column: column === null ? null : columnOf(column),
    workflowOf,
    onCreated: vi.fn(),
    onClose: vi.fn(),
  });
  await mounted.type(document.querySelector('input:not([type="file"])'), 'A new page');
  await mounted.click(document.querySelector('[data-testid="work-new-task-create"]'));
  await mounted.flush();
  return createTask.mock.calls[0] as unknown as [number, { stage?: string }];
}

describe('the project a new task of a column starts with', () => {
  it('is one whose workflow has the column, and the task starts there', async () => {
    // Ads is the first by name, and has no Review.
    const [project, task] = await make(null, 'Review');
    expect(project).toBe(SHOP.id);
    expect(task.stage).toBe('review');
  });

  it('is the one of the filter when it has the column, and not when it has none', async () => {
    expect(await make(SHOP.id, 'Incoming')).toMatchObject([SHOP.id, { stage: 'incoming' }]);
    await mounted!.unmount();
    expect(await make(ADS.id, 'Review')).toMatchObject([SHOP.id, { stage: 'review' }]);
  });

  it('is the one of the filter, else the first, with no column', async () => {
    const [project, task] = await make(null, null);
    expect(project).toBe(ADS.id);
    expect(task.stage).toBeUndefined();
    await mounted!.unmount();
    expect((await make(SHOP.id, null))[0]).toBe(SHOP.id);
  });

  it('starts at no final column', () => {
    expect(startStage(SHOP, columnOf('Done'), workflowOf)).toBeNull();
    expect(startStage(ADS, columnOf('Review'), workflowOf)).toBeNull();
    expect(startStage(SHOP, columnOf('QA'), workflowOf)).toBe('qa');
  });
});
