// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { WorkApiError, type WorkApi } from '@/lib/work/api';
import { FAKE_DEFINITION, fakeDetail, fakeLanding, fakeTask } from '@/lib/work/work.testkit';
import type { TaskLandingState, WorkflowDefinition } from '@/lib/work/types';
import type { PanelState } from './panel-state';
import type { Read } from './use-changes';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test' }));

import { PullRequestCard } from './pull-request-card';

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
});

const DEFINITION: WorkflowDefinition = {
  ...FAKE_DEFINITION,
  columns: FAKE_DEFINITION.columns.map((column) => (column.id === 'done' ? { ...column, lands: true } : column)),
};

const NOTHING = 'Nothing to discard: the work service never built this task on a branch of its own.';

function setUp(discardLanding: () => Promise<unknown>) {
  const task = fakeTask(7, { stage: 'done' });
  const report = vi.fn();
  const panel = {
    api: { discardLanding } as unknown as WorkApi,
    workspaceId: 'ws-1',
    task,
    detail: fakeDetail(task),
    definition: DEFINITION,
    allowed: ['GetTask', 'LandTask'],
    tasks: null,
    needTasks: vi.fn(),
    reload: vi.fn(),
    report,
    done: vi.fn(),
    onOpen: vi.fn(),
  } satisfies PanelState;
  // Landing is off, and the task has no landing yet: the card offers Discard.
  const value: TaskLandingState = { task_id: 7, landing: null, pull_request: null, opening: false, starting: false, lands: false };
  const landing: Read<TaskLandingState> = { value, error: null, refused: false, loading: false, reload: vi.fn() };
  return { panel, landing, report };
}

async function discard(m: Mounted) {
  await m.click(m.host.querySelector('[data-testid="work-land-discard"]'));
  const sure = [...document.body.querySelectorAll('button')].find((b) => b.textContent?.trim() === 'Discard' && !b.dataset.testid);
  await m.click(sure ?? null);
  await m.flush();
}

describe('PullRequestCard: a refused Discard', () => {
  it('keeps the reason in the card, as the work service gave it', async () => {
    const refused = new WorkApiError('invalid', 422, NOTHING, { code: 'INVALID' });
    const { panel, landing, report } = setUp(vi.fn(async () => Promise.reject(refused)));
    mounted = await mount(PullRequestCard, { panel, landing });

    await discard(mounted);

    const notice = mounted.host.querySelector('[data-testid="work-land-refused"]');
    expect(notice?.textContent).toContain('Its work was not discarded');
    expect(notice?.textContent).toContain(NOTHING);
    expect(report).toHaveBeenCalledWith(refused, 'Its work was not discarded');
  });
});

describe('PullRequestCard: a task with nothing to land', () => {
  it('says so, not Landed, with no Land and no Retry', async () => {
    const { panel, landing } = setUp(vi.fn());
    const value: TaskLandingState = {
      ...landing.value!,
      lands: true,
      landing: fakeLanding(7, { status: 'landed', nothing: 'no_repository' }),
    };
    mounted = await mount(PullRequestCard, { panel, landing: { ...landing, value } });

    expect(mounted.host.querySelector('[data-testid="work-landing-status"]')?.textContent).toBe('Nothing to land');
    expect(mounted.host.querySelectorAll('button')).toHaveLength(0);
  });
});
