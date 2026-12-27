/**
 * The views of the Work section, in the order the sidebar (and the phone's list) shows them.
 * The one place to add a view (a page under `/work`): its path, and when it is the one open.
 */
import { msg, type Message } from '@/i18n/message';
import { parseBoardQuery } from '@/lib/work/board-model';
import {
  workCoordinatorsPath,
  workPath,
  workProjectsPath,
  workSchedulesPath,
  workWorkflowsPath,
  type WorkRoute,
} from './work-route';

export type WorkViewId = 'board' | 'list' | 'projects' | 'workflows' | 'schedules' | 'coordinators';

export interface WorkView {
  id: WorkViewId;
  label: Message;
  /** A lucide icon's name, for the section (`work-section.tsx` maps it). */
  icon: 'columns' | 'list' | 'folder' | 'workflow' | 'schedule' | 'coordinators';
  href: (workspaceId: string) => string;
  /** Whether the view is the page open. */
  isActive: (route: WorkRoute, search: URLSearchParams | string | null) => boolean;
}

const onBoard = (route: WorkRoute) => route.page === 'board';

export const WORK_VIEWS: readonly WorkView[] = [
  {
    id: 'board',
    label: msg('shell.sidebar.work.view.board'),
    icon: 'columns',
    // Named in the URL (it is the default): on a phone, `/work` with no query is the section list.
    href: (ws) => `${workPath(ws)}?view=columns`,
    isActive: (route, search) => onBoard(route) && parseBoardQuery(search).view === 'columns',
  },
  {
    id: 'list',
    label: msg('shell.sidebar.work.view.list'),
    icon: 'list',
    href: (ws) => workPath(ws, { view: 'list' }),
    isActive: (route, search) => onBoard(route) && parseBoardQuery(search).view === 'list',
  },
  {
    id: 'projects',
    label: msg('shell.sidebar.work.view.projects'),
    icon: 'folder',
    href: workProjectsPath,
    isActive: (route) => route.page === 'projects',
  },
  {
    id: 'workflows',
    label: msg('shell.sidebar.work.view.workflows'),
    icon: 'workflow',
    href: workWorkflowsPath,
    isActive: (route) => route.page === 'workflows' || route.page === 'workflow',
  },
  {
    id: 'schedules',
    label: msg('shell.sidebar.work.view.schedules'),
    icon: 'schedule',
    href: workSchedulesPath,
    isActive: (route) => route.page === 'schedules',
  },
  {
    // The person's own coordinators, their requests and their Master.
    id: 'coordinators',
    label: msg('shell.sidebar.work.view.coordinators'),
    icon: 'coordinators',
    href: (ws) => workCoordinatorsPath(ws),
    isActive: (route) => route.page === 'coordinators',
  },
];
