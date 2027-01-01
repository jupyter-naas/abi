'use client';

/**
 * What a person does to a whole workflow: make one (a copy, or an empty one), make it the default,
 * delete it. The list of the workflows and the editor's menu offer the same actions, each for who may:
 * New and Duplicate need `CreateWorkflow` on the list; Make default needs `UpdateWorkflow` on the
 * workflow; Delete needs `DeleteWorkflow`. A delete that the API refuses says what uses the workflow.
 */
import { useState, type ReactNode } from 'react';
import { useRouter } from 'next/navigation';
import { Copy, Plus, Star, Trash2 } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { ConfirmDialog } from '@/components/ui/dialogs';
import type { MenuEntry } from '@/components/ui/menu';
import { toast } from '@/components/ui/toast';
import { workWorkflowPath } from '@/app/workspace/[workspaceId]/work/lib/work-route';
import { mayLeave } from '@/lib/leave-guard';
import { errorMessage } from '@/lib/work/api';
import { may, type Workflow } from '@/lib/work/types';
import { standardOf } from '@/lib/work/workflow-list';
import type { WorkspaceWork } from './workspace-work';

export interface WorkflowActions {
  busy: boolean;
  /** What the API refused, in words. */
  problem: string | null;
  /** The menu of New: empty when the caller may make none. */
  newItems: MenuEntry[];
  /** The menu of one workflow; `dirty`: it has changes that are not saved. */
  itemsOf: (workflow: Workflow, dirty?: boolean) => MenuEntry[];
  /** The question before a delete. */
  dialog: ReactNode;
}

const NO_WORKFLOWS: readonly Workflow[] = [];

export function useWorkflowActions(
  shared: WorkspaceWork | null,
  { onDefault, onDeleted }: { onDefault?: () => void; onDeleted?: () => void } = {},
): WorkflowActions {
  const t = useTranslations('work.workflows');
  const tCommon = useTranslations('common');
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<Workflow | null>(null);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const standard = standardOf(shared?.workflows ?? NO_WORKFLOWS);

  const create = (copy: Workflow | null) =>
    mayLeave(async () => {
      if (!shared) return;
      setBusy(true);
      setProblem(null);
      try {
        const created = await shared.api.createWorkflow(shared.workspaceId, copy ? { copy_of: copy.id } : {});
        shared.reload();
        router.push(workWorkflowPath(shared.workspaceId, created.id));
      } catch (err) {
        setProblem(errorMessage(err));
      } finally {
        setBusy(false);
      }
    });

  const makeDefault = async (workflow: Workflow) => {
    if (!shared) return;
    setBusy(true);
    setProblem(null);
    try {
      await shared.api.setDefaultWorkflow(shared.workspaceId, workflow.id);
      toast({ title: t('isDefault', { name: workflow.name }), tone: 'success' });
      shared.reload();
      onDefault?.();
    } catch (err) {
      setProblem(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  const confirmDelete = async () => {
    if (!deleting || !shared) return;
    setBusy(true);
    setDeleteError(null);
    try {
      await shared.api.deleteWorkflow(shared.workspaceId, deleting.id);
      toast({ title: t('deleted', { name: deleting.name }), tone: 'success' });
      setDeleting(null);
      shared.reload();
      onDeleted?.();
    } catch (err) {
      // A workflow in use (projects, another workflow's subtasks, tasks) stays: the API says what uses it.
      setDeleteError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  const newItems: MenuEntry[] = shared?.canCreateWorkflow
    ? [
        { kind: 'heading', id: 'from', label: t('startFrom') },
        {
          id: 'standard',
          label: standard ? t('copyOf', { name: standard.name }) : t('copyOfStandard'),
          icon: <Copy size={14} aria-hidden="true" />,
          disabled: !standard || busy,
          onSelect: () => create(standard),
        },
        { id: 'empty', label: t('empty'), icon: <Plus size={14} aria-hidden="true" />, disabled: busy, onSelect: () => create(null) },
      ]
    : [];

  const itemsOf = (workflow: Workflow, dirty = false): MenuEntry[] => {
    const items: MenuEntry[] = [];
    if (shared?.canCreateWorkflow) {
      items.push({ id: 'duplicate', label: t('duplicate'), icon: <Copy size={14} aria-hidden="true" />, disabled: busy, onSelect: () => create(workflow) });
    }
    if (may(workflow.allowed, 'UpdateWorkflow') && !workflow.default) {
      items.push({
        id: 'default',
        label: t('makeDefault'),
        icon: <Star size={14} aria-hidden="true" />,
        disabled: busy || dirty,
        title: dirty ? t('saveFirst') : undefined,
        onSelect: () => void makeDefault(workflow),
      });
    }
    if (may(workflow.allowed, 'DeleteWorkflow')) {
      items.push({
        id: 'delete',
        label: tCommon('delete'),
        icon: <Trash2 size={14} aria-hidden="true" />,
        destructive: true,
        // The API refuses it: the workspace always has a default workflow.
        disabled: busy || workflow.default,
        title: workflow.default ? t('anotherDefault') : undefined,
        onSelect: () => {
          setDeleteError(null);
          setDeleting(workflow);
        },
      });
    }
    return items;
  };

  const dialog = (
    <ConfirmDialog
      open={deleting !== null}
      title={deleting ? t('deleteTitle', { name: deleting.name }) : t('deleteUnnamed')}
      description={t('deleteDetail')}
      confirmLabel={tCommon('delete')}
      busy={busy}
      error={deleteError}
      onConfirm={() => void confirmDelete()}
      onCancel={() => {
        setDeleting(null);
        setDeleteError(null);
      }}
    />
  );
  return { busy, problem, newItems, itemsOf, dialog };
}
