'use client';

/**
 * The schedules' table: each schedule's title and project, its times (cron expression and
 * zone), its next run, its last run (its outcome and a link to its task, with the task's
 * column), whether it is paused (and why, when its owner lost access), and its owner.
 *
 * The actions show only to who may do them (`allowed` of each schedule): change, pause or
 * resume, run now, files, hand over (`UpdateSchedule`), delete (`DeleteSchedule`, after a
 * confirmation). A Viewer sees the files to download, and no control that changes a schedule.
 *
 * Run now while the task of the last run is open is refused (409 `BUSY`): the row links to
 * that task. A run the board refuses (422) is recorded as the last run: the row reads the
 * schedule again to show it.
 */
import { useState } from 'react';
import Link from 'next/link';
import { Paperclip, Pause, Pencil, Play, Trash2, UserRound, Zap } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { ConfirmDialog } from '@/components/ui/dialogs';
import { Notice } from '@/components/ui/notice';
import { toast } from '@/components/ui/toast';
import type { WorkspaceWork } from '@/components/work/workspace-work';
import { columnOf, workflowIndex, workflowOfTask } from '@/lib/work/board-model';
import { isWorkError } from '@/lib/work/api';
import { formatDue, ownerWords, pausedWords, runWords } from '@/lib/work/schedules';
import { may, type Project, type Schedule, type Task } from '@/lib/work/types';
import { workTaskPath } from '@/app/workspace/[workspaceId]/work/lib/work-route';
import { scheduleActionError } from './schedule-dialogs';

export type RowDialog = 'edit' | 'files' | 'hand-over';

export interface SchedulesListProps {
  shared: WorkspaceWork;
  schedules: readonly Schedule[];
  tasks: ReadonlyMap<number, Task>;
  projects: readonly Project[];
  /** A schedule a write gave back, or read again. */
  onChanged: (schedule: Schedule) => void;
  onDeleted: (id: number) => void;
  onOpen: (schedule: Schedule, dialog: RowDialog) => void;
}

