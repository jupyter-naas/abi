// @vitest-environment jsdom
import { act, createElement } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { mount, type Mounted } from '@/lib/testing/mount';
import { WorkApiError, type WorkApi, type WorkClient } from '@/lib/work/api';
import type { BoardChange, ProjectList, WorkflowList } from '@/lib/work/types';
import { WorkspaceWorkProvider, useWorkspaceWork } from '../workspace-work';
import { PANEL_READ_DELAY_MS, useCoordinators, type CoordinatorsState } from './use-coordinators';

const follow = vi.hoisted(() => ({
  onChange: null as null | ((change: BoardChange) => void),
  onSync: null as null | ((reason: string) => void),
}));

vi.mock('@/lib/work/changes', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/lib/work/changes')>();
  return {
    ...real,
    followChanges: vi.fn(
      ({ onChange, onSync, signal }: { onChange: (c: BoardChange) => void; onSync: (r: string) => void; signal: AbortSignal }) => {
        follow.onChange = onChange;
        follow.onSync = onSync;
        return new Promise<void>((resolve) => signal.addEventListener('abort', () => resolve()));
      },
    ),
  };
});

vi.mock('@/stores/auth', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/stores/auth')>();
  return { ...real, authFetch: vi.fn(async () => Promise.reject(new Error('off'))) };
});

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  follow.onChange = null;
  follow.onSync = null;
});

/** The panel of a person, with `answers` by path (a path with no answer gives a 404). */
async function render(answers: Record<string, unknown>) {
  const reads: string[] = [];
  const get = vi.fn(async (path: string) => {
    const bare = path.split('?')[0];
    reads.push(bare);
    if (bare in answers) return answers[bare];
    throw new WorkApiError('not_found', 404, 'Not found');
  });
  const client = { get, put: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() } as unknown as WorkClient;
  const api = {
    client,
    projects: async (): Promise<ProjectList> => ({ items: [], allowed: [] }),
    workflows: async (): Promise<WorkflowList> => ({ items: [], allowed: [] }),
  } as unknown as WorkApi;
  const seen: { current: CoordinatorsState | null } = { current: null };
  function Consumer() {
    seen.current = useCoordinators(useWorkspaceWork());
    return null;
  }
  function Tree() {
    return createElement(WorkspaceWorkProvider, { workspaceId: 'ws', enabled: true, api }, createElement(Consumer));
  }
  mounted = await mount(Tree, {});
  await mounted.flush();
  return { seen, reads };
}

async function settle() {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, PANEL_READ_DELAY_MS + 20));
  });
  await mounted?.flush();
}

const ANSWERS = {
  '/coordinators': { items: [{ key: 'project:1', kind: 'project', label: 'Alpha', enabled: true, unread: 0 }] },
  '/coordinators/requests': { items: [] },
  '/masters/requests': { items: [] },
};

describe('useCoordinators', () => {
  it('shows the project and workspace coordinators when the person has no Master here', async () => {
    const { seen } = await render(ANSWERS);
    expect(seen.current?.coordinators?.map((c) => c.key)).toEqual(['project:1']);
    expect(seen.current?.master).toBe('none');
    expect(seen.current?.masterError).toBeNull();
    expect(seen.current?.masterRequests).toEqual([]);
    // Settings › Coordinators are for an organisation's admins: a refusal hides them.
    expect(seen.current?.canEditSettings).toBe(false);
  });

  it('reads only what a change names, and the changes within the delay once', async () => {
    const { seen, reads } = await render({ ...ANSWERS, '/settings/coordinators': { version: 1 } });
    expect(seen.current?.canEditSettings).toBe(true);
    const turn = seen.current?.chatTurn ?? 0;
    reads.length = 0;

    await act(async () => {
      follow.onChange?.({ workspace: 'ws', project: 1, documents: [{ collection: 'coordinator_log', id: 'project:1:usr_1' }] });
      follow.onChange?.({ workspace: 'ws', project: 1, documents: [{ collection: 'coordinator_log_reads', id: 'project:1:usr_1' }] });
      follow.onChange?.({ workspace: 'ws', project: 1, documents: [{ collection: 'task_cards', id: '4' }] });
    });
    await settle();
    expect(reads).toEqual(['/coordinators']);
    expect(seen.current?.chatTurn).toBe(turn + 1);

    reads.length = 0;
    await act(async () => {
      follow.onChange?.({
        workspace: 'ws',
        project: null,
        organisation: 'org-1',
        documents: [{ collection: 'master_requests', id: '8' }],
      });
    });
    await settle();
    expect(reads).toEqual(['/masters/requests']);
  });

  it('reads everything again after a reset of the stream', async () => {
    const { reads } = await render(ANSWERS);
    reads.length = 0;
    await act(async () => follow.onSync?.('reset'));
    await settle();
    expect([...reads].sort()).toEqual(['/coordinators', '/coordinators/requests', '/masters', '/masters/requests']);
  });
});
