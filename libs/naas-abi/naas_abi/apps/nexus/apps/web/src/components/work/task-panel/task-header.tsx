'use client';

/**
 * The top of the task. `TaskBar`: where it is (its project and number; at full size, the way back to the
 * board and the tasks before and after it), Move to… (`m`), and the menu with Archive and Delete.
 * `TaskTitle`: its title, edited in place, and the line of its stages.
 *
 * Archive asks first only when the only copy of a task's work goes with it, or when that could not be
 * read (`lib/work/only-copy.ts`); Delete always asks, and says it too.
 */
import { useEffect, useRef, useState, type ReactNode } from 'react';
import Link from 'next/link';
import { Archive, ArrowDown, ArrowLeft, ArrowUp, Check, Maximize2, MoreHorizontal, Pencil, Trash2, X } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { ConfirmDialog } from '@/components/ui/dialogs';
import { Input } from '@/components/ui/input';
import { Menu, type MenuEntry } from '@/components/ui/menu';
import { Spinner } from '@/components/ui/spinner';
import { StageLine } from '@/components/ui/stage-progress';
import { onlyCopyLines, readOnlyCopies, warns, type OnlyCopies } from '@/lib/work/only-copy';
import { stageSteps, type TaskSign } from '@/lib/work/board-model';
import { may, type Project } from '@/lib/work/types';
import { moveChoices } from '@/components/work/board/move-dialog';
import { useOnlyCopies } from '@/components/work/use-only-copies';
import { workPath, workTaskBackPath, workTaskPath } from '@/app/workspace/[workspaceId]/work/lib/work-route';
import { StaleEditNotice } from './stale-edit-notice';
import type { PanelState } from './panel-state';
import type { TextEdit } from './use-text-edit';

/** Move to…: the columns of the task's workflow. As in the board's dialog, one that the caller may not reach says why, and moves nothing. */
export function MoveMenu({ panel, open, onOpenChange }: { panel: PanelState; open: boolean; onOpenChange: (open: boolean) => void }) {
  const t = useTranslations('work.task');
  const { api, task, definition, allowed } = panel;
  const [busy, setBusy] = useState(false);
  if (!may(allowed, 'MoveTask')) return null;
  const move = async (stage: string) => {
    setBusy(true);
    try {
      await api.moveTask(task.id, stage);
      panel.done();
    } catch (error) {
      panel.report(error, t('notMoved'));
    } finally {
      setBusy(false);
    }
  };
  const items: MenuEntry[] = moveChoices(task, definition, allowed).map((choice) => ({
    id: choice.id,
    label: choice.label,
    title: choice.refused ?? undefined,
    checked: choice.here,
    disabled: choice.here || Boolean(choice.refused) || busy,
    onSelect: () => void move(choice.id),
  }));
  return (
    <Menu
      open={open}
      onOpenChange={onOpenChange}
      items={items}
      align="end"
      testId="work-move"
      trigger={
        <Button variant="secondary" disabled={busy}>
          {t('moveTo')}
        </Button>
      }
    />
  );
}

