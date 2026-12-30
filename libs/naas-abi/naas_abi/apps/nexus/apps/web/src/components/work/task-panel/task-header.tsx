'use client';

/**
 * The panel's header: number, title (edit in place), project, column, the state of its runs,
 * and the actions the caller may do: Move to… (`m`), Approve (a gate of its column, with
 * `ApproveStage`), Archive or Unarchive, and Delete (`DeleteTask`, admins). Archive asks first only
 * when the only copy of a task's work goes with it, or when that could not be read
 * (`lib/work/only-copy.ts`); Delete always asks, and says it too.
 */
import { useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { Archive, ArchiveRestore, ArrowLeft, Check, Maximize2, MoreHorizontal, MoveRight, Pencil, Trash2, X } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { ConfirmDialog } from '@/components/ui/dialogs';
import { Input } from '@/components/ui/input';
import { Menu, type MenuEntry } from '@/components/ui/menu';
import { columnOf } from '@/lib/work/board-model';
import { onlyCopyLines, readOnlyCopies, warns, type OnlyCopies } from '@/lib/work/only-copy';
import { approvingEdges, canApprove, columnLabel, runsSummary } from '@/lib/work/task-panel';
import { may, type Project } from '@/lib/work/types';
import { useOnlyCopies } from '@/components/work/use-only-copies';
import { workTaskBackPath, workTaskPath } from '@/app/workspace/[workspaceId]/work/lib/work-route';
import { StaleEditNotice } from './stale-edit-notice';
import type { PanelState } from './panel-state';
import type { TextEdit } from './use-text-edit';

export function TaskHeader({
  panel,
  size,
  project,
  title,
  moveOpen,
  onMoveOpen,
  onClose,
  onDeleted,
}: {
  panel: PanelState;
  size: 'side' | 'full';
  project: Project | null;
  title: TextEdit;
  moveOpen: boolean;
  onMoveOpen: (open: boolean) => void;
  onClose: () => void;
  onDeleted: () => void;
}) {
  const t = useTranslations('work.task');
  const tCommon = useTranslations('common');
  const { api, task, detail, definition, allowed, workspaceId } = panel;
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
  const canEdit = may(allowed, 'UpdateTask');
  const canMove = may(allowed, 'MoveTask');
  const canArchive = may(allowed, 'ArchiveTask');
  const canDelete = may(allowed, 'DeleteTask');
  const gates = canApprove(allowed, definition, task.stage) ? approvingEdges(definition, task.stage) : [];
  const column = columnOf(definition, task.stage);
  const runs = runsSummary(detail.runs);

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

  const moveItems: MenuEntry[] = (definition?.columns ?? []).map((target) => ({
    id: target.id,
    label: target.label,
    checked: target.id === task.stage,
    disabled: target.id === task.stage || busy,
    onSelect: () => void act(() => api.moveTask(task.id, target.id), t('notMoved')),
  }));

  const approveItems: MenuEntry[] = gates.map((edge) => ({
    id: edge.to,
    label: t('approveTo', { column: columnLabel(definition, edge.to) }),
    onSelect: () => void act(() => api.approveStage(task.id, edge.to), t('notApproved')),
  }));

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
    if (await act(() => api.deleteTask(task.id), t('notDeleted'), false)) {
      setConfirmDelete(false);
      onDeleted();
    } else {
      setConfirmDelete(false);
    }
  };

  return (
    <header className="work-panel-header">
      <div className="work-panel-header-bar">
        {size === 'full' ? (
          <Link href={workTaskBackPath(workspaceId)} className="work-panel-back work-panel-link-button">
            <ArrowLeft size={12} aria-hidden="true" />
            {tCommon('board')}
          </Link>
        ) : (
          <Link href={workTaskPath(workspaceId, task.id)} className="work-panel-link-button" title={t('openFull')}>
            <Maximize2 size={12} aria-hidden="true" />
            {t('fullSize')}
          </Link>
        )}
        <span className="work-panel-header-spacer" />
        {size === 'side' && (
          <Button size="icon" variant="ghost" aria-label={t('closeKey')} onClick={onClose} data-testid="work-panel-close">
            <X size={16} aria-hidden="true" />
          </Button>
        )}
      </div>

      <div className="work-panel-title-row">
        <Badge variant="outline" mono>
          #{task.id}
        </Badge>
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
          <>
            <h1 className="work-panel-title" data-testid="work-panel-title">
              {task.title}
            </h1>
            {canEdit && (
              <Button size="icon" variant="ghost" aria-label={t('editTitle')} onClick={title.start} data-testid="work-title-edit">
                <Pencil size={14} aria-hidden="true" />
              </Button>
            )}
          </>
        )}
      </div>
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

      <div className="work-panel-meta">
        {project && <span className="work-panel-meta-project">{project.name}</span>}
        <Badge variant="neutral" data-testid="work-panel-column">
          {column?.label ?? task.stage}
        </Badge>
        {runs && <Badge variant={runs.tone}>{runs.label}</Badge>}
        {task.archived_at && <Badge variant="warning">{t('archived')}</Badge>}
      </div>

      <div className="work-panel-actions" role="toolbar" aria-label={t('actions')}>
        {canMove && (
          <Menu
            open={moveOpen}
            onOpenChange={onMoveOpen}
            items={moveItems}
            testId="work-move"
            trigger={
              <Button size="sm" variant="secondary" disabled={busy}>
                <MoveRight size={12} aria-hidden="true" />
                {t('moveTo')}
              </Button>
            }
          />
        )}
        {gates.length === 1 && (
          <Button size="sm" disabled={busy} onClick={() => void act(() => api.approveStage(task.id, gates[0].to), t('notApproved'))} data-testid="work-approve">
            <Check size={12} aria-hidden="true" />
            {t('approve')}
          </Button>
        )}
        {gates.length > 1 && (
          <Menu
            items={approveItems}
            testId="work-approve"
            trigger={
              <Button size="sm" disabled={busy}>
                <Check size={12} aria-hidden="true" />
                {t('approveMenu')}
              </Button>
            }
          />
        )}
        {canArchive &&
          (task.archived_at ? (
            <Button size="sm" variant="ghost" disabled={busy} onClick={() => void act(() => api.unarchiveTask(task.id), t('notUnarchived'))} data-testid="work-unarchive">
              <ArchiveRestore size={12} aria-hidden="true" />
              {t('unarchive')}
            </Button>
          ) : (
            <Button size="sm" variant="ghost" disabled={busy} onClick={() => void askArchive()} data-testid="work-archive">
              <Archive size={12} aria-hidden="true" />
              {checking ? t('checkingArchive') : tCommon('archive')}
            </Button>
          ))}
        {canDelete && (
          <Menu
            align="end"
            testId="work-task-menu"
            items={[
              {
                id: 'delete',
                label: t('delete'),
                icon: <Trash2 size={12} aria-hidden="true" />,
                destructive: true,
                keepOpen: false,
                onSelect: () => setConfirmDelete(true),
              },
            ]}
            trigger={
              <Button size="icon" variant="ghost" aria-label={tCommon('moreActions')}>
                <MoreHorizontal size={16} aria-hidden="true" />
              </Button>
            }
          />
        )}
      </div>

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
    </header>
  );
}
