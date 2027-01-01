// @vitest-environment jsdom
import { act, createElement, useState } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { WorkApiError, type WorkApi } from '@/lib/work/api';
import { FAKE_DEFINITION, fakeDetail, fakeEvent, fakeLanding, fakeTask } from '@/lib/work/work.testkit';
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

const WITH_PULL: WorkflowDefinition = { ...DEFINITION, columns: DEFINITION.columns.map((column) => (column.id === 'qa' ? { ...column, pull_request: true } : column)) };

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
    landsBy: DEFINITION,
    landsAfter: [] as number[],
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

describe('PullRequestCard: a landing that failed', () => {
  const failed = (stage: string): { panel: PanelState; landing: Read<TaskLandingState>; openPullRequest: ReturnType<typeof vi.fn> } => {
    const { panel, landing } = setUp(vi.fn());
    const openPullRequest = vi.fn(async () => landing.value!);
    const pull = { task_id: 7, number: null, url: null, repository: null, state: null, head: '', base: '', head_commit: null, mergeable: null, checks: [], read_at: null, reason: 'The host does not answer.', failed: true, held_reason: null };
    return {
      openPullRequest,
      panel: { ...panel, api: { openPullRequest } as unknown as WorkApi, task: fakeTask(7, { stage }), definition: WITH_PULL, landsBy: WITH_PULL },
      landing: { ...landing, value: { ...landing.value!, lands: true, landing: fakeLanding(7, { status: 'failed', error: 'The checks failed.' }), pull_request: pull as unknown as TaskLandingState['pull_request'] } },
    };
  };
  const ids = () => [...mounted!.host.querySelectorAll('button')].map((button) => button.dataset.testid);

  it('leaves Retry and the reason to the alert in the column that lands', async () => {
    const { panel, landing } = failed('done');
    mounted = await mount(PullRequestCard, { panel, landing });
    expect(ids()).toEqual([]);
    expect(mounted.host.textContent).not.toContain('The checks failed.');
  });

  it('opens the pull request again after the task went back, and says what happened last', async () => {
    const { panel, landing, openPullRequest } = failed('qa');
    mounted = await mount(PullRequestCard, { panel, landing });
    expect(mounted.host.textContent).toContain('The checks failed.');
    expect(ids()).toEqual(['work-pr-retry']);
    await mounted.click(mounted.host.querySelector('[data-testid="work-pr-retry"]'));
    await mounted.flush();
    expect(openPullRequest).toHaveBeenCalledWith(7);
  });
});

describe('PullRequestCard: a landing that failed before the task came back', () => {
  it('has Land, as there is no alert to try again from', async () => {
    const { panel, landing } = setUp(vi.fn());
    const history = [fakeEvent('m', { source: 'qa', target: 'done', at: '2026-12-02T10:00:00Z' })];
    const value = { ...landing.value!, lands: true, landing: fakeLanding(7, { status: 'failed', error: 'The checks failed.', ended_at: '2026-12-01T10:05:00Z' }) };
    mounted = await mount(PullRequestCard, { panel: { ...panel, detail: { ...panel.detail, history } }, landing: { ...landing, value } });
    expect([...mounted.host.querySelectorAll('button')].map((button) => button.dataset.testid)).toEqual(['work-land']);
    expect(mounted.host.textContent).toContain('The checks failed.');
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

describe('PullRequestCard: a task that comes after others', () => {
  const failed = fakeLanding(7, { status: 'failed', error: 'The checks failed.' });

  it('says what it waits for, with no Land and not the reason of before', async () => {
    const { panel, landing } = setUp(vi.fn());
    const value = { ...landing.value!, lands: true, landing: failed };
    mounted = await mount(PullRequestCard, { panel: { ...panel, landsAfter: [3, 5] }, landing: { ...landing, value } });
    expect(mounted.host.querySelector('[data-testid="work-landing-after"]')?.textContent).toBe('Waits for #3, #5, then it lands');
    expect(mounted.host.textContent).not.toContain('Did not land');
    expect(mounted.host.textContent).not.toContain('The checks failed.');
    expect(mounted.host.querySelectorAll('button')).toHaveLength(0);
  });

  it('says that a landing starts, not that the one of before failed', async () => {
    const { panel, landing } = setUp(vi.fn());
    const value = { ...landing.value!, lands: true, starting: true, landing: failed };
    mounted = await mount(PullRequestCard, { panel, landing: { ...landing, value } });
    expect(mounted.host.querySelector('[data-testid="work-landing"]')?.textContent).toContain('Starting');
    expect(mounted.host.textContent).not.toContain('Did not land');
  });
});

describe('PullRequestCard: a refused Land', () => {
  it('goes when the work lands', async () => {
    const refused = new WorkApiError('invalid', 422, 'The branch is behind.', { code: 'INVALID' });
    const { panel, landing } = setUp(vi.fn());
    const api = { land: vi.fn(async () => Promise.reject(refused)) } as unknown as WorkApi;
    let show: (landing: Read<TaskLandingState>) => void = () => undefined;
    const open = { ...landing, value: { ...landing.value!, lands: true } };
    const Card = () => {
      const [read, set] = useState(open);
      show = set;
      return createElement(PullRequestCard, { panel: { ...panel, api }, landing: read });
    };
    mounted = await mount(Card, {});
    await mounted.click(mounted.host.querySelector('[data-testid="work-land"]'));
    await mounted.flush();
    const notice = () => mounted!.host.querySelector('[data-testid="work-land-refused"]');
    expect(notice()?.textContent).toContain('The branch is behind.');
    // The read after the refusal says the same: the reason stays.
    await act(async () => show({ ...open, value: { ...open.value } }));
    expect(notice()).not.toBeNull();
    await act(async () => show({ ...open, value: { ...open.value, landing: fakeLanding(7, { status: 'landed' }) } }));
    expect(notice()).toBeNull();
  });
});
