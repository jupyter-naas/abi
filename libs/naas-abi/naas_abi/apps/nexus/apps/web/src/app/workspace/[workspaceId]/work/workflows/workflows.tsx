'use client';

/**
 * /workspace/<id>/work/workflows: the workspace's workflows, the default first, each with its stages
 * and what uses it. Each opens its editor (`/work/workflows/<workflow>`). New, Duplicate, Make default
 * and Delete are in `useWorkflowActions`, each for who may.
 */
import { useRef } from 'react';
import Link from 'next/link';
import { ChevronDown, ChevronRight, MoreHorizontal, Workflow as WorkflowIcon } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { Header } from '@/components/shell/header';
import { PageHeader } from '@/components/ui/page-header';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { EmptyState } from '@/components/ui/empty-state';
import { Menu } from '@/components/ui/menu';
import { LoadError, Notice } from '@/components/ui/notice';
import { Skeleton, SkeletonGroup } from '@/components/ui/skeleton';
import { useWorkflowActions } from '@/components/work/use-workflow-actions';
import { useWorkspaceWork } from '@/components/work/workspace-work';
import { useShortcuts } from '@/components/work/work-shortcuts';
import { moveRowFocus } from '@/components/work/row-focus';
import type { Workflow } from '@/lib/work/types';
import { parentsOf, projectsByWorkflow, usedBy, workflowOrder } from '@/lib/work/workflow-list';
import { workWorkflowPath } from '../lib/work-route';
import '../work.css';
import './workflows.css';

/** The stages on one line, in order. */
function Stages({ workflow }: { workflow: Workflow }) {
  return (
    <span className="work-workflows-stages">
      {workflow.definition.columns.map((column, index) => (
        <span key={column.id}>
          {index > 0 && <ChevronRight size={12} aria-hidden="true" className="rtl:-scale-x-100" />}
          <span dir="auto">{column.label}</span>
        </span>
      ))}
    </span>
  );
}

export default function WorkWorkflowsRoute() {
  const t = useTranslations('work.workflows');
  const tWork = useTranslations('work');
  const tCommon = useTranslations('common');
  const shared = useWorkspaceWork();
  const list = useRef<HTMLUListElement>(null);
  const actions = useWorkflowActions(shared);

  useShortcuts([
    { keys: ['j'], label: t('next'), group: tCommon('workflows'), run: () => moveRowFocus(list.current, 1, document.activeElement) },
    { keys: ['k'], label: t('previous'), group: tCommon('workflows'), run: () => moveRowFocus(list.current, -1, document.activeElement) },
  ]);

  if (!shared) return null;
  const { workspaceId, workflows, workflowsError: error } = shared;
  const sorted = workflows ? [...workflows].sort(workflowOrder) : null;
  const uses = projectsByWorkflow(workflows ?? [], shared.projects ?? []);
  const create = actions.newItems.length > 0 && (
    <Menu
      items={actions.newItems}
      align="end"
      testId="work-workflows-new"
      trigger={
        <Button size="sm" disabled={actions.busy}>
          {t('new')}
          <ChevronDown size={14} aria-hidden="true" />
        </Button>
      }
    />
  );

  return (
    <div className="work-page" data-testid="work-workflows">
      <Header title={tWork('board.title')} subtitle={tCommon('workflows')} />
      <PageHeader className="work-page-header" title={tCommon('workflows')} description={t('description')} actions={create || undefined} />
      <div className="work-page-body">
        {error && <LoadError onRetry={shared.reload}>{error}</LoadError>}
        {actions.problem && <Notice tone="error">{actions.problem}</Notice>}
        {sorted === null && !error && (
          <SkeletonGroup label={t('loading')}>
            {[0, 1, 2].map((row) => (
              <Skeleton key={row} className="h-16 w-full" />
            ))}
          </SkeletonGroup>
        )}
        {sorted !== null && sorted.length === 0 && (
          <EmptyState icon={<WorkflowIcon size={28} aria-hidden="true" />} title={t('none')} description={t('description')} action={create || undefined} />
        )}
        {sorted !== null && sorted.length > 0 && (
          <div className="work-workflows">
            <div className="work-workflows-head" aria-hidden="true">
              <span>{t('name')}</span>
              <span>{t('stages')}</span>
              <span>{t('uses')}</span>
            </div>
            <ul ref={list} aria-label={tCommon('workflows')}>
              {sorted.map((workflow) => {
                const items = actions.itemsOf(workflow);
                return (
                  <li key={workflow.id}>
                    <Link href={workWorkflowPath(workspaceId, workflow.id)} className="work-workflows-row" data-work-row="" data-workflow-id={workflow.id}>
                      <span className="work-workflows-name">
                        <span className="own-direction" dir="auto">
                          {workflow.name}
                        </span>
                        {workflow.default && <Badge>{t('default')}</Badge>}
                      </span>
                      <Stages workflow={workflow} />
                      <span className="work-workflows-uses">
                        {/* Not read yet, or not readable: no claim on what uses it. */}
                        {shared.projects &&
                          usedBy(uses.get(workflow.id) ?? [], parentsOf(sorted, workflow.id)).map((line) => <span key={line}>{line}</span>)}
                      </span>
                    </Link>
                    {items.length > 0 && (
                      <Menu
                        items={items}
                        align="end"
                        testId={`work-workflow-menu-${workflow.id}`}
                        trigger={
                          <Button variant="ghost" size="icon" aria-label={t('actionsFor', { name: workflow.name })}>
                            <MoreHorizontal size={16} aria-hidden="true" />
                          </Button>
                        }
                      />
                    )}
                  </li>
                );
              })}
            </ul>
          </div>
        )}
      </div>
      {actions.dialog}
    </div>
  );
}
