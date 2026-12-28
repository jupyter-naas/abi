'use client';

/** The task's subtasks, read only: each with its column. A click opens it in the panel. */
import { useEffect } from 'react';
import { useTranslations } from 'next-intl';
import { columnOf } from '@/lib/work/board-model';
import type { PanelState } from './panel-state';
import type { WorkflowDefinition, Task } from '@/lib/work/types';

export function TaskSubtasks({
  panel,
  definitionOf,
}: {
  panel: PanelState;
  /** The workflow of another task (a subtask can follow another one). */
  definitionOf: (task: Task) => WorkflowDefinition | null;
}) {
  const t = useTranslations('work.subtasks');
  const ids = panel.task.subtask_ids;
  const { needTasks, tasks } = panel;
  useEffect(() => {
    if (ids.length > 0) needTasks();
  }, [ids.length, needTasks]);
  if (ids.length === 0) return null;
  return (
    <section className="work-panel-section" aria-labelledby="work-panel-subtasks">
      <h2 id="work-panel-subtasks" className="work-panel-section-title">
        {t('title')}{' '} <span className="work-panel-count">{ids.length}</span>
      </h2>
      <ul className="work-panel-rows" aria-label={t('title')}>
        {ids.map((id) => {
          const subtask = tasks?.get(id) ?? null;
          const column = subtask ? columnOf(definitionOf(subtask), subtask.stage)?.label ?? subtask.stage : null;
          return (
            <li key={id}>
              <button type="button" className="work-panel-row" onClick={() => panel.onOpen(id)} data-testid="work-subtask">
                <span className="work-panel-row-id">#{id}</span>
                <span className="work-panel-row-title">{subtask?.title ?? (tasks ? t('notOnBoard') : '…')}</span>
                {column && <span className="work-panel-row-meta">{column}</span>}
              </button>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
