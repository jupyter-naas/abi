// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest';

import { moveRowFocus } from './row-focus';
import { upsertProject, type WorkspaceWork } from './workspace-work';
import { WorkApiError } from '@/lib/work/api';
import { ProjectRow, projectWriteError } from '@/app/workspace/[workspaceId]/work/projects/projects';
import { taskChangeReads } from '@/components/work/task-panel/use-task-detail';
import type { Project } from '@/lib/work/types';
import { mount } from '@/lib/testing/mount';
import { registerTestCatalog } from '@/i18n/testing';

registerTestCatalog();

afterEach(() => {
  document.body.innerHTML = '';
});

function project(id: number, name: string): Project {
  return {
    id,
    workspace_id: 'ws',
    name,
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
}

describe('moveRowFocus', () => {
  it('moves the focus down and up the rows, and stops at the ends', () => {
    document.body.innerHTML = '<ul id="l"><li><a href="#1" data-work-row>1</a></li><li><a href="#2" data-work-row>2</a></li></ul>';
    const root = document.getElementById('l');
    expect(moveRowFocus(root, 1, document.body)?.textContent).toBe('1');
    expect(moveRowFocus(root, 1, document.activeElement)?.textContent).toBe('2');
    expect(moveRowFocus(root, 1, document.activeElement)?.textContent).toBe('2');
    expect(moveRowFocus(root, -1, document.activeElement)?.textContent).toBe('1');
    expect(moveRowFocus(root, -1, document.body)?.textContent).toBe('2');
    expect(moveRowFocus(null, 1)).toBeNull();
  });
});

describe('upsertProject', () => {
  it('replaces by id or adds, in name order', () => {
    const list = [project(1, 'Beta'), project(2, 'delta')];
    expect(upsertProject(list, project(3, 'alpha')).map((p) => p.id)).toEqual([3, 1, 2]);
    expect(upsertProject(list, project(2, 'Aardvark')).map((p) => p.name)).toEqual(['Aardvark', 'Beta']);
  });
});

describe('ProjectRow', () => {
  it('says why a branch its tasks land on is not protected, and only then', async () => {
    const shared = { workspaceId: 'ws' } as WorkspaceWork;
    const project = { id: 1, name: 'web', workflow_id: null, allowed: ['GetProject'] } as unknown as Project;
    const row = (unprotected: string | null) =>
      mount(ProjectRow, { shared, project: { ...project, unprotected }, workflows: [] });
    const refused = await row('main in acme/web is not protected: Upgrade to GitHub Pro.');
    expect(document.querySelector('[role="status"]')?.textContent).toMatch(/Upgrade to GitHub Pro\..*tries again/);
    await refused.unmount();
    const held = await row(null);
    expect(document.querySelector('[role="status"]')).toBeNull();
    await held.unmount();
  });
});

describe('projectWriteError', () => {
  it('says a conflict, an invalid field, a refusal and a gone project', () => {
    expect(projectWriteError(new WorkApiError('conflict', 409, 'x', { version: 3 })).text).toMatch(/changed this project first/);
    expect(projectWriteError(new WorkApiError('invalid', 422, 'Too long', { field: 'name' }))).toEqual({
      field: 'name',
      text: 'Too long',
    });
    expect(projectWriteError(new WorkApiError('invalid', 422, 'No such workflow', { element: 'workflow_id' }))).toEqual({
      field: 'workflow_id',
      text: 'No such workflow',
    });
    expect(projectWriteError(new WorkApiError('forbidden', 403, 'x')).text).toBe('You may not change this project.');
    expect(projectWriteError(new WorkApiError('not_found', 404, 'x')).text).toBe('This project is gone.');
    expect(projectWriteError(new TypeError('Failed to fetch')).field).toBeNull();
  });
});

describe('taskChangeReads', () => {
  it('reads the task again when a change names it or its whole project', () => {
    const named = { workspace: 'ws', project: 4, documents: [{ collection: 'task_bodies', id: '7' }] };
    expect(taskChangeReads(named, 7, 4)).toBe(true);
    expect(taskChangeReads(named, 8, 4)).toBe(false);
    const all = { workspace: 'ws', project: 4, documents: [], all: true };
    expect(taskChangeReads(all, 8, 4)).toBe(true);
    expect(taskChangeReads(all, 8, 5)).toBe(false);
    // Not read yet: its project is not known.
    expect(taskChangeReads(all, 8, null)).toBe(false);
  });
});
