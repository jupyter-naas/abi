'use client';

/**
 * /workspace/<id>/work/workflows: the workspace's workflows, the default first, each with the
 * projects that use it. Each opens its editor (`/work/workflows/<workflow>`).
 *
 * New (a copy of Standard, or an empty workflow) and Duplicate need `CreateWorkflow` on the
 * list; Make default needs `UpdateWorkflow` on the workflow (the workspace's administrators);
 * Delete needs `DeleteWorkflow`. A delete that the API refuses (`WorkflowInUse`) says what
 * uses the workflow.
 */
import { useRef, useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { Copy, MoreHorizontal, Plus, Star, Trash2, Workflow as WorkflowIcon } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Header } from '@/components/shell/header';
import { PageHeader } from '@/components/ui/page-header';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { ConfirmDialog } from '@/components/ui/dialogs';
import { EmptyState } from '@/components/ui/empty-state';
import { Menu, type MenuEntry } from '@/components/ui/menu';
import { Notice } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
import { toast } from '@/components/ui/toast';
import { useWorkspaceWork } from '@/components/work/workspace-work';
import { useShortcuts } from '@/components/work/work-shortcuts';
import { moveRowFocus } from '@/components/work/row-focus';
import { errorMessage } from '@/lib/work/api';
import { may, type Workflow } from '@/lib/work/types';
import { projectsByWorkflow, standardOf, usedBy, workflowOrder } from '@/lib/work/workflow-list';
import { workWorkflowPath } from '../lib/work-route';
import '../work.css';
import './workflows.css';


export default function WorkWorkflowsRoute() {
  const t = useTranslations('work.workflows');
  const tWork = useTranslations('work');
  const tCommon = useTranslations('common');
  const shared = useWorkspaceWork();
  const router = useRouter();
  const list = useRef<HTMLUListElement>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<Workflow | null>(null);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  useShortcuts([
    { keys: ['j'], label: t('next'), group: tCommon('workflows'), run: () => moveRowFocus(list.current, 1, document.activeElement) },
    { keys: ['k'], label: t('previous'), group: tCommon('workflows'), run: () => moveRowFocus(list.current, -1, document.activeElement) },
  ]);

  if (!shared) return null;
  const { api, workspaceId, workflows, workflowsError: error, canCreateWorkflow } = shared;
  const sorted = workflows ? [...workflows].sort(workflowOrder) : null;
  const uses = projectsByWorkflow(workflows ?? [], shared.projects ?? []);
  const standard = standardOf(workflows ?? []);

  const run = async (action: () => Promise<unknown>, done?: string) => {
    setBusy(true);
    setProblem(null);
    try {
      await action();
      if (done) toast({ title: done, tone: 'success' });
      shared.reload();
    } catch (err) {
      setProblem(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  const create = (copy: Workflow | null) =>
    run(async () => {
      const created = await api.createWorkflow(workspaceId, copy ? { copy_of: copy.id } : {});
      router.push(workWorkflowPath(workspaceId, created.id));
    });

  const confirmDelete = async () => {
    if (!deleting) return;
    setBusy(true);
    setDeleteError(null);
    try {
      await api.deleteWorkflow(workspaceId, deleting.id);
      toast({ title: t('deleted', { name: deleting.name }), tone: 'success' });
      setDeleting(null);
      shared.reload();
    } catch (err) {
      // A workflow in use (projects, another workflow's subtasks, tasks) stays: the API says what uses it.
      setDeleteError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  const newItems: MenuEntry[] = [
    {
      id: 'standard',
      label: standard ? t('copyOf', { name: standard.name }) : t('copyOfStandard'),
      icon: <Copy size={14} aria-hidden="true" />,
      disabled: !standard || busy,
      onSelect: () => void create(standard),
    },
    {
      id: 'empty',
      label: t('empty'),
      icon: <Plus size={14} aria-hidden="true" />,
      disabled: busy,
      onSelect: () => void create(null),
    },
  ];

  const rowItems = (workflow: Workflow): MenuEntry[] => {
    const items: MenuEntry[] = [];
    if (canCreateWorkflow) {
      items.push({
        id: 'duplicate',
        label: t('duplicate'),
        icon: <Copy size={14} aria-hidden="true" />,
        disabled: busy,
        onSelect: () => void create(workflow),
      });
    }
    if (may(workflow.allowed, 'UpdateWorkflow') && !workflow.default) {
      items.push({
        id: 'default',
        label: t('makeDefault'),
        icon: <Star size={14} aria-hidden="true" />,
        disabled: busy,
        onSelect: () => void run(() => api.setDefaultWorkflow(workspaceId, workflow.id), t('isDefault', { name: workflow.name })),
      });
    }
    if (may(workflow.allowed, 'DeleteWorkflow')) {
      items.push({
        id: 'delete',
        label: tCommon('delete'),
        icon: <Trash2 size={14} aria-hidden="true" />,
        destructive: true,
        disabled: busy,
        keepOpen: false,
        onSelect: () => {
          setDeleteError(null);
          setDeleting(workflow);
        },
      });
    }
    return items;
  };

  return (
    <div className="work-page" data-testid="work-workflows">
      <Header title={tWork('board.title')} subtitle={tCommon('workflows')} />
      <PageHeader
        className="work-page-header"
        title={tCommon('workflows')}
        badge={sorted ? String(sorted.length) : undefined}
        description={t('description')}
        actions={
          canCreateWorkflow ? (
            <Menu
              items={newItems}
              align="end"
              testId="work-workflows-new"
              trigger={
                <Button size="sm" disabled={busy}>
                  <Plus size={14} aria-hidden="true" /> {' '}{tCommon('new')}
                </Button>
              }
            />
          ) : undefined
        }
      />
      <div className="work-page-body">
        {error && <Notice tone="error">{error}</Notice>}
        {problem && <Notice tone="error">{problem}</Notice>}
        {sorted === null && !error && <Loading label={t('loading')} />}
        {sorted !== null && sorted.length === 0 && (
          <EmptyState framed icon={<WorkflowIcon size={28} aria-hidden="true" />} title={t('none')} />
        )}
        {sorted !== null && sorted.length > 0 && (
          <ul ref={list} className="work-workflows-list" aria-label={tCommon('workflows')}>
            {sorted.map((workflow) => {
              const items = rowItems(workflow);
              const projects = uses.get(workflow.id) ?? [];
              return (
                <li key={workflow.id} className="work-workflows-item">
                  <Link
                    href={workWorkflowPath(workspaceId, workflow.id)}
                    className="work-workflows-row"
                    data-work-row=""
                    data-workflow-id={workflow.id}
                  >
                    <WorkflowIcon size={14} aria-hidden="true" />
                    <span className="work-workflows-name">{workflow.name}</span>
                    {workflow.default && <Badge>{t('default')}</Badge>}
                    <span className="work-workflows-columns">
                      {workflow.definition.columns.map((column) => column.label).join(' → ')}
                    </span>
                    <span className="work-workflows-uses">{shared.projects ? usedBy(projects) : ''}</span>
                  </Link>
                  {items.length > 0 && (
                    <Menu
                      items={items}
                      align="end"
                      testId={`work-workflow-menu-${workflow.id}`}
                      trigger={
                        <Button variant="ghost" size="icon" aria-label={t('actionsFor', { name: workflow.name })} className="work-workflows-menu">
                          <MoreHorizontal size={16} aria-hidden="true" />
                        </Button>
                      }
                    />
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </div>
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
    </div>
  );
}
