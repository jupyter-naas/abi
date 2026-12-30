'use client';

/**
 * What the board shows of a task, as a card (Columns) or a row (List): its number, title and
 * project, the state of its runs, a held mark with its reason, a "comes after" mark, its
 * subtask count, and why it needs you, in one line. Pure: the views give it what it shows,
 * and wrap it for focus and drag.
 */
import { memo } from 'react';
import { ChevronDown, ChevronRight, Hand, Link2, ListTree } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Badge } from '@/components/ui/badge';
import { agentLabel, placeWait, runMark, runsHere, type NeedsYou } from '@/lib/work/board-model';
import type { Task, TaskState, WorkflowDefinition } from '@/lib/work/types';

export interface CardInfo {
  task: Task;
  /** Its project's name, when the board shows more than one project. */
  project: string | null;
  /** Its column's label (the List view's rows say it). */
  stage: string;
  definition: WorkflowDefinition | null;
  state: TaskState | null;
  needs: NeedsYou | null;
}

function Marks({ info }: { info: CardInfo }) {
  const t = useTranslations('work.card');
  const { task, state, definition } = info;
  const runs = runsHere(task, state);
  const subtasks = task.subtask_ids.length;
  const after = state?.after ?? [];
  if (runs.length === 0 && !state?.held && after.length === 0 && subtasks === 0) return null;
  return (
    <span className="work-card-marks">
      {runs.map((run) => {
        const mark = runMark(run.status);
        const who = agentLabel(definition, run.agent);
        return (
          <Badge key={run.id} variant={mark.tone} title={run.error ?? placeWait(run) ?? undefined} data-run-status={run.status}>
            {who}: {mark.label}
          </Badge>
        );
      })}
      {state?.held && (
        <Badge variant="warning" title={state.held} data-mark="held">
          <Hand size={11} aria-hidden="true" />
          {t('held')}
        </Badge>
      )}
      {after.length > 0 && (
        <Badge
          variant="outline"
          data-mark="after"
          title={
            state?.after_hold === 'lands'
              ? t('landsAfter', { tasks: after.map((id) => `#${id}`).join(', ') })
              : t('comesAfter', { tasks: after.map((id) => `#${id}`).join(', ') })
          }
        >
          <Link2 size={11} aria-hidden="true" />
          {t('after', { tasks: after.map((id) => `#${id}`).join(', ') })}
        </Badge>
      )}
      {subtasks > 0 && (
        <Badge variant="neutral" data-mark="subtasks">
          <ListTree size={11} aria-hidden="true" />
          {t('subtasks', { count: subtasks })}
        </Badge>
      )}
    </span>
  );
}

/** A card of the Columns view (the content of its focusable, draggable frame). */
export const TaskCardBody = memo(function TaskCardBody({ info }: { info: CardInfo }) {
  const { task, project, needs } = info;
  return (
    <>
      <span className="work-card-top">
        <span className="work-card-id">#{task.id}</span>
        {project && <span className="work-card-project">{project}</span>}
      </span>
      <span className="work-card-title">{task.title}</span>
      <Marks info={info} />
      {needs && (
        <span className="work-card-needs" title={info.state?.held ?? needs.text} data-needs={needs.kind}>
          {needs.text}
        </span>
      )}
    </>
  );
});

/** A row of the List view (the content of its focusable, draggable frame). */
export const TaskRowBody = memo(function TaskRowBody({
  info,
  depth,
  subtasks,
  folded,
  onFold,
}: {
  info: CardInfo;
  depth: 0 | 1;
  /** Its subtasks shown under it (a fold button when there are some). */
  subtasks: number;
  folded: boolean;
  onFold?: (taskId: number) => void;
}) {
  const t = useTranslations('work.card');
  const { task, project, needs, stage } = info;
  return (
    <>
      <span className="work-row-fold" data-depth={depth}>
        {subtasks > 0 && onFold ? (
          <button
            type="button"
            className="work-row-fold-button"
            aria-label={folded ? t('showSubtasks', { count: subtasks, id: task.id }) : t('hideSubtasks', { id: task.id })}
            aria-expanded={!folded}
            tabIndex={-1}
            onClick={(event) => {
              event.stopPropagation();
              onFold(task.id);
            }}
          >
            {folded ? <ChevronRight size={14} aria-hidden="true" /> : <ChevronDown size={14} aria-hidden="true" />}
          </button>
        ) : null}
      </span>
      <span className="work-card-id">#{task.id}</span>
      <span className="work-row-title">{task.title}</span>
      {project && <span className="work-card-project">{project}</span>}
      <Marks info={info} />
      {needs && (
        <span className="work-row-needs" title={info.state?.held ?? needs.text} data-needs={needs.kind}>
          {needs.text}
        </span>
      )}
      <span className="work-row-stage">{stage}</span>
    </>
  );
});
