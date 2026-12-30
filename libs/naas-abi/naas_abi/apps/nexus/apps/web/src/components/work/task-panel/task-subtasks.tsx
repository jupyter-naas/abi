'use client';

/** The task's subtasks, read only: the state of each in a sign, and its column. A click opens it in the panel. */
import { useEffect } from 'react';
import { useTranslations } from 'next-intl';
import { StateSign } from '@/components/ui/state-sign';
import { columnOf, countedSubtasks, needsYou, taskLine } from '@/lib/work/board-model';
import type { PanelState } from './panel-state';
import { Section } from './section';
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
  const { needTasks, tasks, states } = panel;
  useEffect(() => {
    if (ids.length > 0) needTasks();
  }, [ids.length, needTasks]);
  if (ids.length === 0) return null;
  const rows = ids.map((id) => {
    const subtask = tasks?.get(id) ?? null;
    if (!subtask) return { id, subtask, sign: 'wait' as const, column: null };
    const definition = definitionOf(subtask);
    const state = states?.get(id) ?? null;
    const needs = needsYou(subtask, definition, { state, allowed: panel.allowed });
    return { id, subtask, sign: taskLine(subtask, definition, state, needs).sign, column: columnOf(definition, subtask.stage)?.label ?? subtask.stage };
  });
  const counted = new Set(countedSubtasks(panel.task, tasks).map((subtask) => subtask.id));
  const done = rows.filter((row) => counted.has(row.id) && row.sign === 'done').length;
  return (
    <Section title={t('title')} count={counted.size > 0 ? t('done', { done, count: counted.size }) : ids.length} testId="work-subtasks">
      <ul className="work-panel-rows" aria-label={t('title')}>
        {rows.map(({ id, subtask, sign, column }) => (
          <li key={id}>
            <button type="button" className="work-panel-row" onClick={() => panel.onOpen(id)} data-testid="work-subtask">
              <StateSign state={sign} />
              <span className="work-panel-row-id">#{id}</span>
              <span className="work-panel-row-title own-direction">{subtask?.title ?? (tasks ? t('notOnBoard') : '…')}</span>
              {column && <span className="work-panel-row-meta">{column}</span>}
            </button>
          </li>
        ))}
      </ul>
    </Section>
  );
}
