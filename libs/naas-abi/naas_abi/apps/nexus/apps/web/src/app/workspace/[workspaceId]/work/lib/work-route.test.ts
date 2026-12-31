// @vitest-environment jsdom
import { describe, expect, it } from 'vitest';

import {
  parseWorkRoute,
  workBack,
  workCoordinatorsPath,
  workPath,
  workProjectPath,
  workProjectsPath,
  workSchedulesPath,
  workTaskPath,
  workWorkflowPath,
  workWorkflowsPath,
} from './work-route';
import { WORK_VIEWS } from './work-views';
import { registerTestCatalog } from '@/i18n/testing';

registerTestCatalog();

const WS = 'ws1';

describe('parseWorkRoute', () => {
  it('is no Work route elsewhere', () => {
    for (const path of ['/workspace/ws1/tasks', '/workspace/ws1/workflows', '/workspace/ws1/workbench', '/work', null, undefined]) {
      expect(parseWorkRoute(path).isWorkRoute).toBe(false);
    }
  });

  it('makes /work with no query the phone list, and the board with a query a detail', () => {
    expect(parseWorkRoute('/workspace/ws1/work')).toEqual({
      isWorkRoute: true,
      page: 'board',
      taskId: null,
      workflowId: null,
      projectId: null,
      isDetail: false,
    });
    expect(parseWorkRoute('/workspace/ws1/work', '')).toMatchObject({ page: 'board', isDetail: false });
    expect(parseWorkRoute('/workspace/ws1/work/')).toMatchObject({ page: 'board', isDetail: false });
    expect(parseWorkRoute('/workspace/ws1/work', 'view=list')).toMatchObject({ page: 'board', isDetail: true });
    expect(parseWorkRoute('/workspace/ws1/work', new URLSearchParams('project=2'))).toMatchObject({ isDetail: true });
    expect(parseWorkRoute('/workspace/ws1/work?view=columns')).toMatchObject({ page: 'board', isDetail: true });
    // A key the board does not read is no detail.
    expect(parseWorkRoute('/workspace/ws1/work', 'utm=1')).toMatchObject({ isDetail: false });
  });

  it('reads the task, the projects, the workflows and a workflow as details', () => {
    expect(parseWorkRoute('/workspace/ws1/work/tasks/12')).toEqual({
      isWorkRoute: true,
      page: 'task',
      taskId: 12,
      workflowId: null,
      projectId: null,
      isDetail: true,
    });
    expect(parseWorkRoute('/workspace/ws1/work/projects')).toMatchObject({ page: 'projects', isDetail: true });
    expect(parseWorkRoute('/workspace/ws1/work/projects/4')).toMatchObject({ page: 'project', projectId: 4, isDetail: true });
    expect(parseWorkRoute('/workspace/ws1/work/workflows')).toMatchObject({ page: 'workflows', isDetail: true });
    expect(parseWorkRoute('/workspace/ws1/work/workflows/3')).toMatchObject({
      page: 'workflow',
      workflowId: 3,
      isDetail: true,
    });
    expect(parseWorkRoute('/org/acme/workspace/ws1/work/tasks/7?x=1')).toMatchObject({ page: 'task', taskId: 7 });
  });

  it('gives no page for an unknown path or a bad id, still a detail', () => {
    for (const path of [
      '/workspace/ws1/work/tasks',
      '/workspace/ws1/work/tasks/0',
      '/workspace/ws1/work/tasks/abc',
      '/workspace/ws1/work/tasks/12/notes',
      '/workspace/ws1/work/workflows/x',
      '/workspace/ws1/work/projects/0',
      '/workspace/ws1/work/projects/4/tasks',
      '/workspace/ws1/work/nothing',
    ]) {
      expect(parseWorkRoute(path)).toMatchObject({ isWorkRoute: true, page: null, isDetail: true, taskId: null });
    }
  });
});

