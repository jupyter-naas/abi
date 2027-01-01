'use client';

/**
 * The schedules' table: each schedule's title and project, its times in words with its zone, its next
 * run, its last run (a sign, what it did, its task with its stage), its owner, whether it is on, and a
 * menu. In a narrow place, and while the form is open beside it, a row says less
 * (`work-table.css`, `schedules.css`); a click on a row opens the form for who may change it.
 *
 * The controls show only to who may use them (`allowed` of each schedule): the switch, Run now,
 * Change, Files and Hand over need `UpdateSchedule`, Delete `DeleteSchedule` (after a confirmation). A
 * Viewer sees the files to download, and no control that changes a schedule.
 *
 * A schedule that the service paused (its owner left the project) says so on its row, with "Hand over"
 * for who may: it can't be on, nor run, before that. Run now while the task of the last run is open is
 * refused (409 `BUSY`): the row says it and links to that task. A run the board refuses (422) is
 * recorded as the last run: the row reads the schedule again to show it.
 */
import { useState, type MouseEvent } from 'react';
import Link from 'next/link';
import { MoreHorizontal } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { ConfirmDialog } from '@/components/ui/dialogs';
import { Ltr } from '@/components/ui/ltr';
import { Menu, type MenuEntry } from '@/components/ui/menu';
import { Skeleton, SkeletonGroup } from '@/components/ui/skeleton';
import { StateSign } from '@/components/ui/state-sign';
import { Switch } from '@/components/ui/switch';
import { toast } from '@/components/ui/toast';
import { pressesRow } from '@/components/work/row-press';
import { Since, useMinute } from '@/components/work/since';
import type { WorkspaceWork } from '@/components/work/workspace-work';
import { columnOf, workflowIndex, workflowOfTask } from '@/lib/work/board-model';
import { isWorkError } from '@/lib/work/api';
import { timesWords, zoneWords } from '@/lib/work/schedule-times';
import { dueWords, formatDue, ownerWords, pausedWords, runWords } from '@/lib/work/schedules';
import { may, type Project, type Schedule, type Task } from '@/lib/work/types';
import { workTaskPath } from '@/app/workspace/[workspaceId]/work/lib/work-route';
import { scheduleActionError } from './schedule-dialogs';

export type RowDialog = 'edit' | 'files' | 'hand-over';

export interface SchedulesListProps {
  shared: WorkspaceWork;
  schedules: readonly Schedule[];
  tasks: ReadonlyMap<number, Task>;
  projects: readonly Project[];
  /** The schedule in the form beside the table; `new` for one that is not made yet; null: no form. */
  editing: number | 'new' | null;
  /** A schedule a write gave back, or read again. */
  onChanged: (schedule: Schedule) => void;
  onDeleted: (id: number) => void;
  onOpen: (schedule: Schedule, dialog: RowDialog) => void;
}

export function SchedulesList(props: SchedulesListProps) {
  const t = useTranslations('work.schedules.list');
  const tCommon = useTranslations('common');
  const now = useMinute() * 60_000;
  return (
    <div role="table" aria-label={t('title')} className="work-table" data-beside={props.editing === null ? undefined : ''}>
      <div role="rowgroup">
        <div role="row" className="work-table-row work-table-head work-schedules-row">
          <span role="columnheader" data-column="title">{t('schedule')}</span>
          <span role="columnheader" data-column="times">{t('times')}</span>
          <span role="columnheader" data-column="next">{t('next')}</span>
          <span role="columnheader" data-column="last">{t('last')}</span>
          <span role="columnheader" data-column="owner">{tCommon('owner')}</span>
          <span role="columnheader" data-column="on">{t('on')}</span>
          <span role="columnheader" data-column="menu">
            <span className="sr-only">{tCommon('actions')}</span>
          </span>
        </div>
      </div>
      <div role="rowgroup" className="work-table-body">
        {props.schedules.map((schedule) => (
          <ScheduleRow key={schedule.id} {...props} schedule={schedule} now={now} />
        ))}
      </div>
    </div>
  );
}

export function SchedulesSkeleton() {
  const t = useTranslations('work.schedules.page');
  return (
    <SkeletonGroup label={t('loading')} className="work-table">
      {[0, 1, 2].map((row) => (
        <div key={row} className="work-table-row work-schedules-row min-h-[60px]">
          <div data-column="title"><Skeleton className="w-40 max-w-full" /></div>
          <div data-column="times"><Skeleton className="w-32 max-w-full" /></div>
          <div data-column="next"><Skeleton className="w-24 max-w-full" /></div>
          <div data-column="last"><Skeleton className="w-28 max-w-full" /></div>
          <div data-column="owner"><Skeleton className="w-10" /></div>
          <div data-column="on"><Skeleton className="h-[18px] w-8" /></div>
          <div data-column="menu" />
        </div>
      ))}
    </SkeletonGroup>
  );
}

