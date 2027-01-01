'use client';

/**
 * The task that a session was started for, as its board has it now: read when the page opens and each
 * time the agent comes to rest. Null: not read yet, or the person may not read it; then the page does not
 * say how the task goes on. What the session itself holds (its agent, the number of the task, the title
 * at the start) shows to each reader of the session.
 */
import { useEffect, useMemo, useState } from 'react';
import type { SignState } from '@/components/ui/state-sign';
import { useFeature } from '@/hooks/use-feature';
import { createWorkApi, type WorkApi } from '@/lib/work/api';
import { stageAt, workflowIndex, workflowOfTask } from '@/lib/work/board-model';
import { runsInOrder } from '@/lib/work/task-panel';
import type { TaskDetail } from '@/lib/work/types';
import { authFetch } from '@/stores/auth';

export interface SessionTask {
  id: number;
  title: string;
  /** Its stage, and the one after it; null where its workflow cannot be read. */
  stage: { label: string; next: string | null; at: number; total: number } | null;
  sign: SignState;
}

/** What the task itself is at: its newest agent in this stage says it. */
function signOfTask({ task, runs }: TaskDetail, final: boolean): SignState {
  if (final) return 'done';
  const run = runsInOrder(runs).find((each) => each.column === task.stage);
  if (run?.status === 'needs_you') return 'need';
  if (run?.status === 'failed') return 'fail';
  return run?.status === 'running' || run?.status === 'starting' ? 'run' : 'wait';
}

export function useSessionTask(workspaceId: string | null, taskId: number | null, atRest: boolean, api?: WorkApi): SessionTask | null {
  const offered = useFeature('work');
  const work = useMemo(() => api ?? createWorkApi(authFetch), [api]);
  const [read, setRead] = useState<SessionTask | null>(null);
  useEffect(() => {
    if (!offered || !workspaceId || taskId === null) return;
    const controller = new AbortController();
    const { signal } = controller;
    void (async () => {
      try {
        const [detail, workflows, projects] = await Promise.all([
          work.task(taskId, signal),
          work.workflows(workspaceId, signal).catch(() => null),
          work.projects(workspaceId, signal).catch(() => null),
        ]);
        if (signal.aborted) return;
        const { task } = detail;
        const byId = new Map((projects?.items ?? []).map((project) => [project.id, project]));
        const definition = workflowOfTask(task, workflowIndex(workflows?.items ?? []), byId)?.definition ?? null;
        const place = stageAt(definition, task.stage);
        const column = place ? definition!.columns[place.at] : null;
        setRead({
          id: task.id,
          title: task.title,
          stage: place && column ? { ...place, label: column.label, next: definition!.columns[place.at + 1]?.label ?? null } : null,
          sign: signOfTask(detail, column?.final ?? false),
        });
      } catch {
        // The person may not read it, or the board does not answer: what was read before stays.
      }
    })();
    return () => controller.abort();
  }, [atRest, offered, taskId, work, workspaceId]);
  return read?.id === taskId ? read : null;
}