export function SchedulesList(props: SchedulesListProps) {
  const t = useTranslations('work.schedules.list');
  const tCommon = useTranslations('common');
  return (
    <div className="work-schedules-table-frame">
      <table className="work-schedules-table" aria-label={t('title')}>
        <thead>
          <tr>
            <th scope="col">{t('schedule')}</th>
            <th scope="col">{t('times')}</th>
            <th scope="col">{t('next')}</th>
            <th scope="col">{t('last')}</th>
            <th scope="col">{tCommon('owner')}</th>
            <th scope="col">
              <span className="sr-only">{tCommon('actions')}</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {props.schedules.map((schedule) => (
            <ScheduleRow key={schedule.id} {...props} schedule={schedule} />
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** The task of a run, for a person: "#12 · Review", "#12 · Done", or "#12". */
function taskWords(task: Task | undefined, id: number, shared: WorkspaceWork, projects: readonly Project[]): string {
  if (!task) return `#${id}`;
  if (task.archived_at) return `#${id} · Archived`;
  const workflow = workflowOfTask(
    task,
    workflowIndex(shared.workflows ?? []),
    new Map(projects.map((p) => [p.id, p])),
  );
  const label = columnOf(workflow?.definition, task.stage)?.label ?? task.stage;
  return `#${id} · ${label}`;
}

function ScheduleRow({
  shared,
  schedule,
  tasks,
  projects,
  onChanged,
  onDeleted,
  onOpen,
}: SchedulesListProps & { schedule: Schedule }) {
  const t = useTranslations('work.schedules.list');
  const tCommon = useTranslations('common');
  const [busy, setBusy] = useState<string | null>(null);
  /** Run now was refused as busy: the open task, when the answer names it. */
  const [busyRun, setBusyRun] = useState<{ taskId: number | null } | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const canChange = may(schedule.allowed, 'UpdateSchedule');
  const canDelete = may(schedule.allowed, 'DeleteSchedule');
  const project = projects.find((p) => p.id === schedule.project_id) ?? shared.projects?.find((p) => p.id === schedule.project_id);
  const run = runWords(schedule.last_run);
  const paused = pausedWords(schedule);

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
        toast.error(`${schedule.title}: not done`, scheduleActionError(error));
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

  return (
    <tr
      className="work-schedules-row"
      tabIndex={-1}
      data-work-row=""
      data-schedule-id={schedule.id}
      data-testid="work-schedule-row"
    >
      <td>
        <span className="work-schedules-title">{schedule.title}</span>
        <span className="work-schedules-meta">{project?.name ?? t('project', { id: schedule.project_id })}</span>
      </td>
      <td>
        <code className="work-schedules-cron">{schedule.cron}</code>
        <span className="work-schedules-meta">{schedule.timezone}</span>
      </td>
      <td data-testid="work-schedule-next">
        {paused ? (
          <span className="work-schedules-paused">
            <Badge variant={schedule.paused_reason ? 'warning' : 'neutral'}>{t('paused')}</Badge>
            {schedule.paused_reason && <span className="work-schedules-reason">{paused}</span>}
          </span>
        ) : schedule.next_run ? (
          formatDue(schedule.next_run, schedule.timezone)
        ) : (
          <span className="work-schedules-meta">{tCommon('none')}</span>
        )}
      </td>
      <td data-testid="work-schedule-last">
        {run ? (
          <>
            <Badge variant={run.tone}>{run.label}</Badge>
            <span className="work-schedules-meta">
              {formatDue(schedule.last_run!.due, schedule.timezone)}
              {run.taskId !== null && (
                <>
                  {' · '}
                  <Link href={workTaskPath(shared.workspaceId, run.taskId)} data-testid="work-schedule-task">
                    {taskWords(tasks.get(run.taskId), run.taskId, shared, projects)}
                  </Link>
                </>
              )}
            </span>
          </>
        ) : (
          <span className="work-schedules-meta">{t('notYet')}</span>
        )}
        {busyRun !== null && (
          <Notice tone="warning" className="work-schedules-busy">
            <span data-testid="work-schedule-busy">
              {t('busy')}
              {busyRun.taskId !== null && (
                <>
                  {' '}
                  <Link href={workTaskPath(shared.workspaceId, busyRun.taskId)}>{t('openTask', { id: busyRun.taskId })}</Link>
                </>
              )}
            </span>
          </Notice>
        )}
      </td>
      <td>{ownerWords(schedule)}</td>
      <td className="work-schedules-actions">
        {canChange && (
          <>
            <Button
              size="icon"
              variant="ghost"
              aria-label={t('changeNamed', { title: schedule.title })}
              title={t('change')}
              onClick={() => onOpen(schedule, 'edit')}
              data-testid="work-schedule-edit"
            >
              <Pencil size={14} aria-hidden="true" />
            </Button>
            {schedule.paused ? (
              <Button
                size="icon"
                variant="ghost"
                aria-label={t('resumeNamed', { title: schedule.title })}
                title={t('resume')}
                disabled={busy !== null}
                onClick={() => void act('resume', () => shared.api.resumeSchedule(schedule.id), t('resumed'))}
                data-testid="work-schedule-resume"
              >
                <Play size={14} aria-hidden="true" />
              </Button>
            ) : (
              <Button
                size="icon"
                variant="ghost"
                aria-label={t('pauseNamed', { title: schedule.title })}
                title={t('pause')}
                disabled={busy !== null}
                onClick={() => void act('pause', () => shared.api.pauseSchedule(schedule.id), t('pausedNow'))}
                data-testid="work-schedule-pause"
              >
                <Pause size={14} aria-hidden="true" />
              </Button>
            )}
            <Button
              size="icon"
              variant="ghost"
              aria-label={t('runNamed', { title: schedule.title })}
              title={t('run')}
              disabled={busy !== null}
              onClick={() => void act('run', () => shared.api.runSchedule(schedule.id), t('ran'))}
              data-testid="work-schedule-run"
            >
              <Zap size={14} aria-hidden="true" />
            </Button>
          </>
        )}
        {(canChange || schedule.files.length > 0) && (
          <Button
            size="icon"
            variant="ghost"
            aria-label={t('filesOf', { title: schedule.title })}
            title={t('files', { count: schedule.files.length })}
            onClick={() => onOpen(schedule, 'files')}
            data-testid="work-schedule-files-open"
          >
            <Paperclip size={14} aria-hidden="true" />
          </Button>
        )}
        {canChange && (
          <Button
            size="icon"
            variant="ghost"
            aria-label={t('handOverNamed', { title: schedule.title })}
            title={t('handOver')}
            onClick={() => onOpen(schedule, 'hand-over')}
            data-testid="work-schedule-hand-over-open"
          >
            <UserRound size={14} aria-hidden="true" />
          </Button>
        )}
        {canDelete && (
          <Button
            size="icon"
            variant="destructive-ghost"
            aria-label={t('deleteNamed', { title: schedule.title })}
            title={tCommon('delete')}
            disabled={busy !== null}
            onClick={() => {
              setDeleteError(null);
              setDeleting(true);
            }}
            data-testid="work-schedule-delete"
          >
            <Trash2 size={14} aria-hidden="true" />
          </Button>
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
      </td>
    </tr>
  );
}