describe('Work paths', () => {
  it('builds each page path', () => {
    expect(workPath(WS)).toBe('/workspace/ws1/work');
    expect(workPath(WS, { view: 'list', project: 4, newTask: true })).toBe('/workspace/ws1/work?view=list&project=4&new=1');
    expect(workTaskPath(WS, 12)).toBe('/workspace/ws1/work/tasks/12');
    expect(workProjectsPath(WS)).toBe('/workspace/ws1/work/projects');
    expect(workProjectPath(WS, 4)).toBe('/workspace/ws1/work/projects/4');
    expect(workWorkflowsPath(WS)).toBe('/workspace/ws1/work/workflows');
    expect(workWorkflowPath(WS, 3)).toBe('/workspace/ws1/work/workflows/3');
    expect(workSchedulesPath(WS)).toBe('/workspace/ws1/work/schedules');
    expect(workCoordinatorsPath(WS)).toBe('/workspace/ws1/work/coordinators');
    expect(workCoordinatorsPath(WS, 'request=7')).toBe('/workspace/ws1/work/coordinators?request=7');
    expect(workCoordinatorsPath(WS, '?tab=master')).toBe('/workspace/ws1/work/coordinators?tab=master');
  });

  it('parses what it builds', () => {
    expect(parseWorkRoute(workTaskPath(WS, 9))).toMatchObject({ page: 'task', taskId: 9 });
    expect(parseWorkRoute(workWorkflowPath(WS, 5))).toMatchObject({ page: 'workflow', workflowId: 5 });
    expect(parseWorkRoute(workProjectPath(WS, 6))).toMatchObject({ page: 'project', projectId: 6 });
    expect(parseWorkRoute(workSchedulesPath(WS))).toMatchObject({ page: 'schedules', isDetail: true });
    expect(parseWorkRoute('/workspace/ws1/work/schedules/3')).toMatchObject({ page: null });
    expect(parseWorkRoute(workCoordinatorsPath(WS), 'request=7')).toMatchObject({ page: 'coordinators', isDetail: true });
    expect(parseWorkRoute('/workspace/ws1/work/coordinators/3')).toMatchObject({ page: null });
  });
});

describe('workBack', () => {
  it('has no back on the list', () => {
    expect(workBack(parseWorkRoute('/workspace/ws1/work'), WS)).toBeNull();
    expect(workBack(parseWorkRoute('/workspace/ws1/chat'), WS)).toBeNull();
  });

  it('sends a task to the board, a workflow to the workflows, a project to the projects, the rest to Work', () => {
    expect(workBack(parseWorkRoute('/workspace/ws1/work/tasks/12'), WS)).toEqual({
      href: '/workspace/ws1/work?view=list',
      label: 'Back to the board',
    });
    expect(workBack(parseWorkRoute('/workspace/ws1/work/workflows/3'), WS)).toEqual({
      href: '/workspace/ws1/work/workflows',
      label: 'Back to workflows',
    });
    expect(workBack(parseWorkRoute('/workspace/ws1/work/projects/4'), WS)).toEqual({
      href: '/workspace/ws1/work/projects',
      label: 'Back to projects',
    });
    for (const path of [
      '/workspace/ws1/work/projects',
      '/workspace/ws1/work/workflows',
      '/workspace/ws1/work/schedules',
      '/workspace/ws1/work/coordinators',
      '/workspace/ws1/work?view=list',
    ]) {
      expect(workBack(parseWorkRoute(path), WS)).toEqual({ href: '/workspace/ws1/work', label: 'Back to Work' });
    }
  });
});

describe('WORK_VIEWS', () => {
  it('lists Board, Projects, Workflows, Schedules and Coordinators', () => {
    expect(WORK_VIEWS.map((v) => v.id)).toEqual(['board', 'projects', 'workflows', 'schedules', 'coordinators']);
  });

  it('opens each view as a detail on a phone', () => {
    for (const view of WORK_VIEWS) {
      const href = view.href(WS);
      const [path, search] = href.split('?');
      expect(parseWorkRoute(path, search ?? '').isDetail).toBe(true);
    }
  });

  it('marks the view open, and only it', () => {
    const active = (path: string, search = '') =>
      WORK_VIEWS.filter((v) => v.isActive(parseWorkRoute(path, search), search)).map((v) => v.id);
    expect(active('/workspace/ws1/work', 'view=columns')).toEqual(['board']);
    expect(active('/workspace/ws1/work', 'view=list&project=2')).toEqual(['board']);
    expect(active('/workspace/ws1/work/projects')).toEqual(['projects']);
    expect(active('/workspace/ws1/work/projects/4')).toEqual(['projects']);
    expect(active('/workspace/ws1/work/workflows/3')).toEqual(['workflows']);
    expect(active('/workspace/ws1/work/schedules')).toEqual(['schedules']);
    expect(active('/workspace/ws1/work/coordinators', 'tab=master')).toEqual(['coordinators']);
    expect(active('/workspace/ws1/work/tasks/3')).toEqual(['board']);
  });
});
