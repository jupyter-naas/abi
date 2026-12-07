'use client';

/**
 * /workspace/<id>/work/tasks/<task>: a task at full size (a link to share, the phone's task
 * screen). It reads the task with what the caller may do on it (`allowed`), and reads it
 * again when a change names it. The task panel's parts (notes, files, runs) come on top of
 * this read.
 */
import { useCallback, useEffect, useState } from 'react';
import { useParams } from 'next/navigation';
import { FileQuestion } from 'lucide-react';
import { Header } from '@/components/shell/header';
import { PageHeader } from '@/components/ui/page-header';
import { EmptyState } from '@/components/ui/empty-state';
import { Notice } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
import { useWorkEvents, useWorkspaceWork } from '@/components/work/workspace-work';
import { errorMessage, isWorkError } from '@/lib/work/api';
import { readsOf } from '@/lib/work/changes';
import { columnOf, workflowIndex, workflowOfTask } from '@/lib/work/board-model';
import type { BoardChange, TaskDetail } from '@/lib/work/types';
import '../../work.css';
import './task.css';

/**
 * Whether a change asks the task page to read its task again: the change names the task, or
 * says that its whole project changed (`all`).
 */
export function taskChangeReads(change: BoardChange, taskId: number, projectId: number | null): boolean {
  const what = readsOf(change);
  return what.tasks.has(taskId) || (projectId !== null && what.project === projectId);
}

export default function WorkTaskRoute() {
  const { taskId: raw } = useParams<{ taskId: string }>();
  const taskId = /^[1-9][0-9]{0,15}$/.test(raw ?? '') ? Number(raw) : null;
  const shared = useWorkspaceWork();
  const [detail, setDetail] = useState<TaskDetail | null>(null);
  const [error, setError] = useState<{ text: string; gone: boolean } | null>(null);
  const [reads, setReads] = useState(0);
  const reload = useCallback(() => setReads((n) => n + 1), []);
  const api = shared?.api ?? null;

  useEffect(() => {
    setDetail(null);
    setError(null);
  }, [taskId]);

  useEffect(() => {
    if (!api || taskId === null) return;
    const controller = new AbortController();
    api.task(taskId, controller.signal).then(
      (read) => {
        if (controller.signal.aborted) return;
        // An older read never replaces a newer one.
        setDetail((kept) => (kept && kept.task.version > read.task.version ? kept : read));
        setError(null);
      },
      (err: unknown) => {
        if (controller.signal.aborted) return;
        const gone = isWorkError(err, 'not_found') || isWorkError(err, 'forbidden');
        setError({ text: errorMessage(err), gone });
      },
    );
    return () => controller.abort();
  }, [api, taskId, reads]);

  useWorkEvents((event) => {
    if (event.type === 'sync') return reload();
    if (taskId !== null && taskChangeReads(event.change, taskId, detail?.task.project_id ?? null)) reload();
  });

  const task = detail?.task ?? null;

  if (!shared) return null;
  const project = task ? shared.projects?.find((p) => p.id === task.project_id) ?? null : null;
  const workflow = task
    ? workflowOfTask(task, workflowIndex(shared.workflows ?? []), new Map((shared.projects ?? []).map((p) => [p.id, p])))
    : null;
  const stage = task ? columnOf(workflow?.definition, task.stage)?.label ?? task.stage : null;

  return (
    <div className="work-page" data-testid="work-task">
      <Header title="Work" subtitle={task ? `#${task.id} ${task.title}` : undefined} />
      {taskId === null || error?.gone ? (
        <EmptyState
          className="work-task-gone"
          icon={<FileQuestion size={28} aria-hidden="true" />}
          title="This task is not here"
          description="It was deleted, or you may not see it."
        />
      ) : (
        <>
          <PageHeader
            className="work-page-header"
            title={task ? task.title : 'Task'}
            badge={task ? `#${task.id}` : undefined}
            description={task ? [project?.name, stage].filter(Boolean).join(' · ') : undefined}
          />
          <div className="work-page-body">
            {error && <Notice tone="error">{error.text}</Notice>}
            {!task && !error && <Loading label="Loading the task…" />}
            {task && (
              <section className="work-task-description" aria-label="Description">
                {task.description ? (
                  <p className="work-task-text">{task.description}</p>
                ) : (
                  <p className="work-task-none">No description.</p>
                )}
              </section>
            )}
          </div>
        </>
      )}
    </div>
  );
}
