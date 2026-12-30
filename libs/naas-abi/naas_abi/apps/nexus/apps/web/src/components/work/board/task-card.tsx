'use client';

/**
 * What the board shows of a task, as a card (Columns), a row (List) or an entry (a phone): its
 * number and project, its title, how far it is, one line that says what happens now, and its
 * subtasks, one sign each. The person picks the fields (`CardLook`). Pure: the views give it what it
 * shows, and wrap it for focus and drag.
 */
import { memo } from 'react';
import { ChevronDown, ChevronRight } from 'lucide-react';
import { useFormatter, useTranslations } from 'next-intl';
import { StateSign } from '@/components/ui/state-sign';
import { StageSegments } from '@/components/ui/stage-progress';
import { cn } from '@/lib/utils';
import { shortDate } from '@/i18n/format';
import { agentLabel, runsHere, stageAt, type NeedsYou, type TaskLine, type TaskSign } from '@/lib/work/board-model';
import type { BoardProperty } from '@/lib/work/board-views';
import type { Task, TaskState, WorkflowDefinition } from '@/lib/work/types';
import { Since } from '../since';

export interface CardInfo {
  task: Task;
  /** Its project's name, when the board shows more than one project. */
  project: string | null;
  /** Its column's label. */
  stage: string;
  definition: WorkflowDefinition | null;
  state: TaskState | null;
  needs: NeedsYou | null;
  /** Its sign, and what happens now. */
  line: TaskLine;
  /** The sign of each subtask the board has; none: it has no subtask, or none that the caller sees. */
  family: readonly TaskSign[];
  /** Whether the caller made it. */
  mine: boolean;
}

/** What each card shows; the same object for every card, until the person changes it. */
export interface CardLook {
  fields: ReadonlySet<BoardProperty>;
  /** The board is grouped by something else than the stage: a card says its stage. */
  stage: boolean;
}

/** At most this many signs of subtasks on a card: the count says the rest. */
const MAX_FAMILY_SIGNS = 12;

/** What a screen reader hears of a card: its number and title, its stage, its state, its subtasks. */
export function useCardName(info: CardInfo, stage: boolean): string {
  const t = useTranslations('work.card');
  const signs = useTranslations('ui.stateSign');
  const { task, line, family } = info;
  return [
    `#${task.id} ${task.title}`,
    stage ? info.stage : null,
    signs(line.sign),
    line.text,
    family.length > 0 ? t('subtasksDone', { done: family.filter((sign) => sign === 'done').length, count: family.length }) : null,
  ]
    .filter(Boolean)
    .join('. ');
}

function Progress({ info }: { info: CardInfo }) {
  const t = useTranslations('work.card');
  const place = stageAt(info.definition, info.task.stage);
  if (!place) return null;
  return (
    <StageSegments
      className="work-card-progress"
      total={place.total}
      at={place.at}
      state={info.line.sign}
      label={t('stageOf', { at: place.at + 1, total: place.total, stage: info.stage })}
    />
  );
}

/** The sign and the words of the state. `stage` says the stage first, when the group does not. */
function Line({ info, stage }: { info: CardInfo; stage: boolean }) {
  const { line } = info;
  if (!line.text && !stage) return null;
  return (
    <span className="work-card-line" title={line.title ?? undefined} data-needs={info.needs?.kind} data-sign={line.sign}>
      <StateSign state={line.sign} size={14} hidden />
      <span className="work-card-line-text">
        {stage && <span className="work-card-stage">{line.text ? `${info.stage} · ` : info.stage}</span>}
        {line.text}
      </span>
    </span>
  );
}

function Family({ info }: { info: CardInfo }) {
  const t = useTranslations('work.card');
  const { family, task } = info;
  if (task.subtask_ids.length === 0) return null;
  // The board has none of them (archived, or the caller may not see them): only how many there are.
  if (family.length === 0) return <span className="work-card-family">{t('subtasks', { count: task.subtask_ids.length })}</span>;
  return (
    <span className="work-card-family" data-mark="subtasks">
      <span className="work-card-signs" aria-hidden="true">
        {family.slice(0, MAX_FAMILY_SIGNS).map((sign, index) => (
          <StateSign key={index} state={sign} size={13} hidden />
        ))}
      </span>
      {t('subtasksDone', { done: family.filter((sign) => sign === 'done').length, count: family.length })}
    </span>
  );
}

