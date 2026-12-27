'use client';

/**
 * /workspace/<id>/work/schedules: the workspace's schedules. A schedule makes a task of its
 * project at each due time of its cron expression; while the task of its last run is open, the
 * next due time is skipped.
 *
 * Who may make a schedule in a project (`CreateSchedule` in the project's `allowed`) sees
 * "New schedule"; each schedule's own `allowed` says which of its controls show. A Viewer sees
 * the schedules and no control that changes them. The list is kept up to date by the
 * workspace's changes (`useSchedules`).
 */
import { useRef, useState } from 'react';
import { CalendarClock, Plus } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Header } from '@/components/shell/header';
import { PageHeader } from '@/components/ui/page-header';
import { Button } from '@/components/ui/button';
import { EmptyState } from '@/components/ui/empty-state';
import { Notice } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
import { toast } from '@/components/ui/toast';
import { useWorkspaceWork } from '@/components/work/workspace-work';
import { useShortcuts } from '@/components/work/work-shortcuts';
import { moveRowFocus } from '@/components/work/row-focus';
import { useSchedules } from '@/components/work/schedules/use-schedules';
import { ScheduleForm } from '@/components/work/schedules/schedule-form';
import { HandOverDialog, ScheduleFilesDialog } from '@/components/work/schedules/schedule-dialogs';
import { SchedulesList, type RowDialog } from '@/components/work/schedules/schedules-list';
import { sortSchedules } from '@/lib/work/schedules';
import { may, type Schedule } from '@/lib/work/types';
import '../work.css';
import './schedules.css';

type Open = { dialog: 'new' } | { dialog: RowDialog; id: number };

export default function WorkSchedulesRoute() {
  const t = useTranslations('work.schedules.page');
  const tWork = useTranslations('work');
  const shared = useWorkspaceWork();
  const state = useSchedules(shared);
  const [open, setOpen] = useState<Open | null>(null);
  const table = useRef<HTMLDivElement>(null);
  const creatable = (shared?.projects ?? []).filter((project) => may(project.allowed, 'CreateSchedule'));
  const canCreate = creatable.length > 0;

  useShortcuts([
    ...(canCreate ? [{ keys: ['n'], label: t('new'), group: t('title'), run: () => setOpen({ dialog: 'new' }) }] : []),
    { keys: ['j'], label: t('next'), group: t('title'), run: () => moveRowFocus(table.current, 1, document.activeElement) },
    { keys: ['k'], label: t('previous'), group: t('title'), run: () => moveRowFocus(table.current, -1, document.activeElement) },
  ]);

  if (!shared) return null;
  const { schedules, tasks, error } = state;
  const projects = shared.projects ?? [];
  const shown = schedules ? sortSchedules(schedules, shared.projects) : null;
  const opened = open && open.dialog !== 'new' ? (schedules ?? []).find((s) => s.id === open.id) ?? null : null;
  const saved = (schedule: Schedule, words?: string) => {
    state.note(schedule);
    if (words) toast.success(words, schedule.title);
  };

  return (
    <div className="work-page" data-testid="work-schedules">
      <Header title={tWork('board.title')} subtitle={t('title')} />
      <PageHeader
        className="work-page-header"
        title={t('title')}
        badge={schedules ? String(schedules.length) : undefined}
        description={t('description')}
        actions={
          canCreate ? (
            <Button onClick={() => setOpen({ dialog: 'new' })} data-testid="work-new-schedule">
              <Plus size={14} aria-hidden="true" />
              {t('new')}
            </Button>
          ) : undefined
        }
      />
      <div className="work-page-body" ref={table}>
        {error && <Notice tone="error">{error}</Notice>}
        {shown === null && !error && <Loading label={t('loading')} />}
        {shown !== null && shown.length === 0 && (
          <EmptyState
            framed
            icon={<CalendarClock size={28} aria-hidden="true" />}
            title={t('empty')}
            description={
              canCreate ? t('emptyCreate') : t('emptyAsk')
            }
            action={canCreate ? <Button onClick={() => setOpen({ dialog: 'new' })}>{t('new')}</Button> : undefined}
          />
        )}
        {shown !== null && shown.length > 0 && (
          <SchedulesList
            shared={shared}
            schedules={shown}
            tasks={tasks}
            projects={projects}
            onChanged={(schedule) => state.note(schedule)}
            onDeleted={state.forget}
            onOpen={(schedule, dialog) => setOpen({ dialog, id: schedule.id })}
          />
        )}
      </div>
      {open?.dialog === 'new' && (
        <ScheduleForm
          shared={shared}
          projects={creatable}
          onSaved={(schedule) => saved(schedule, t('made'))}
          onClose={() => setOpen(null)}
        />
      )}
      {open?.dialog === 'edit' && opened && (
        <ScheduleForm
          shared={shared}
          schedule={opened}
          projects={creatable}
          onSaved={(schedule) => saved(schedule, t('saved'))}
          onClose={() => setOpen(null)}
        />
      )}
      {open?.dialog === 'files' && opened && (
        <ScheduleFilesDialog shared={shared} schedule={opened} onChanged={state.note} onClose={() => setOpen(null)} />
      )}
      {open?.dialog === 'hand-over' && opened && (
        <HandOverDialog shared={shared} schedule={opened} onSaved={state.note} onClose={() => setOpen(null)} />
      )}
    </div>
  );
}
