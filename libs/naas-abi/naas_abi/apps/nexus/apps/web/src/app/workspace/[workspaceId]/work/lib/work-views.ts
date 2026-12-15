/**
 * The views of the Work section, in the order the sidebar (and the phone's list) shows them.
 * The one place to add a view (a page under `/work`): its path, and when it is the one open.
 */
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
  label: string;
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
    label: 'Board',
    icon: 'columns',
    // Named in the URL (it is the default): on a phone, `/work` with no query is the section list.
    href: (ws) => `${workPath(ws)}?view=columns`,
    isActive: (route, search) => onBoard(route) && parseBoardQuery(search).view === 'columns',
  },
  {
    id: 'list',
    label: 'List',
    icon: 'list',
    href: (ws) => workPath(ws, { view: 'list' }),
    isActive: (route, search) => onBoard(route) && parseBoardQuery(search).view === 'list',
  },
  {
    id: 'projects',
    label: 'Projects',
    icon: 'folder',
    href: workProjectsPath,
    isActive: (route) => route.page === 'projects',
  },
  {
    id: 'workflows',
    label: 'Workflows',
    icon: 'workflow',
    href: workWorkflowsPath,
    isActive: (route) => route.page === 'workflows' || route.page === 'workflow',
  },
  {
    id: 'schedules',
    label: 'Schedules',
    icon: 'schedule',
    href: workSchedulesPath,
    isActive: (route) => route.page === 'schedules',
  },
  {
    // The person's own coordinators, their requests and their Master.
    id: 'coordinators',
    label: 'Coordinators',
    icon: 'coordinators',
    href: (ws) => workCoordinatorsPath(ws),
    isActive: (route) => route.page === 'coordinators',
  },
];
