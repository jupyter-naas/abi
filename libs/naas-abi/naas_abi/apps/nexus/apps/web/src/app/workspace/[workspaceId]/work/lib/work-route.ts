/**
 * The Work URL drives the phone's list-then-detail shell (and names each page).
 *
 *   /workspace/{id}/work                         → the board (desktop); the Work section list (phone)
 *   /workspace/{id}/work?view=list&project=2...  → the board, with its query (a detail on a phone)
 *   /workspace/{id}/work/tasks/{task}            → the task at full size
 *   /workspace/{id}/work/projects                → the projects
 *   /workspace/{id}/work/projects/{project}      → a project's settings
 *   /workspace/{id}/work/workflows               → the workflows
 *   /workspace/{id}/work/workflows/{workflow}    → the workflow editor
 *   /workspace/{id}/work/schedules               → the schedules
 *   /workspace/{id}/work/coordinators            → the coordinators panel (`?request=`, `?master-request=`)
 *
 * On a phone, `/work` with no board query is the section list (its views and projects);
 * every other Work URL is a detail with a back link (`workBack`).
 */
import { msg, translate } from '@/i18n/message';
import { boardQueryString, hasBoardQuery, type BoardQuery } from '@/lib/work/board-model';

export type WorkPage = 'board' | 'task' | 'projects' | 'project' | 'workflows' | 'workflow' | 'schedules' | 'coordinators';

export interface WorkRoute {
  isWorkRoute: boolean;
  /** The page; null for an unknown path under `/work` (Next shows its not-found page). */
  page: WorkPage | null;
  taskId: number | null;
  workflowId: number | null;
  projectId: number | null;
  /** A detail screen on a phone: anything but `/work` with no board query. */
  isDetail: boolean;
}

const NONE: WorkRoute = { isWorkRoute: false, page: null, taskId: null, workflowId: null, projectId: null, isDetail: false };

// The segments after `/work`, up to the query or the hash.
const WORK = /\/workspace\/[^/?#]+\/work(?=[/?#]|$)((?:\/[^/?#]*)*)/;

function id(segment: string | undefined): number | null {
  return segment && /^[1-9][0-9]{0,15}$/.test(segment) ? Number(segment) : null;
}

export function parseWorkRoute(
  pathname: string | null | undefined,
  search?: URLSearchParams | string | null,
): WorkRoute {
  const match = pathname ? WORK.exec(pathname) : null;
  if (!match) return NONE;
  const parts = match[1].split('/').filter(Boolean);
  if (parts.length === 0) {
    const query = search ?? (pathname?.includes('?') ? pathname.slice(pathname.indexOf('?') + 1).split('#')[0] : null);
    return { isWorkRoute: true, page: 'board', taskId: null, workflowId: null, projectId: null, isDetail: hasBoardQuery(query) };
  }
  const [first, second, ...rest] = parts;
  const detail = { isWorkRoute: true, taskId: null, workflowId: null, projectId: null, isDetail: true };
  if (first === 'tasks' && id(second) !== null && rest.length === 0) {
    return { ...detail, page: 'task', taskId: id(second) };
  }
  if (first === 'projects' && second === undefined) return { ...detail, page: 'projects' };
  if (first === 'workflows' && second === undefined) return { ...detail, page: 'workflows' };
  if (first === 'schedules' && second === undefined) return { ...detail, page: 'schedules' };
  if (first === 'coordinators' && second === undefined) return { ...detail, page: 'coordinators' };
  if (first === 'workflows' && id(second) !== null && rest.length === 0) {
    return { ...detail, page: 'workflow', workflowId: id(second) };
  }
  if (first === 'projects' && id(second) !== null && rest.length === 0) {
    return { ...detail, page: 'project', projectId: id(second) };
  }
  return { ...detail, page: null };
}

export function workPath(workspaceId: string, query: Partial<BoardQuery> = {}): string {
  const text = boardQueryString(query);
  return `/workspace/${workspaceId}/work${text ? `?${text}` : ''}`;
}

export function workTaskPath(workspaceId: string, taskId: number): string {
  return `/workspace/${workspaceId}/work/tasks/${taskId}`;
}

/**
 * Back to the board from a task at full size: its List view, the phone's board (`/work` with no
 * query is the phone's section list). The phone's back link (`workBack`), the panel's "Board"
 * link and its Esc go there.
 */
export function workTaskBackPath(workspaceId: string): string {
  return workPath(workspaceId, { view: 'list' });
}

export function workProjectsPath(workspaceId: string): string {
  return `/workspace/${workspaceId}/work/projects`;
}

export function workProjectPath(workspaceId: string, projectId: number): string {
  return `/workspace/${workspaceId}/work/projects/${projectId}`;
}

export function workWorkflowsPath(workspaceId: string): string {
  return `/workspace/${workspaceId}/work/workflows`;
}

export function workSchedulesPath(workspaceId: string): string {
  return `/workspace/${workspaceId}/work/schedules`;
}

/** The coordinators panel; `query` its part of the URL (`lib/work/coordinators.ts`). */
export function workCoordinatorsPath(workspaceId: string, query = ''): string {
  const search = query.replace(/^\?/, '');
  return `/workspace/${workspaceId}/work/coordinators${search ? `?${search}` : ''}`;
}

export function workWorkflowPath(workspaceId: string, workflowId: number): string {
  return `/workspace/${workspaceId}/work/workflows/${workflowId}`;
}

/**
 * Where a phone's back goes from a detail, and what it says: the board, the projects and the schedules go
 * back to the section list, a task to the board (its List view: the phone's), the editor to
 * the workflows, a project's settings to the projects. Null on the list itself.
 */
export function workBack(route: WorkRoute, workspaceId: string): { href: string; label: string } | null {
  if (!route.isWorkRoute || !route.isDetail) return null;
  if (route.page === 'task') return { href: workTaskBackPath(workspaceId), label: translate(msg('shell.sidebar.work.back.board')) };
  if (route.page === 'workflow') return { href: workWorkflowsPath(workspaceId), label: translate(msg('shell.sidebar.work.back.workflows')) };
  if (route.page === 'project') return { href: workProjectsPath(workspaceId), label: translate(msg('shell.sidebar.work.back.projects')) };
  return { href: workPath(workspaceId), label: translate(msg('shell.sidebar.work.back.work')) };
}
