'use client';

/**
 * /workspace/<id>/work/workflows/<workflow>: one workflow. It reads the workflow with what the
 * caller may do on it (`allowed`) and reads it again when a change names the workflows. This
 * page shows its columns in order, with their agents and the moves a person makes; the editor
 * comes on top of the same read.
 */
import { useCallback, useEffect, useState } from 'react';
import { useParams } from 'next/navigation';
import { FileQuestion } from 'lucide-react';
import { Header } from '@/components/shell/header';
import { PageHeader } from '@/components/ui/page-header';
import { Badge } from '@/components/ui/badge';
import { EmptyState } from '@/components/ui/empty-state';
import { Notice } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
import { useWorkEvents, useWorkspaceWork } from '@/components/work/workspace-work';
import { errorMessage, isWorkError } from '@/lib/work/api';
import { readsOf } from '@/lib/work/changes';
import type { Workflow } from '@/lib/work/types';
import '../../work.css';
import './workflow.css';

export default function WorkWorkflowRoute() {
  const { workflowId: raw } = useParams<{ workflowId: string }>();
  const workflowId = /^[1-9][0-9]{0,15}$/.test(raw ?? '') ? Number(raw) : null;
  const shared = useWorkspaceWork();
  const [workflow, setWorkflow] = useState<Workflow | null>(null);
  const [error, setError] = useState<{ text: string; gone: boolean } | null>(null);
  const [reads, setReads] = useState(0);
  const reload = useCallback(() => setReads((n) => n + 1), []);
  const api = shared?.api ?? null;
  const workspaceId = shared?.workspaceId ?? null;

  useEffect(() => {
    setWorkflow(null);
    setError(null);
  }, [workflowId]);

  useEffect(() => {
    if (!api || !workspaceId || workflowId === null) return;
    const controller = new AbortController();
    api.workflow(workspaceId, workflowId, controller.signal).then(
      (read) => {
        if (controller.signal.aborted) return;
        setWorkflow((kept) => (kept && kept.version > read.version ? kept : read));
        setError(null);
      },
      (err: unknown) => {
        if (controller.signal.aborted) return;
        const gone = isWorkError(err, 'not_found') || isWorkError(err, 'forbidden');
        setError({ text: errorMessage(err), gone });
      },
    );
    return () => controller.abort();
  }, [api, workspaceId, workflowId, reads]);

  useWorkEvents((event) => {
    if (event.type === 'sync' || readsOf(event.change).workflows) reload();
  });

  if (!shared) return null;
  return (
    <div className="work-page" data-testid="work-workflow">
      <Header title="Work" subtitle={workflow?.name ?? 'Workflow'} />
      {workflowId === null || error?.gone ? (
        <EmptyState
          className="work-workflow-gone"
          icon={<FileQuestion size={28} aria-hidden="true" />}
          title="This workflow is not here"
          description="It was deleted, or you may not see it."
        />
      ) : (
        <>
          <PageHeader
            className="work-page-header"
            title={workflow?.name ?? 'Workflow'}
            badge={workflow?.default ? 'Default' : undefined}
          />
          <div className="work-page-body">
            {error && <Notice tone="error">{error.text}</Notice>}
            {!workflow && !error && <Loading label="Loading the workflow…" />}
            {workflow && (
              <ol className="work-workflow-columns" aria-label="Columns">
                {workflow.definition.columns.map((column) => {
                  const byYou = workflow.definition.edges.filter((e) => e.from === column.id && e.by === 'you');
                  return (
                    <li key={column.id} className="work-workflow-column" data-column-id={column.id}>
                      <div className="work-workflow-column-head">
                        <span className="work-workflow-column-label">{column.label}</span>
                        {column.incoming && <Badge variant="outline">Incoming</Badge>}
                        {column.final && <Badge variant="outline">Final</Badge>}
                      </div>
                      <p className="work-workflow-column-detail">
                        {column.agents.length === 0
                          ? 'No agent'
                          : column.agents.map((agent) => agent.label || agent.id).join(', ')}
                      </p>
                      {byYou.length > 0 && (
                        <p className="work-workflow-column-detail">
                          You move it to{' '}
                          {byYou
                            .map((e) => workflow.definition.columns.find((c) => c.id === e.to)?.label ?? e.to)
                            .join(', ')}
                        </p>
                      )}
                    </li>
                  );
                })}
              </ol>
            )}
          </div>
        </>
      )}
    </div>
  );
}
