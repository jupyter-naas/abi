'use client';

/**
 * /workspace/<id>/work/workflows: the workspace's workflows, the default first. Each opens
 * its page (`/work/workflows/<workflow>`). Making, copying and editing a workflow come on that
 * page, for those who may (`CreateWorkflow` on the list, `UpdateWorkflow` on one).
 */
import { useRef } from 'react';
import Link from 'next/link';
import { Workflow as WorkflowIcon } from 'lucide-react';
import { Header } from '@/components/shell/header';
import { PageHeader } from '@/components/ui/page-header';
import { Badge } from '@/components/ui/badge';
import { EmptyState } from '@/components/ui/empty-state';
import { Notice } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
import { useWorkspaceWork } from '@/components/work/workspace-work';
import { useShortcuts } from '@/components/work/work-shortcuts';
import { moveRowFocus } from '@/components/work/row-focus';
import type { Workflow } from '@/lib/work/types';
import { workWorkflowPath } from '../lib/work-route';
import '../work.css';
import './workflows.css';

/** The default first, then by name. */
export function workflowOrder(a: Workflow, b: Workflow): number {
  return Number(b.default) - Number(a.default) || a.name.localeCompare(b.name, undefined, { sensitivity: 'base' });
}

export default function WorkWorkflowsRoute() {
  const shared = useWorkspaceWork();
  const list = useRef<HTMLUListElement>(null);

  useShortcuts([
    { keys: ['j'], label: 'Next workflow', group: 'Workflows', run: () => moveRowFocus(list.current, 1, document.activeElement) },
    { keys: ['k'], label: 'Previous workflow', group: 'Workflows', run: () => moveRowFocus(list.current, -1, document.activeElement) },
  ]);

  if (!shared) return null;
  const { workflows, workflowsError: error } = shared;
  const sorted = workflows ? [...workflows].sort(workflowOrder) : null;

  return (
    <div className="work-page" data-testid="work-workflows">
      <Header title="Work" subtitle="Workflows" />
      <PageHeader
        className="work-page-header"
        title="Workflows"
        badge={sorted ? String(sorted.length) : undefined}
        description="A workflow is the columns a task moves through, the agents at each, and who moves it on."
      />
      <div className="work-page-body">
        {error && <Notice tone="error">{error}</Notice>}
        {sorted === null && !error && <Loading label="Loading workflows…" />}
        {sorted !== null && sorted.length === 0 && (
          <EmptyState framed icon={<WorkflowIcon size={28} aria-hidden="true" />} title="No workflow yet" />
        )}
        {sorted !== null && sorted.length > 0 && (
          <ul ref={list} className="work-workflows-list" aria-label="Workflows">
            {sorted.map((workflow) => (
              <li key={workflow.id}>
                <Link
                  href={workWorkflowPath(shared.workspaceId, workflow.id)}
                  className="work-workflows-row"
                  data-work-row=""
                  data-workflow-id={workflow.id}
                >
                  <WorkflowIcon size={14} aria-hidden="true" />
                  <span className="work-workflows-name">{workflow.name}</span>
                  {workflow.default && <Badge>Default</Badge>}
                  <span className="work-workflows-columns">
                    {workflow.definition.columns.map((column) => column.label).join(' → ')}
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