function ScheduleRow({
  shared,
  schedule,
  tasks,
  projects,
  editing,
  now,
  onChanged,
  onDeleted,
  onOpen,
}: SchedulesListProps & { schedule: Schedule; now: number }) {
  const t = useTranslations('work.schedules.list');
  const tRun = useTranslations('work.schedules.run');
  const tCommon = useTranslations('common');
  const [busy, setBusy] = useState<string | null>(null);
  /** Run now was refused as busy: the open task, when the answer names it. */
  const [busyRun, setBusyRun] = useState<{ taskId: number | null } | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const canChange = may(schedule.allowed, 'UpdateSchedule');
  const canDelete = may(schedule.allowed, 'DeleteSchedule');
  const projectName =
    (projects.find((p) => p.id === schedule.project_id) ?? shared.projects?.find((p) => p.id === schedule.project_id))?.name ??
    t('project', { id: schedule.project_id });

  /** The task of a run, for a person: "#12 · Review", "#12 · archived", or "#12". */
  const taskWords = (id: number): string => {
    const task = tasks.get(id);
    if (!task) return `#${id}`;
    if (task.archived_at) return tRun('task', { id, stage: tRun('archived') });
    const workflow = workflowOfTask(task, workflowIndex(shared.workflows ?? []), new Map(projects.map((p) => [p.id, p])));
    return tRun('task', { id, stage: columnOf(workflow?.definition, task.stage)?.label ?? task.stage });
  };
  const run = runWords(schedule.last_run, taskWords);
  const stopped = pausedWords(schedule);
  const pausedByHand = schedule.paused && stopped === null;
  const times = timesWords(schedule.cron);
  const timesText = times ?? <Ltr className="work-schedules-cron">{schedule.cron}</Ltr>;

  const act = async (name: string, call: () => Promise<Schedule>, done?: string) => {
    setBusy(name);
    setBusyRun(null);
    try {
      const saved = await call();
      onChanged(saved);
      if (done) toast.success(done, saved.title);
    } catch (error) {
      if (isWorkError(error, 'conflict') && error.code === 'BUSY') {
        setBusyRun({ taskId: error.taskId });
      } else {
        toast.error(t('notDone', { title: schedule.title }), scheduleActionError(error));
        // A refused run is still recorded as the last run; a gone one leaves the list.
        if (isWorkError(error, 'not_found')) onDeleted(schedule.id);
        else shared.api.schedule(schedule.id).then(onChanged, () => undefined);
      }
    } finally {
      setBusy(null);
    }
  };

  const remove = async () => {
    setBusy('delete');
    setDeleteError(null);
    try {
      await shared.api.deleteSchedule(schedule.id);
      setDeleting(false);
      onDeleted(schedule.id);
      toast.success(t('deleted'), schedule.title);
    } catch (error) {
      if (isWorkError(error, 'not_found')) {
        setDeleting(false);
        onDeleted(schedule.id);
      } else setDeleteError(scheduleActionError(error));
    } finally {
      setBusy(null);
    }
  };

  const files: MenuEntry = {
    id: 'files',
    label: t('files'),
    shortcut: schedule.files.length > 0 ? String(schedule.files.length) : undefined,
    testId: 'work-schedule-files-open',
    onSelect: () => onOpen(schedule, 'files'),
  };
  const items: MenuEntry[] = [
    ...(canChange
      ? ([
          {
            id: 'run',
            label: t('run'),
            disabled: busy !== null || stopped !== null,
            title: stopped ?? undefined,
            testId: 'work-schedule-run',
            onSelect: () => void act('run', () => shared.api.runSchedule(schedule.id), t('ran')),
          },
          { id: 'edit', label: t('change'), testId: 'work-schedule-edit', onSelect: () => onOpen(schedule, 'edit') },
          files,
          { id: 'hand-over', label: t('handOver'), testId: 'work-schedule-hand-over-open', onSelect: () => onOpen(schedule, 'hand-over') },
        ] satisfies MenuEntry[])
      : schedule.files.length > 0
        ? [files]
        : []),
    ...(canDelete
      ? ([
          ...(canChange ? [{ kind: 'separator', id: 'line' } as const] : []),
          {
            id: 'delete',
            label: tCommon('delete'),
            destructive: true,
            disabled: busy !== null,
            testId: 'work-schedule-delete',
            onSelect: () => {
              setDeleteError(null);
              setDeleting(true);
            },
          },
        ] satisfies MenuEntry[])
      : []),
  ];

  const last = run && (
    <span className="work-schedules-run">
      {run.sign ? <StateSign state={run.sign} hidden /> : <span />}
      <span className={run.sign === 'fail' ? 'text-state-fail' : undefined}>
        {run.taskId !== null ? (
          <Link href={workTaskPath(shared.workspaceId, run.taskId)} className="work-table-link touch-target" data-testid="work-schedule-task">
            {run.label}
          </Link>
        ) : (
          run.label
        )}
      </span>
      <Since at={schedule.last_run?.at} className="work-table-sub" />
    </span>
  );

  return (
    <div
      role="row"
      className="work-table-row work-schedules-row"
      data-press={canChange ? '' : undefined}
      data-open={editing === schedule.id ? '' : undefined}
      data-schedule-id={schedule.id}
      data-testid="work-schedule-row"
      onClick={(event: MouseEvent<HTMLElement>) => {
        if (canChange && pressesRow(event)) onOpen(schedule, 'edit');
      }}
    >
      <div role="cell" data-column="title">
        {canChange ? (
          <button
            type="button"
            className="work-table-name touch-target"
            dir="auto"
            title={schedule.title}
            aria-expanded={editing === schedule.id}
            onClick={() => onOpen(schedule, 'edit')}
            data-work-row=""
            data-testid="work-schedule-open"
          >
            {schedule.title}
          </button>
        ) : (
          <span className="work-table-name" dir="auto" title={schedule.title} tabIndex={-1} data-work-row="">
            {schedule.title}
          </span>
        )}
        <span className="work-table-sub work-schedules-project" dir="auto">
          {projectName}
        </span>
      </div>
      {/* A narrow row says its times and its project in one line, and first that it is paused: the column
          of the next run is not there. (One that the service paused says so under its row.) */}
      <div role="cell" className="work-schedules-narrow work-table-sub" data-testid="work-schedule-narrow">
        {pausedByHand && <>{t('paused')} · </>}
        <bdi>{timesText}</bdi> · <bdi>{projectName}</bdi>
      </div>
      <div role="cell" data-column="times" data-testid="work-schedule-times">
        <span>{timesText}</span>
        <span className="work-table-sub" title={schedule.timezone}>
          {pausedByHand && <span className="work-schedules-beside">{t('paused')} · </span>}
          {zoneWords(schedule.timezone)}
        </span>
      </div>
      <div role="cell" data-column="next" data-testid="work-schedule-next">
        {schedule.paused ? (
          <span className="work-table-quiet">{t('paused')}</span>
        ) : schedule.next_run ? (
          <time dateTime={schedule.next_run} title={formatDue(schedule.next_run, schedule.timezone)}>
            {dueWords(schedule.next_run, schedule.timezone, now)}
          </time>
        ) : (
          <span className="work-table-quiet">{tCommon('none')}</span>
        )}
      </div>
      <div role="cell" data-column="last" data-testid="work-schedule-last">
        {last ?? <span className="work-table-quiet">{t('notYet')}</span>}
      </div>
      <div role="cell" data-column="owner">
        <span className="own-direction block truncate" dir="auto" title={ownerWords(schedule)}>
          {ownerWords(schedule)}
        </span>
      </div>
      <div role="cell" data-column="on">
        {canChange && (
          <Switch
            label={t('switchOf', { title: schedule.title })}
            checked={!schedule.paused}
            disabled={busy !== null || stopped !== null}
            reason={stopped ?? undefined}
            onChange={(on) =>
              void (on
                ? act('resume', () => shared.api.resumeSchedule(schedule.id), t('resumed'))
                : act('pause', () => shared.api.pauseSchedule(schedule.id), t('pausedNow')))
            }
            testId="work-schedule-on"
          />
        )}
      </div>
      <div role="cell" data-column="menu" className="work-table-menu">
        {items.length > 0 && (
          <Menu
            align="end"
            testId="work-schedule-menu"
            trigger={
              <Button size="icon" variant="ghost" aria-label={t('menuOf', { title: schedule.title })}>
                <MoreHorizontal size={16} aria-hidden="true" />
              </Button>
            }
            items={items}
          />
        )}
      </div>
      {(stopped !== null || busyRun !== null) && (
        <div role="cell" className="work-schedules-note">
          {stopped !== null && (
            <span className="work-schedules-stopped" data-testid="work-schedule-paused">
              <span className="work-table-sign">
                <StateSign state={canChange ? 'need' : 'wait'} />
                {stopped}
              </span>
              {canChange && (
                <Button size="sm" variant="secondary" onClick={() => onOpen(schedule, 'hand-over')}>
                  {t('handOver')}
                </Button>
              )}
            </span>
          )}
          {busyRun !== null && (
            <span role="status" className="work-table-quiet" data-testid="work-schedule-busy">
              {t('busy')}
              {busyRun.taskId !== null && (
                <>
                  {' '}
                  <Link href={workTaskPath(shared.workspaceId, busyRun.taskId)} className="underline">
                    {t('openTask', { id: busyRun.taskId })}
                  </Link>
                </>
              )}
            </span>
          )}
        </div>
      )}
      <ConfirmDialog
        open={deleting}
        title={t('deleteTitle')}
        description={t('deleteDetail', { title: schedule.title })}
        busy={busy === 'delete'}
        error={deleteError}
        onConfirm={() => void remove()}
        onCancel={() => setDeleting(false)}
      />
    </div>
  );
}