/** The fields a person adds: whose it is, its agents, when it was made. */
function useExtras(info: CardInfo, look: CardLook): string {
  const t = useTranslations('work.card');
  const format = useFormatter();
  const { fields } = look;
  const agents = fields.has('agent') ? runsHere(info.task, info.state).map((run) => agentLabel(info.definition, run.agent)) : [];
  return [
    fields.has('owner') ? t(info.mine ? 'ownerYou' : 'ownerOther') : null,
    ...new Set(agents),
    fields.has('created') ? t('made', { date: shortDate(format, info.task.created_at) }) : null,
  ]
    .filter(Boolean)
    .join(' · ');
}

/** A card of the Columns view (the content of its focusable, draggable frame). */
export const TaskCardBody = memo(function TaskCardBody({ info, look }: { info: CardInfo; look: CardLook }) {
  const { task, project } = info;
  const { fields } = look;
  const extras = useExtras(info, look);
  return (
    <>
      <span className="work-card-top">
        <span className="work-card-id">#{task.id}</span>
        {project && fields.has('project') && <bdi className="work-card-project">{project}</bdi>}
        {fields.has('updated') && <Since at={task.updated_at} className="work-card-time" />}
      </span>
      <bdi className="work-card-title">{task.title}</bdi>
      {fields.has('stage') && <Progress info={info} />}
      {(fields.has('state') || look.stage) && <Line info={info} stage={look.stage} />}
      {fields.has('subtasks') && <Family info={info} />}
      {extras && <span className="work-card-extras">{extras}</span>}
    </>
  );
});

/** A row of the List view (the content of its focusable, draggable frame). */
export const TaskRowBody = memo(function TaskRowBody({
  info,
  look,
  depth,
  subtasks,
  folded,
  onFold,
}: {
  info: CardInfo;
  look: CardLook;
  depth: 0 | 1;
  /** Its subtasks shown under it (a fold button when there are some). */
  subtasks: number;
  folded: boolean;
  onFold?: (taskId: number) => void;
}) {
  const t = useTranslations('work.card');
  const { task, project, line } = info;
  const { fields } = look;
  const extras = useExtras(info, look);
  // A subtask is under its parent, not under its own stage: the row says it.
  const stage = look.stage || depth === 1;
  return (
    <>
      <StateSign state={line.sign} hidden />
      <span className="work-card-id">#{task.id}</span>
      <span className="work-row-title">
        <bdi className="work-row-title-text">{task.title}</bdi>
        {subtasks > 0 && onFold ? (
          <button
            type="button"
            className="work-row-fold-button touch-target"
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
      <span className="work-row-progress">{fields.has('stage') && <Progress info={info} />}</span>
      <span className="work-row-line" title={line.title ?? undefined} data-needs={info.needs?.kind} data-sign={line.sign}>
        {(fields.has('state') || stage) && (
          <>
            {stage && <span className="work-card-stage">{line.text ? `${info.stage} · ` : info.stage}</span>}
            {fields.has('state') && line.text}
          </>
        )}
      </span>
      <span className="work-row-extras">{[project && fields.has('project') ? project : null, extras].filter(Boolean).join(' · ')}</span>
      {fields.has('updated') ? <Since at={task.updated_at} className="work-card-time" /> : <span />}
    </>
  );
});

/** An entry of a phone's board: a sign, the title, how far it is, and what happens in which stage. */
export const TaskEntryBody = memo(function TaskEntryBody({ info, look }: { info: CardInfo; look: CardLook }) {
  const { task, line, stage } = info;
  const { fields } = look;
  const extras = useExtras(info, look);
  return (
    <>
      <StateSign state={line.sign} hidden className="mt-0.5" />
      <span className="work-entry-main">
        <bdi className="work-card-title">{task.title}</bdi>
        {fields.has('stage') && <Progress info={info} />}
        <span className={cn('work-card-line-text', 'work-entry-line')} data-sign={line.sign}>
          {line.text ? `${line.text} · ` : null}
          <span className="work-card-stage">{stage}</span>
        </span>
        {fields.has('subtasks') && <Family info={info} />}
        {(extras || (info.project && fields.has('project'))) && (
          <span className="work-card-extras">{[fields.has('project') ? info.project : null, extras].filter(Boolean).join(' · ')}</span>
        )}
      </span>
      {fields.has('updated') && <Since at={task.updated_at} className="work-card-time" />}
    </>
  );
});
