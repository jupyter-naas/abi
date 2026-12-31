'use client';

/**
 * The Work panel: "New task" for those who may make one, the views (`WORK_VIEWS`: Board,
 * Projects, Workflows, Schedules), then the workspace's projects. A project's row opens the board
 * of that project (in the view open, else the Board). On a phone, it is the Work list
 * (`workspace-layout.tsx`).
 */
import Link from 'next/link';
import { usePathname, useSearchParams } from 'next/navigation';
import { BotMessageSquare, CalendarClock, Columns3, Folder, Plus, Workflow as WorkflowIcon, type LucideIcon } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { useText } from '@/i18n/message';
import { useWorkspaceWork } from '@/components/work/workspace-work';
import { Notice } from '@/components/ui/notice';
import { Spinner } from '@/components/ui/spinner';
import { parseBoardQuery } from '@/lib/work/board-model';
import { may } from '@/lib/work/types';
import { parseWorkRoute, workPath } from '@/app/workspace/[workspaceId]/work/lib/work-route';
import { WORK_VIEWS, type WorkView } from '@/app/workspace/[workspaceId]/work/lib/work-views';
import '@/components/work/work.css';

const ICONS: Record<WorkView['icon'], LucideIcon> = {
  columns: Columns3,
  folder: Folder,
  workflow: WorkflowIcon,
  schedule: CalendarClock,
  coordinators: BotMessageSquare,
};

export function WorkSection() {
  const t = useTranslations('shell.sidebar.work');
  const text = useText();
  const shared = useWorkspaceWork();
  const pathname = usePathname();
  const params = useSearchParams();
  const search = params?.toString() ?? '';
  const route = parseWorkRoute(pathname, search);
  if (!shared) return null;
  const { workspaceId, projects, projectsError: error } = shared;
  const query = parseBoardQuery(route.page === 'board' ? search : '');
  const canCreateTask = (projects ?? []).some((project) => may(project.allowed, 'CreateTask'));
  // "New task" in the project open, when the caller may make one there.
  const openProject = projects?.find((project) => project.id === query.project);
  const newTaskProject = openProject && may(openProject.allowed, 'CreateTask') ? openProject.id : null;

  return (
    <div className="work-section" data-work-panel="">
      {canCreateTask && (
        <Link
          href={workPath(workspaceId, { ...query, project: newTaskProject, task: null, newTask: true })}
          className="shell-sidebar-home work-section-new"
          // The board has its own "New task" at its top: beside it, this one goes.
          data-on-board={route.page === 'board' ? '' : undefined}
          data-testid="work-new-task"
        >
          <Plus size={14} aria-hidden="true" />
          <span>{t('newTask')}</span>
        </Link>
      )}
      <nav className="work-section-group" aria-label={t('workViews')}>
        <p className="work-section-label">{t('views')}</p>
        {WORK_VIEWS.map((view) => {
          const Icon = ICONS[view.icon];
          const active = view.isActive(route, search);
          return (
            <Link
              key={view.id}
              href={view.href(workspaceId)}
              aria-current={active ? 'page' : undefined}
              className={`work-section-row${active ? ' is-active' : ''}`}
              data-work-view={view.id}
            >
              <Icon size={14} aria-hidden="true" />
              <span className="work-section-row-title">{text(view.label)}</span>
            </Link>
          );
        })}
      </nav>
      <section className="work-section-group" aria-label={t('projects')}>
        <p className="work-section-label">{t('projects')}</p>
        {error && (
          <Notice tone="error" className="work-section-notice">
            {error}
          </Notice>
        )}
        {projects === null && !error && (
          <div className="work-section-loading" role="status" aria-busy="true">
            <Spinner size={14} />
            {t('loadingProjects')}
          </div>
        )}
        {projects !== null && projects.length === 0 && <p className="work-section-empty">{t('noProject')}</p>}
        {projects?.map((project) => {
          const active = route.page === 'board' && query.project === project.id;
          return (
            <Link
              key={project.id}
              href={workPath(workspaceId, {
                view: route.page === 'board' ? query.view : 'columns',
                project: project.id,
              })}
              aria-current={active ? 'page' : undefined}
              className={`work-section-row${active ? ' is-active' : ''}`}
              data-project-id={project.id}
              title={project.name}
            >
              <Folder size={14} aria-hidden="true" />
              <span className="work-section-row-title">{project.name}</span>
            </Link>
          );
        })}
      </section>
    </div>
  );
}