export function TaskBar({
  panel,
  size,
  project,
  steps,
  move,
  onClose,
  onDeleted,
}: {
  panel: PanelState;
  size: 'side' | 'full';
  project: Project | null;
  /** The tasks before and after it in the board's order. */
  steps: { previous: number | null; next: number | null };
  /** Move to…, when it is here and not at the end of the panel. */
  move: ReactNode;
  onClose: () => void;
  onDeleted: () => void;
}) {
  const t = useTranslations('work.task');
  const tCommon = useTranslations('common');
  const tBoard = useTranslations('work.board');
  const { api, task, allowed, workspaceId, onOpen } = panel;
  const [busy, setBusy] = useState(false);
  // Archive looks into the sandboxes first, and one that is stopped must start: some seconds.
  const [checking, setChecking] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  // The archive that waits for the person's answer, for the task it was asked for.
  const [archiving, setArchiving] = useState<{ taskId: number; copies: OnlyCopies } | null>(null);
  const lost = useOnlyCopies(api, confirmDelete ? task : null, 'delete');
  const shown = useRef(task.id);
  useEffect(() => {
    shown.current = task.id;
  }, [task.id]);

  /** Run a write; then the task is read again, unless `reread` is false (it is gone). */
  const act = async (run: () => Promise<unknown>, refused: string, reread = true) => {
    setBusy(true);
    try {
      await run();
      if (reread) panel.done();
      return true;
    } catch (error) {
      panel.report(error, refused);
      return false;
    } finally {
      setBusy(false);
    }
  };
  const archive = async () => {
    setArchiving(null);
    await act(() => api.archiveTask(task.id), t('notArchived'));
  };
  const askArchive = async () => {
    setBusy(true);
    setChecking(true);
    const copies = await readOnlyCopies(api, task, 'archive');
    setChecking(false);
    setBusy(false);
    if (shown.current !== task.id) return; // another task opened meanwhile: nothing was confirmed for this one
    if (warns(copies)) setArchiving({ taskId: task.id, copies });
    else await archive();
  };
  const remove = async () => {
    // No read after: the task is gone, and the panel closes.
    const gone = await act(() => api.deleteTask(task.id), t('notDeleted'), false);
    setConfirmDelete(false);
    if (gone) onDeleted();
  };

  const items: MenuEntry[] = [
    ...(may(allowed, 'ArchiveTask') && !task.archived_at
      ? [
          {
            id: 'archive',
            label: tCommon('archive'),
            icon: <Archive size={12} aria-hidden="true" />,
            disabled: busy,
            testId: 'work-archive',
            onSelect: () => void askArchive(),
          },
        ]
      : []),
    ...(may(allowed, 'DeleteTask')
      ? [
          {
            id: 'delete',
            label: t('delete'),
            icon: <Trash2 size={12} aria-hidden="true" />,
            destructive: true,
            testId: 'work-delete',
            onSelect: () => setConfirmDelete(true),
          },
        ]
      : []),
  ];

  return (
    <div className="work-panel-bar" role="toolbar" aria-label={t('actions')}>
      {size === 'side' && (
        <Button size="icon" variant="ghost" className="hidden phone:inline-flex" aria-label={t('backToBoard')} onClick={onClose}>
          <ArrowLeft size={16} aria-hidden="true" className="rtl:-scale-x-100" />
        </Button>
      )}
      <nav className="work-panel-crumbs" aria-label={t('where')}>
        {size === 'full' && (
          <Link href={workTaskBackPath(workspaceId)} className="work-panel-back">
            {tBoard('name')}
          </Link>
        )}
        {size === 'full' && project && (
          <Link href={workPath(workspaceId, { project: project.id })} className="work-panel-back">
            {project.name}
          </Link>
        )}
        <span aria-current="page">#{task.id}</span>
        {project && <span className={size === 'full' ? 'hidden phone:inline' : undefined}>{project.name}</span>}
      </nav>
      <span className="work-panel-spacer" />
      {size === 'full' && (
        <span className="work-panel-steps">
          <Button size="icon" variant="ghost" aria-label={t('previous')} title={t('previousKey')} disabled={steps.previous === null} onClick={() => steps.previous !== null && onOpen(steps.previous)}>
            <ArrowUp size={16} aria-hidden="true" />
          </Button>
          <Button size="icon" variant="ghost" aria-label={t('next')} title={t('nextKey')} disabled={steps.next === null} onClick={() => steps.next !== null && onOpen(steps.next)}>
            <ArrowDown size={16} aria-hidden="true" />
          </Button>
        </span>
      )}
      {move}
      {checking && (
        <span role="status" className="flex shrink-0 items-center gap-1.5 text-xs text-muted-foreground" data-testid="work-archive-checking">
          <Spinner size={12} />
          {t('checkingArchive')}
        </span>
      )}
      {items.length > 0 && (
        <Menu
          align="end"
          testId="work-task-menu"
          items={items}
          trigger={
            <Button size="icon" variant="ghost" aria-label={tCommon('moreActions')}>
              <MoreHorizontal size={16} aria-hidden="true" />
            </Button>
          }
        />
      )}
      {size === 'side' && (
        <>
          <Link href={workTaskPath(workspaceId, task.id)} className="work-panel-icon-link touch-target" aria-label={t('openFull')} title={t('openFull')} data-testid="work-panel-full">
            <Maximize2 size={14} aria-hidden="true" />
          </Link>
          <Button size="icon" variant="ghost" className="phone:hidden" aria-label={t('closeKey')} title={t('closeKey')} onClick={onClose} data-testid="work-panel-close">
            <X size={16} aria-hidden="true" />
          </Button>
        </>
      )}

      <ConfirmDialog
        open={archiving?.taskId === task.id}
        title={t('archiveTitle', { id: task.id })}
        description={onlyCopyLines(archiving?.copies ?? null).join('\n')}
        confirmLabel={tCommon('archive')}
        busy={busy}
        onConfirm={() => void archive()}
        onCancel={() => setArchiving(null)}
      />
      <ConfirmDialog
        open={confirmDelete}
        title={t('deleteTitle', { id: task.id })}
        description={[t('deleteDetail'), ...onlyCopyLines(lost)].join('\n')}
        confirmLabel={tCommon('delete')}
        confirmText={String(task.id)}
        busy={busy || lost === null}
        onConfirm={() => void remove()}
        onCancel={() => setConfirmDelete(false)}
      />
    </div>
  );
}

