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
 *
 * The form is a sheet beside the list, which stays usable. While it has changes that are not saved, its
 * close button, Escape, another row and "New schedule" ask first, and so does the browser on a reload.
 * While a save runs or a file is on its way, those do nothing: its end, or its failure, shows in the form.
 * The focus goes into the sheet, and back to what opened it.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { CalendarClock, Plus } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Header } from '@/components/shell/header';
import { PageHeader } from '@/components/ui/page-header';
import { Button } from '@/components/ui/button';
import { useConfirm } from '@/components/ui/dialogs';
import { EmptyState } from '@/components/ui/empty-state';
import { LoadError } from '@/components/ui/notice';
import { toast } from '@/components/ui/toast';
import { useWorkspaceWork } from '@/components/work/workspace-work';
import { useShortcuts } from '@/components/work/work-shortcuts';
import { moveRowFocus } from '@/components/work/row-focus';
import { useSchedules } from '@/components/work/schedules/use-schedules';
import { ScheduleForm } from '@/components/work/schedules/schedule-form';
import { HandOverDialog, ScheduleFilesDialog } from '@/components/work/schedules/schedule-dialogs';
import { SchedulesList, SchedulesSkeleton, type RowDialog } from '@/components/work/schedules/schedules-list';
import { sortSchedules } from '@/lib/work/schedules';
import { may, type Schedule } from '@/lib/work/types';
import '../work.css';
import '@/components/work/work-table.css';
import './schedules.css';

export default function WorkSchedulesRoute() {
  const t = useTranslations('work.schedules.page');
  const tWork = useTranslations('work');
  const shared = useWorkspaceWork();
  const state = useSchedules(shared);
  /** What the sheet holds: a schedule by id, `new`, or nothing. */
  const [editing, setEditing] = useState<number | 'new' | null>(null);
  const [dialog, setDialog] = useState<{ name: 'files' | 'hand-over'; id: number } | null>(null);
  const { confirm, dialog: question } = useConfirm();
  const table = useRef<HTMLDivElement>(null);
  const newButton = useRef<HTMLButtonElement>(null);
  const dirty = useRef(false);
  const onDirty = useCallback((now: boolean) => {
    dirty.current = now;
  }, []);
  const busy = useRef(false);
  const onBusy = useCallback((now: boolean) => {
    busy.current = now;
  }, []);
  const creatable = (shared?.projects ?? []).filter((project) => may(project.allowed, 'CreateSchedule'));
  const canCreate = creatable.length > 0;

  /** `then`, once nothing of the form is lost by it: at once, or after the person says so. */
  const leaveForm = async (then: () => void) => {
    if (busy.current) return;
    if (dirty.current && !(await confirm({ title: t('leaveTitle'), description: t('leaveDetail'), confirmLabel: t('leave') }))) return;
    then();
  };
  const openForm = (next: number | 'new') => {
    if (next === editing) document.querySelector<HTMLElement>('[data-testid="work-schedule-form"]')?.focus();
    else void leaveForm(() => setEditing(next));
  };
  /** The form goes, and the focus goes back to the row or to "New schedule". */
  const closeForm = () => {
    const from = editing;
    setEditing(null);
    requestAnimationFrame(() => {
      const row = typeof from === 'number' ? table.current?.querySelector<HTMLElement>(`[data-schedule-id="${from}"] [data-work-row]`) : null;
      (row ?? newButton.current)?.focus();
    });
  };

  useEffect(() => {
    const onUnload = (event: BeforeUnloadEvent) => {
      if (dirty.current || busy.current) event.preventDefault();
    };
    window.addEventListener('beforeunload', onUnload);
    return () => window.removeEventListener('beforeunload', onUnload);
  }, []);

  useShortcuts([
    ...(canCreate ? [{ keys: ['n'], label: t('new'), group: t('title'), run: () => openForm('new') }] : []),
    { keys: ['j'], label: t('next'), group: t('title'), run: () => moveRowFocus(table.current, 1, document.activeElement) },
    { keys: ['k'], label: t('previous'), group: t('title'), run: () => moveRowFocus(table.current, -1, document.activeElement) },
    ...(editing !== null ? [{ keys: ['Escape'], label: t('close'), group: t('title'), run: () => void leaveForm(closeForm) }] : []),
  ]);

  if (!shared) return null;
  const { schedules, tasks, error } = state;
  const projects = shared.projects ?? [];
  const shown = schedules ? sortSchedules(schedules, shared.projects) : null;
  const byId = (id: number) => (schedules ?? []).find((s) => s.id === id) ?? null;
  const opened = typeof editing === 'number' ? byId(editing) : null;
  const inDialog = dialog ? byId(dialog.id) : null;
  const formOpen = editing === 'new' || opened !== null;
  const open = (schedule: Schedule, what: RowDialog) => {
    if (what === 'edit') openForm(schedule.id);
    else setDialog({ name: what, id: schedule.id });
  };

  return (
    <div className="work-page" data-testid="work-schedules">
      <Header title={tWork('board.title')} subtitle={t('title')} />
      <div className="work-schedules">
        <div className="work-table-main">
          <PageHeader
            className="work-page-header"
            title={t('title')}
            description={t('description')}
            actions={
              canCreate ? (
                <Button ref={newButton} onClick={() => openForm('new')} data-testid="work-new-schedule">
                  <Plus size={14} aria-hidden="true" />
                  {t('new')}
                </Button>
              ) : undefined
            }
          />
          <div className="work-page-body" ref={table}>
            {error && <LoadError onRetry={state.reload}>{error}</LoadError>}
            {shown === null && !error && <SchedulesSkeleton />}
            {shown !== null && shown.length === 0 && (
              <EmptyState
                framed
                icon={<CalendarClock size={28} aria-hidden="true" />}
                title={t('empty')}
                description={canCreate ? t('emptyCreate') : t('emptyAsk')}
                action={canCreate ? <Button onClick={() => openForm('new')}>{t('new')}</Button> : undefined}
              />
            )}
            {shown !== null && shown.length > 0 && (
              <SchedulesList
                shared={shared}
                schedules={shown}
                tasks={tasks}
                projects={projects}
                editing={formOpen ? editing : null}
                onChanged={state.note}
                onDeleted={state.forget}
                onOpen={open}
              />
            )}
          </div>
        </div>
        {formOpen && (
          <ScheduleForm
            key={editing}
            shared={shared}
            schedule={opened}
            projects={creatable}
            onSaved={(schedule) => {
              state.note(schedule);
              toast.success(opened ? t('saved') : t('made'), schedule.title);
            }}
            onChanged={state.note}
            onDirty={onDirty}
            onBusy={onBusy}
            onLeave={() => void leaveForm(closeForm)}
            onDone={closeForm}
          />
        )}
      </div>
      {dialog?.name === 'files' && inDialog && (
        <ScheduleFilesDialog shared={shared} schedule={inDialog} onChanged={state.note} onClose={() => setDialog(null)} />
      )}
      {dialog?.name === 'hand-over' && inDialog && (
        <HandOverDialog shared={shared} schedule={inDialog} onSaved={state.note} onClose={() => setDialog(null)} />
      )}
      {question}
    </div>
  );
}
