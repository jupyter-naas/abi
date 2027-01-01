// @vitest-environment jsdom
import { act, createElement } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { mount, type Mounted } from '@/lib/testing/mount';
import { WorkApiError, type WorkApi } from '@/lib/work/api';
import type { SyncReason } from '@/lib/work/changes';
import type { Project, ProjectList, WorkflowList } from '@/lib/work/types';
import { WorkspaceWorkProvider, useWorkspaceWork, type WorkspaceWork } from './workspace-work';

const follow = vi.hoisted(() => ({ onSync: null as null | ((reason: SyncReason) => void) }));

vi.mock('@/lib/work/changes', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/lib/work/changes')>();
  return {
    ...real,
    followChanges: vi.fn(({ onSync, signal }: { onSync: (reason: SyncReason) => void; signal: AbortSignal }) => {
      follow.onSync = onSync;
      return new Promise<void>((resolve) => signal.addEventListener('abort', () => resolve()));
    }),
  };
});

const PROJECT: Project = {
  id: 1,
  workspace_id: 'ws',
  name: 'Site',
  instructions: '',
  setup: '',
  use_workspace: false,
  use_organisation: false,
  workflow_id: null,
  pull_requests: false,
  issues: false,
  default_branch: null,
  repository: null,
  version: 1,
  allowed: [],
};

const down = () => new WorkApiError('unavailable', 503, 'Work is not available now. Try again.');

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  follow.onSync = null;
});

/** The provider with `api`, and the state its consumer last saw. */
async function render(api: Partial<WorkApi>) {
  const seen: { current: WorkspaceWork | null } = { current: null };
  function Consumer() {
    seen.current = useWorkspaceWork();
    return null;
  }
  function Tree() {
    return createElement(
      WorkspaceWorkProvider,
      { workspaceId: 'ws', enabled: true, api: api as WorkApi },
      createElement(Consumer),
    );
  }
  mounted = await mount(Tree, {});
  await mounted.flush();
  return seen;
}

async function sync() {
  await act(async () => follow.onSync?.('connect'));
  await mounted?.flush();
}

describe('WorkspaceWorkProvider', () => {
  it('keeps one error for the projects and one for the workflows', async () => {
    let workflowsFail = true;
    const api = {
      projects: vi.fn(async (): Promise<ProjectList> => ({ items: [PROJECT], allowed: [] })),
      workflows: vi.fn(async (): Promise<WorkflowList> => {
        if (workflowsFail) throw down();
        return { items: [], allowed: ['CreateWorkflow'] };
      }),
    };
    const seen = await render(api);
    expect(seen.current?.projects).toEqual([PROJECT]);
    // A failed workflows read is not the projects' error.
    expect(seen.current?.projectsError).toBeNull();
    expect(seen.current?.workflowsError).toMatch(/not available/);

    // A connect reads both again: the good projects read does not clear the workflows' error.
    await sync();
    expect(api.projects.mock.calls.length).toBeGreaterThanOrEqual(2);
    expect(seen.current?.projectsError).toBeNull();
    expect(seen.current?.workflowsError).toMatch(/not available/);
    expect(seen.current?.workflows).toBeNull();

    // A good workflows read clears its own error.
    workflowsFail = false;
    await sync();
    expect(seen.current?.workflowsError).toBeNull();
    expect(seen.current?.workflows).toEqual([]);
    expect(seen.current?.canCreateWorkflow).toBe(true);
  });

  it('forgets a deleted project at once, then reads the list again', async () => {
    const other = { ...PROJECT, id: 2, name: 'App' };
    let answer: (list: ProjectList) => void = () => {};
    const api = {
      projects: vi
        .fn<() => Promise<ProjectList>>()
        .mockResolvedValueOnce({ items: [PROJECT, other], allowed: ['CreateProject'] })
        .mockImplementation(() => new Promise((resolve) => (answer = resolve))),
      workflows: vi.fn(async (): Promise<WorkflowList> => ({ items: [], allowed: [] })),
    };
    const seen = await render(api);
    expect(seen.current?.projects).toEqual([other, PROJECT]);
    // A read that began before the delete still has the project: its answer comes too late to count.
    await act(async () => seen.current?.reload());
    const late = answer;
    await act(async () => seen.current?.forgetProject(1));
    expect(seen.current?.projects).toEqual([other]);
    expect(api.projects).toHaveBeenCalledTimes(3);
    await act(async () => late({ items: [PROJECT, other], allowed: [] }));
    expect(seen.current?.projects).toEqual([other]);
    await act(async () => answer({ items: [other], allowed: ['CreateProject'] }));
    expect(seen.current?.projects).toEqual([other]);
  });

  it('keeps the projects error until a good projects read', async () => {
    let projectsFail = true;
    const api = {
      projects: vi.fn(async (): Promise<ProjectList> => {
        if (projectsFail) throw down();
        return { items: [PROJECT], allowed: ['CreateProject'] };
      }),
      workflows: vi.fn(async (): Promise<WorkflowList> => ({ items: [], allowed: [] })),
    };
    const seen = await render(api);
    expect(seen.current?.projectsError).toMatch(/not available/);
    expect(seen.current?.workflowsError).toBeNull();
    projectsFail = false;
    await sync();
    expect(seen.current?.projectsError).toBeNull();
    expect(seen.current?.canCreateProject).toBe(true);
  });
});
