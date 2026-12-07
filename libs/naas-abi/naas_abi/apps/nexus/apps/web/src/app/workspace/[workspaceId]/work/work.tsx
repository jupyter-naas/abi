'use client';

/**
 * /workspace/<id>/work: the board. Its query (`lib/work/board-model.ts`) says the view, the
 * project and the filters. The tasks are read with `useBoard` and kept up to date by the
 * workspace's changes. This page lists them in rank order, with the reason a task waits for
 * you; the columns, the drag and the task panel come on top of the same data.
 *
 * On a phone, `/work` with no query is the Work list (`workspace-layout.tsx`); with a query it
 * is this page.
 */
import { useEffect, useMemo, useRef } from 'react';
import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { Kanban } from 'lucide-react';
import { Header } from '@/components/shell/header';
import { PageHeader } from '@/components/ui/page-header';
import { EmptyState } from '@/components/ui/empty-state';
import { Notice } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
import { useWorkspaceWork } from '@/components/work/workspace-work';
import { useBoard } from '@/components/work/use-board';
import { useShortcuts } from '@/components/work/work-shortcuts';
import { moveRowFocus } from '@/components/work/row-focus';
import { BoardSidePanel } from '@/components/work/task-panel/board-side-panel';
import { rememberBoardOrder } from '@/lib/work/board-order';
import { workspaceTasks } from '@/lib/work/task-panel';
import { useAuthStore } from '@/stores/auth';
import {
  columnOf,
  filterTasks,
  needsYou,
  parseBoardQuery,
  workflowIndex,
  workflowOfTask,
} from '@/lib/work/board-model';
import { workPath } from './lib/work-route';
import './work.css';

export default function WorkBoardRoute() {
  const params = useSearchParams();
  const query = parseBoardQuery(params?.toString() ?? '');
  const shared = useWorkspaceWork();
  const me = useAuthStore((s) => s.user?.id ?? null);
  const board = useBoard(shared, { projectId: query.project, archived: query.archived });
  const list = useRef<HTMLUListElement>(null);

  const projects = shared?.projects ?? null;
  const project = projects?.find((p) => p.id === query.project) ?? null;
  const index = useMemo(() => workflowIndex(shared?.workflows ?? []), [shared?.workflows]);
  const projectById = useMemo(() => new Map((projects ?? []).map((p) => [p.id, p])), [projects]);
  const workflowOf = useMemo(
    () => (task: Parameters<typeof workflowOfTask>[0]) => workflowOfTask(task, index, projectById),
    [index, projectById],
  );
  const tasks = useMemo(
    () => filterTasks(board.tasks.values(), query, { me, workflowOf }),
    // The query's parts, not its object (a new one on each render).
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [board.tasks, me, workflowOf, query.project, query.mine, query.needs, query.hideDone, query.archived, query.q],
  );

  // The board's visible order: the task panel's `[` and `]` (here and at full size).
  const order = useMemo(() => tasks.map((task) => task.id), [tasks]);
  const workspaceId = shared?.workspaceId ?? null;
  useEffect(() => {
    if (workspaceId && !board.loading) rememberBoardOrder(workspaceId, order);
  }, [board.loading, order, workspaceId]);

  useShortcuts([
    { keys: ['j'], label: 'Next task', group: 'Board', run: () => moveRowFocus(list.current, 1, document.activeElement) },
    { keys: ['k'], label: 'Previous task', group: 'Board', run: () => moveRowFocus(list.current, -1, document.activeElement) },
  ]);

  const title = project?.name ?? 'All projects';
  if (!shared) return null;

  return (
    <div className="work-page" data-testid="work-board">
      <Header title="Work" subtitle={title} />
      <PageHeader
        className="work-page-header"
        title={title}
        badge={board.loading ? undefined : `${tasks.length} ${tasks.length === 1 ? 'task' : 'tasks'}`}
        description={query.archived ? 'Archived tasks' : undefined}
      />
      <div className="work-board-split">
        <div className="work-page-body">
          {board.error && <Notice tone="error">{board.error}</Notice>}
          {board.loading && !board.error && <Loading label="Loading the board…" />}
          {!board.loading && !board.error && tasks.length === 0 && (
            <EmptyState
              framed
              icon={<Kanban size={28} aria-hidden="true" />}
              title={board.tasks.size === 0 ? 'No task yet' : 'No task matches the filters'}
              description={board.tasks.size === 0 ? 'A task starts in its workflow’s first column.' : undefined}
            />
          )}
          {tasks.length > 0 && (
            <ul ref={list} className="work-board-list" aria-label="Tasks">
              {tasks.map((task) => {
                const definition = workflowOf(task)?.definition;
                const waits = needsYou(task, definition);
                return (
                  <li key={task.id}>
                    <Link
                      href={workPath(shared.workspaceId, { ...query, task: task.id, newTask: false })}
                      // The panel changes `task` in place (open, close, `[` and `]`): Back leaves the board.
                      replace
                      scroll={false}
                      className="work-board-row"
                      data-work-row=""
                      data-task-id={task.id}
                    >
                      <span className="work-board-row-id">#{task.id}</span>
                      <span className="work-board-row-title">{task.title}</span>
                      {waits && <span className="work-board-row-waits">{waits.text}</span>}
                      <span className="work-board-row-stage">{columnOf(definition, task.stage)?.label ?? task.stage}</span>
                    </Link>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
        <BoardSidePanel order={order} tasks={workspaceTasks(board.tasks, query)} />
      </div>
    </div>
  );
}