export function TaskTitle({ panel, title, sign }: { panel: PanelState; title: TextEdit; sign: TaskSign }) {
  const t = useTranslations('work.task');
  const tCommon = useTranslations('common');
  const tCard = useTranslations('work.card');
  const { task, definition, allowed } = panel;
  const steps = stageSteps(definition, task.stage, sign);
  return (
    <header className="work-panel-head">
      {title.editing ? (
        <form
          className="work-panel-title-form"
          onSubmit={(event) => {
            event.preventDefault();
            void title.save();
          }}
        >
          <Input
            aria-label={tCommon('title')}
            autoFocus
            value={title.draft}
            maxLength={500}
            onChange={(event) => title.setDraft(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Escape' && title.draft === task.title) {
                // Nothing changed: Esc leaves. With a changed title, Cancel does (no draft lost by a key).
                event.stopPropagation();
                title.cancel();
              }
            }}
            data-testid="work-title-input"
          />
          <Button type="submit" size="sm" disabled={title.saving || !title.draft.trim()}>
            <Check size={12} aria-hidden="true" />
            {tCommon('save')}
          </Button>
          <Button size="sm" variant="ghost" onClick={title.cancel}>
            {tCommon('cancel')}
          </Button>
        </form>
      ) : (
        <div className="work-panel-title-row">
          <h1 className="work-panel-title own-direction" data-testid="work-panel-title">
            {task.title}
          </h1>
          {may(allowed, 'UpdateTask') && (
            <Button size="icon" variant="ghost" className="work-panel-title-edit" aria-label={t('editTitle')} title={t('editTitle')} onClick={title.start} data-testid="work-title-edit">
              <Pencil size={14} aria-hidden="true" />
            </Button>
          )}
        </div>
      )}
      {title.stale && (
        <StaleEditNotice
          field="title"
          stale={title.stale}
          definition={definition}
          saving={title.saving}
          onKeepMine={() => void title.keepMine()}
          onTakeTheirs={title.takeTheirs}
        />
      )}
      {steps.length > 0 ? <StageLine steps={steps} current={task.stage} label={tCard('stages')} /> : <p className="work-panel-none">{task.stage}</p>}
    </header>
  );
}
