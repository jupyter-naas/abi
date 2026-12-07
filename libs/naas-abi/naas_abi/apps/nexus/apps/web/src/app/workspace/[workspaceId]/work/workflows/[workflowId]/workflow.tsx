'use client';

/**
 * /workspace/<id>/work/workflows/<workflow>: the workflow editor. It reads the workflow with
 * what the caller may do on it (`allowed`), and what the editor offers (`workflow-options`:
 * the limits, the agent profiles for the recipes). It reads the workflow again when a change
 * names the workflows: the draft follows while it has no change of its own.
 *
 * Read only without `UpdateWorkflow`, and on a phone (with a notice).
 */
import { useCallback, useEffect, useState } from 'react';
import Link from 'next/link';
import { useParams } from 'next/navigation';
import { ArrowLeft, FileQuestion } from 'lucide-react';
import { Header } from '@/components/shell/header';
import { PageHeader } from '@/components/ui/page-header';
import { EmptyState } from '@/components/ui/empty-state';
import { Notice } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
import { WorkflowEditor } from '@/components/work/workflow-editor';
import { useWorkEvents, useWorkspaceWork } from '@/components/work/workspace-work';
import { useIsMobile } from '@/hooks/use-is-mobile';
import { errorMessage, isWorkError } from '@/lib/work/api';
import { readsOf } from '@/lib/work/changes';
import { may, type Workflow, type WorkflowOptions } from '@/lib/work/types';
import { workWorkflowsPath } from '../../lib/work-route';
import '../../work.css';
import './workflow.css';

export default function WorkWorkflowRoute() {
  const { workflowId: raw } = useParams<{ workflowId: string }>();
  const workflowId = /^[1-9][0-9]{0,15}$/.test(raw ?? '') ? Number(raw) : null;
  const shared = useWorkspaceWork();
  const phone = useIsMobile();
  const [workflow, setWorkflow] = useState<Workflow | null>(null);
  const [error, setError] = useState<{ text: string; gone: boolean } | null>(null);
  const [options, setOptions] = useState<WorkflowOptions | null>(null);
  const [optionsError, setOptionsError] = useState<string | null>(null);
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
        setWorkflow((kept) => (kept && kept.id === read.id && kept.version > read.version ? kept : read));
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

  useEffect(() => {
    if (!api || !workspaceId) return;
    const controller = new AbortController();
    api.workflowOptions(workspaceId, controller.signal).then(
      (read) => {
        if (controller.signal.aborted) return;
        setOptions(read);
        setOptionsError(null);
      },
      (err: unknown) => {
        if (!controller.signal.aborted) setOptionsError(errorMessage(err));
      },
    );
    return () => controller.abort();
  }, [api, workspaceId]);

  useWorkEvents((event) => {
    if (event.type === 'sync' || readsOf(event.change).workflows) reload();
  });

  if (!shared) return null;
  const allowed = workflow ? may(workflow.allowed, 'UpdateWorkflow') : false;
  const others = (shared.workflows ?? []).filter((other) => other.id !== workflowId);
  const back = (
    <Link href={workWorkflowsPath(shared.workspaceId)} className="work-workflow-back" aria-label="All workflows">
      <ArrowLeft size={16} aria-hidden="true" />
    </Link>
  );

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
            leading={back}
            title={workflow?.name ?? 'Workflow'}
            badge={workflow?.default ? 'Default' : undefined}
          />
          <div className="work-workflow-body">
            {error && <Notice tone="error">{error.text}</Notice>}
            {workflow && !allowed && (
              <Notice>You may read this workflow. Only the workspace&apos;s administrators change it.</Notice>
            )}
            {workflow && allowed && phone && (
              <Notice>On a phone the editor is read only: open this workflow on a larger screen to change it.</Notice>
            )}
            {workflow && allowed && optionsError && (
              <Notice tone="error">The editor&apos;s options cannot be read now, so it is read only: {optionsError}</Notice>
            )}
            {!workflow && !error && <Loading label="Loading the workflow…" />}
            {workflow && (
              <WorkflowEditor
                key={workflow.id}
                api={shared.api}
                workspaceId={shared.workspaceId}
                workflow={workflow}
                options={options}
                others={others}
                editable={allowed && !phone && !optionsError}
                onSaved={(stored) => setWorkflow(stored)}
                onReload={reload}
              />
            )}
          </div>
        </>
      )}
    </div>
  );
}
